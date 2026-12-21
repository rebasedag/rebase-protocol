"""Narrow Solana JSON-RPC transport. No redirects, retries, or submission methods."""

import base64
import http.client
import json
import re
from urllib.parse import urlsplit

from solders.hash import Hash, ParseHashError

from . import damm
from .protocol import (ABI, DEFAULT_LIMIT, GENESIS, V4, V5, VERSIONS, Refused, require,
                       unique_fields, unsigned)

ALLOWED = {"getGenesisHash", "getMultipleAccounts", "getLatestBlockhash",
           "simulateTransaction", "getBlockHeight"}
MAX_RESPONSE = 32 * 1024 * 1024
COMMITMENT = "confirmed"


def number(v):
    return type(v) is int and 0 <= v < 2**64


def context(result, minimum=0):
    require(isinstance(result, dict) and isinstance(result.get("context"), dict)
            and "value" in result, "missing RPC context or value")
    slot = result["context"].get("slot")
    require(number(slot) and slot >= minimum, "invalid or regressing RPC slot")
    return slot, result["value"]


class RPC:
    _extra_methods = frozenset()

    def __init__(self, url):
        try:
            uri = urlsplit(url)
            require(uri.scheme == "https" and uri.hostname and uri.username is None
                    and not uri.fragment and uri.port != 0, "use an HTTPS RPC endpoint")
            self.host, self.port = uri.hostname, uri.port
            self.path = (uri.path or "/") + ("?" + uri.query if uri.query else "")
        except ValueError:
            raise Refused("invalid RPC endpoint") from None
        self.counter = 0
        self.last_snapshot = 0

    def call(self, method, *params):
        require(method in ALLOWED, "RPC method prohibited")
        return self._request(method, *params)

    def _request(self, method, *params):
        require(method in ALLOWED or method in self._extra_methods, "RPC method prohibited")
        self.counter += 1
        body = json.dumps(dict(jsonrpc="2.0", id=self.counter, method=method, params=params))
        try:
            conn = http.client.HTTPSConnection(self.host, self.port, timeout=15)
            try:
                conn.request("POST", self.path, body, {"Content-Type": "application/json"})
                res = conn.getresponse()
                require(res.status == 200, f"{method} HTTP {res.status}")
                data = res.read(MAX_RESPONSE + 1)
            finally:
                conn.close()
            require(len(data) <= MAX_RESPONSE, "oversize RPC response")
            reply = json.loads(data, object_pairs_hook=unique_fields)
        except (http.client.HTTPException, OSError, ValueError, RecursionError):
            raise Refused(f"{method} transport or JSON failure") from None
        require(isinstance(reply, dict) and reply.get("jsonrpc") == "2.0"
                and number(reply.get("id")) and reply["id"] == self.counter,
                f"{method} mismatched JSON-RPC envelope")
        if "error" in reply:
            err = reply["error"]
            code = err.get("code") if isinstance(err, dict) else None
            raise Refused(f"{method} RPC error {code if type(code) is int else 'unknown'}")
        require("result" in reply, f"{method} missing result")
        return reply["result"]

    def accounts(self, keys, *, commitment=COMMITMENT):
        require(commitment in ("confirmed", "finalized"), "unsupported snapshot commitment")
        require(self.call("getGenesisHash") == GENESIS, "wrong genesis hash")
        names = list(keys)
        options = {"commitment": commitment, "encoding": "base64"}
        if self.last_snapshot:
            options["minContextSlot"] = self.last_snapshot
        slot, accounts = context(self.call(
            "getMultipleAccounts", [str(keys[k]) for k in names], options), self.last_snapshot)
        require(isinstance(accounts, list) and len(accounts) == len(names),
                "incomplete account snapshot")
        self.last_snapshot = slot
        return slot, dict(zip(names, accounts))

    def latest(self, minimum):
        slot, value = context(self.call(
            "getLatestBlockhash", {"commitment": COMMITMENT, "minContextSlot": minimum}), minimum)
        require(isinstance(value, dict) and number(value.get("lastValidBlockHeight"))
                and isinstance(value.get("blockhash"), str), "invalid blockhash response")
        try:
            blockhash = Hash.from_string(value["blockhash"])
        except (ValueError, ParseHashError):
            raise Refused("invalid blockhash") from None
        require(blockhash != Hash.default(), "empty blockhash")
        return slot, blockhash, value["lastValidBlockHeight"]

    def simulate(self, wire, minimum, action):
        slot, value = context(self.call("simulateTransaction", wire, {
            "commitment": COMMITMENT, "minContextSlot": minimum, "encoding": "base64",
            "sigVerify": False, "replaceRecentBlockhash": False, "innerInstructions": True,
        }), minimum)
        require(isinstance(value, dict) and "err" in value, "missing simulation status")
        if value["err"] is not None:
            raise Refused(simulation_error(value))
        if action == "observe":
            # The only allowed observation is sampling existing accounts.
            # Initialization would invoke System with the payer as a signer.
            require(value.get("innerInstructions") == [], "expected an observation with no CPI")
        units = value.get("unitsConsumed")
        require(number(units) and units > 0 and value.get("replacementBlockhash") is None,
                "invalid simulation result")
        return slot, units

    def candidate(self, keys, action, minimum, prepare, *, abi=V5, accounts=None, now=None,
                  consent=False, max_fee_lamports=None):
        require(abi in VERSIONS.values() and (abi == V4) == ("orao" in keys)
                and (abi == V5) == ("cp" in keys), "keeper ABI mismatch")
        require(isinstance(action, str) and (action in ABI or (abi == V4 and action == "request")),
                "unsupported keeper action")
        if action != "request":
            require(consent is False and max_fee_lamports is None, "unexpected request options")
        slot, recent, expiry = self.latest(minimum)
        # First measure with room for venue CPIs. Then re-simulate the final bytes.
        ceiling = DEFAULT_LIMIT
        if abi == V5 and action == "reprice":
            ceiling = damm.REPRICE_LIMIT
        if abi == V4 and action in ("request", "reprice"):
            from . import live

            ceiling = live.REPRICE_LIMIT if action == "reprice" else live.REQUEST_LIMIT
        limit = ceiling
        for attempt in range(2):
            if abi == V5:
                raw = damm.unsigned(keys, accounts, now, recent, action=action, limit=limit)
            elif abi == V4 and action in ("request", "reprice"):
                raw = live.unsigned(keys, accounts, now, recent, action=action, limit=limit,
                                    consent=consent, max_fee_lamports=max_fee_lamports)
            else:
                raw = unsigned(keys, action, recent, limit)
            wire = base64.b64encode(raw).decode("ascii")
            slot, units = self.simulate(wire, slot, action)
            require(units <= limit, "simulation exceeded compute limit")
            # Spot can move after simulation. Both treasury swaps and rebalances
            # can take a different execution path in the next bank.
            if attempt == 0 and (abi != V5 or action == "observe"):
                limit = min(ceiling, (units * 120 + 99) // 100)
        height = self.call("getBlockHeight", {"commitment": COMMITMENT, "minContextSlot": slot})
        require(number(height) and height < expiry, "expired or invalid block height")
        result = dict(action=action, simulationSlot=slot, unitsConsumed=units, computeLimit=limit,
                      bytes=len(raw), blockhash=str(recent), lastValidBlockHeight=expiry)
        if prepare:
            result["unsignedTransactionBase64"] = wire
        return result


def simulation_error(value):
    # Avoid reflecting arbitrary RPC log text or endpoint credentials into diagnostics.
    reason = "simulation failed"
    err = value["err"]
    if isinstance(err, dict):
        ix = err.get("InstructionError")
        if isinstance(ix, list) and len(ix) == 2 and number(ix[0]):
            reason += f" at instruction {ix[0]}"
            err = ix[1]
            if isinstance(err, dict) and number(err.get("Custom")):
                reason += f" custom {err['Custom']}"
    if isinstance(err, str) and re.fullmatch("[A-Za-z0-9]{1,64}", err):
        reason += " " + err
    logs = value.get("logs")
    if isinstance(logs, list):
        for line in logs:
            match = isinstance(line, str) and re.match(r"Program ([1-9A-HJ-NP-Za-km-z]{32,44}) failed:", line)
            if match:
                return reason + " in " + match[1]
    return reason

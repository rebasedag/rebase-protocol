"""Offline contract tests. No external calls or keys with signing material."""

import base64
import io
import json
import os
import unittest
from contextlib import redirect_stderr, redirect_stdout
from dataclasses import replace
from pathlib import Path
from struct import pack
from unittest.mock import patch

from solders.hash import Hash
from solders.pubkey import Pubkey
from solders.transaction import Transaction

from .__main__ import main
from .accounts import SYSVAR, LEGACY, NATIVE, Bank
from .protocol import (COMPUTE, DLMM, GENESIS, LOADER, PROGRAMS, SYSTEM, TOKEN, V3, V4, Refused,
                       Release, Snapshot, classic_pair, digest, unsigned)
from .rpc import RPC

NOW, SLOT = 1_800_000_000, 500_000_000


def address():
    while True:
        k = Pubkey.new_unique()
        if k.is_on_curve():
            return k


def fixture(abi=V3):
    # In-memory only. Non-executable dummy program payloads, no manifest file.
    x = address()
    cfg = dict(cluster="mainnet-beta", abi=abi, market=str(address()),
               observer=str(address()), x=str(x), pair=str(classic_pair(x)), fee_wallet=str(address()),
               code={role: digest(role.encode()) for role in PROGRAMS}, dlmm_authority=None)
    if abi == V4:
        cfg["code"]["orao"] = digest(b"orao")
        cfg["orao_authority"] = None
    raw = json.dumps(cfg).encode()
    with patch.object(Path, "read_bytes", return_value=raw):
        release = Release.load(Path("unused"), digest(raw))
    k = release.addresses(address())
    rows = dict.fromkeys(k)

    def put(name, owner, size, fields=None, executable=False):
        data = bytearray(size)
        for offset, value in (fields or {}).items():
            value = bytes(value)
            data[offset:offset + len(value)] = value
        rows[name] = dict(owner=str(owner), executable=executable, lamports=10**10,
                          data=[base64.b64encode(data).decode(), "base64"])

    put("payer", SYSTEM, 0)
    for name in release.programs:
        put(name, LOADER, 36, {0: pack("<I", 2), 4: k[name + "_data"]}, True)
        put(name + "_data", LOADER, 45, {0: pack("<I", 3), 45: name.encode()})
    put("system", NATIVE, 1, executable=True)
    put("compute", NATIVE, 1, executable=True)
    put("token", LEGACY, 1, executable=True)
    put("clock", SYSVAR, 40, {0: pack("<Q", SLOT), 32: pack("<q", NOW)})
    put("x", TOKEN, 82, {0: pack("<I", 1), 4: k["mint"], 36: pack("<QBB", 10**11, 6, 1)})
    put("y", TOKEN, 82, {44: bytes([9, 1])})
    for name, mint, owner in [("rx", "x", "pair"), ("ry", "y", "pair"),
                              ("working-x", "x", "lp"), ("working-y", "y", "lp"),
                              ("asset", "x", "treasury"), ("proceeds", "y", "treasury")]:
        put(name, TOKEN, 165, {0: k[mint], 32: k[owner], 64: pack("<Q", 10**8),
                               108: pack("<BIQ", 1, mint == "y", 2_000_000)})
    put("pair", DLMM, 904, {0: bytes.fromhex("210b3162b565b10d"), 24: pack("<ii", -35163, 35163),
                            73: pack("<HBih", 10, 2, 35, 10), 88: k["x"], 120: k["y"], 152: k["rx"],
                            184: k["ry"], 552: k["oracle"], 648: bytes([1]), 882: bytes([1])})
    for i, name in enumerate(("lo", "hi")):
        put(name, DLMM, 10136, {0: bytes.fromhex("5c8e5cdc059446b5"), 8: pack("<QB", i, 2),
                                 24: k["pair"], 56 + 144 * 35: pack("<QQQQ", 10**9, 10**9, 0, 1)})
    put("position", DLMM, 8120, {0: bytes.fromhex("75b0d4c7f5b485b6"), 8: k["pair"],
                                  40: k["lp"], 7912: pack("<ii", 0, 69), 8033: bytes([1])})
    put("oracle", DLMM, 64, {0: bytes.fromhex("8bc283b38cb3e5f4"), 8: pack("<3Q", 0, 1, 1),
                             48: pack("<QQ", NOW - 30, NOW)})
    put("observations", release.observer, 199, {0: b"OBSERV01", 8: pack("<Q", NOW - 30),
                                               32: pack("<QQ", NOW - 30, NOW - 900)})
    put("price", release.observer, 32, {0: pack("<4Q", NOW - 30, 80, 100, 100)})
    put("book", release.market, 65, {0: pack("<BQQ", 2, 0, 2400)})
    put("tick", release.market, 106, {0: pack("<BQQ", 3, NOW - 900, 100)})
    put("farm", release.market, 73, {0: bytes([2]), 49: pack("<QQQ", 10**11, 10**11, 0)})
    return cfg, Bank(release, k, SLOT, rows)


class ProtocolTests(unittest.TestCase):
    def test_manifest(self):
        cfg, bank = fixture()
        for change in (dict(cluster="local-fixture"), dict(x=str(Pubkey.from_bytes(bytes([73])*32))),
                       dict(destination=str(address())), dict(abi="standalone"),
                       dict(abi="integrated-price32-v1"), dict(abi="integrated-price32-v2"),
                       dict(code={})):
            raw = json.dumps(cfg | change).encode()
            with patch.object(Path, "read_bytes", return_value=raw), self.assertRaises(Refused):
                Release.load(Path(), digest(raw))
        with patch.object(Path, "read_bytes", return_value=b"{}"), self.assertRaises(Refused):
            Release.load(Path(), "0" * 64)
        for change in (dict(pair=address()), dict(fee_wallet=bank.keys["proceeds"]),
                       dict(market=bank.keys["observer"])):
            with self.assertRaises(Refused):
                replace(bank.release, **change).addresses(address())
        with self.assertRaises(Refused):
            bank.release.addresses(bank.release.fee_wallet)

    def test_wire(self):
        _, bank = fixture()
        k = bank.keys
        swap = "book price treasury asset proceeds pair rx ry oracle lo event x y token dlmm"
        reprice = ("tick price lp working-x working-y pair rx ry lo event x y token dlmm "
                   "hi position mint asset book farm")
        rw = {0, 3, 4, 5, 6, 7, 8, 9, 11}
        for action, tag, roles, writable in (
            ("sale", 0, swap, rw), ("buy", 1, swap + " farm", rw | {15}),
            ("reprice", 2, reprice, {0, 3, 4, 5, 6, 7, 8, 10, 14, 15, 17, 18, 19}),
            ("observe", 0, "payer price observations pair oracle system", {0, 1, 2})):
            tx = Transaction.from_bytes(unsigned(k, action, Hash.new_unique(), 600_000))
            msg = tx.message
            self.assertEqual([bytes(s) for s in tx.signatures], [bytes(64)])
            self.assertEqual(msg.signer_keys(), [k["payer"]])
            self.assertNotIn(bank.release.fee_wallet, msg.account_keys)
            budget, ix = msg.instructions
            self.assertEqual(msg.account_keys[budget.program_id_index], COMPUTE)
            self.assertEqual(msg.account_keys[ix.program_id_index], k["observer" if action == "observe" else "market"])
            self.assertEqual(ix.data, bytes([tag]))
            self.assertEqual([msg.account_keys[i] for i in ix.accounts], [k[r] for r in roles.split()])
            cutoff = len(msg.account_keys) - msg.header.num_readonly_unsigned_accounts
            self.assertEqual({j for j, i in enumerate(ix.accounts) if i < cutoff}, writable)

    def test_rules(self):
        s = Snapshot(NOW, NOW - 90, 80, 100, 100, False, NOW - 900, 100, 5, 30, 0, 0, 0, 0, 0, 0)
        self.assertEqual(s.eligible(abi=V3), ["buy", "reprice"])
        for price, expected in [(81, ["reprice"]), (95, ["reprice"]), (96, ["sale", "reprice"]),
                                (100, ["sale", "reprice"]), (101, ["sale", "reprice"])]:
            self.assertEqual(replace(s, price=price, high=max(100, price)).eligible(abi=V3), expected)
        self.assertEqual(replace(s, observed=NOW-91, sample_due=True).eligible(abi=V3), ["observe"])
        self.assertEqual(replace(s, price=100, sale_at=NOW-899).eligible(abi=V3), ["reprice"])
        self.assertEqual(replace(s, price=100, tick=NOW-899).eligible(abi=V3), ["sale"])
        self.assertEqual(replace(s, tick=NOW-899, buy_at=NOW-899).eligible(abi=V3), [])
        for change in (dict(last=NOW//900+1), dict(accounted=0), dict(start=NOW//900-2, budget=1),
                       dict(start=NOW//900-1, budget=24, spent=24)):
            self.assertNotIn("buy", replace(s, **change).eligible(abi=V3))

    def test_cold_and_stale_feed(self):
        _, bank = fixture()
        for feed in (bytes(32), pack("<4Q", NOW - 91, 80, 100, 100)):
            with patch.dict(bank.accounts["price"], data=[base64.b64encode(feed).decode(), "base64"]):
                self.assertEqual(bank.snapshot()[2], ["observe"])
        with patch.dict(bank.accounts, farm=None):
            self.assertEqual(bank.snapshot()[2], ["observe"])
            with self.assertRaises(Refused):
                bank.snapshot("buy")
            price, book = pack("<4Q", NOW - 30, 99, 100, 100), pack("<BQ", 2, 100) + bytes(56)
            for name, raw in (("price", price), ("book", book)):
                bank.accounts[name]["data"] = [base64.b64encode(raw).decode(), "base64"]
            self.assertEqual(bank.snapshot()[2], ["observe", "sale"])

    def test_farm_debt_and_unreconciled_burn(self):
        _, bank = fixture()
        physical = 10**11

        def ledger(issued, claimed, economic):
            return bytes([2]) + bytes(32) + pack(
                "<5Q", issued, 0, economic, max(economic, physical), claimed)

        def check(raw):
            with patch.dict(bank.accounts["farm"], data=[base64.b64encode(raw).decode(), "base64"]):
                return bank.snapshot()[2]

        # Exercise the full width of the counter at offset 65.
        claimed = 2**40 + 42
        for extra in (0, 1_000_000):
            self.assertIn("buy", check(ledger(claimed + 50, claimed, physical + 50 + extra)))
        valid = ledger(0, 0, physical)
        for bad in (bytes([1]) + valid[1:65], valid[:65], bytes([1]) + valid[1:],
                    valid + bytes(1), ledger(9, 10, physical), ledger(physical + 1, 0, physical),
                    ledger(claimed + 50, claimed, physical + 49)):
            with self.subTest(size=len(bad), claimed=bad[65:]), self.assertRaises(Refused):
                check(bad)

    def test_consumed_high_at_tick_offset_nine(self):
        _, bank = fixture()
        # A first baseline, a scheduled slice, and continuous band work all
        # use tag 2. An older prior high still suppresses that action.
        for price, prior, consumed, due in (
            (100, 100, 0, True), (110, 100, 0, True), (120, 110, 100, True),
            (120, 120, 100, True), (115, 120, 100, True), (114, 120, 120, True),
            (115, 120, 120, True), (120, 120, 120, True), (120, 110, 120, False),
            (121, 120, 120, True), (2**40 + 1, 2**40 + 1, 2**40, True),
        ):
            with self.subTest(price=price, prior=prior, consumed=consumed):
                tick = pack("<BQQ", 3, NOW - 900, consumed) + bytes(89)
                feed = pack("<4Q", NOW - 30, price, max(price, prior), prior)
                bank.accounts["price"]["data"][0] = base64.b64encode(feed).decode()
                bank.accounts["tick"]["data"][0] = base64.b64encode(tick).decode()
                self.assertEqual("reprice" in bank.snapshot()[2], due)

    def test_tick_v3_layout_and_boundaries(self):
        _, bank = fixture()

        def check(tick):
            with patch.dict(bank.accounts["tick"], data=[base64.b64encode(tick).decode(), "base64"]):
                return bank.snapshot()[2]

        # Independent byte offsets, including both ends of the eleven-u64 queue.
        valid = bytearray(106)
        valid[:17] = pack("<BQQ", 3, NOW - 900, 100)
        valid[17:25] = pack("<Q", 2**40 + 1)
        valid[97:105] = pack("<Q", 2**40 + 2)
        valid[105] = 9
        self.assertEqual(check(valid), ["observe", "buy", "reprice"])
        for bad in (pack("<BQQ", 2, NOW - 900, 100), valid[:17], valid[:-1], valid + b"\0",
                    b"\x02" + valid[1:], valid[:105] + b"\x0a", valid[:105] + b"\xff",
                    pack("<BQQ", 3, NOW - 900, 101) + bytes(89),
                    pack("<BQQ", 3, NOW - 900, 0) + valid[17:],
                    pack("<BQQ", 3, NOW - 900, 0) + bytes(88) + b"\x01",
                    pack("<BQQ", 3, NOW + 1, 100) + bytes(89),
                    pack("<BQQ", 3, 0, 100) + bytes(89)):
            with self.subTest(tick=bad), self.assertRaises(Refused):
                check(bad)

    def test_scheduled_and_continuous_band_cooldown(self):
        _, bank = fixture()
        for price in (95, 96, 100, 112):
            for queued in (0, 123_456_789):
                for delay in (899, 900, 1800, 12 * 900, 24 * 900):
                    with self.subTest(price=price, queued=queued, delay=delay):
                        feed = pack("<4Q", NOW - 30, price, max(price, 100), 100)
                        tick = pack("<BQQ", 3, NOW - delay, 100) + pack("<Q", queued) * 11 + b"\x07"
                        for name, data in (("price", feed), ("tick", tick)):
                            bank.accounts[name]["data"][0] = base64.b64encode(data).decode()
                        self.assertEqual(bank.snapshot()[2].count("reprice"), int(delay >= 900))

    def test_no_work_without_executable_depth(self):
        _, bank = fixture()
        lo = bytearray(base64.b64decode(bank.accounts["lo"]["data"][0]))
        offset = 56 + 144 * 35
        lo[offset:offset + 8] = pack("<Q", 99)
        bank.accounts["lo"]["data"][0] = base64.b64encode(lo).decode()
        self.assertNotIn("buy", bank.snapshot()[2])

    def test_spoofs(self):
        _, bank = fixture()
        self.assertEqual(bank.snapshot()[2], ["observe", "buy", "reprice"])
        for name, offset in [("market_data", 12), ("observer_data", 45), ("dlmm", 4),
                             ("clock", 0), ("x", 4), ("y", 44), ("pair", 552), ("rx", 32),
                             ("lo", 24), ("hi", 8), ("oracle", 8), ("position", 40),
                             ("asset", 72), ("proceeds", 109), ("working-y", 108),
                             ("price", 16), ("observations", 0), ("tick", 0), ("book", 0), ("farm", 57)]:
            with self.subTest(name=name):
                data = bank.accounts[name]["data"]
                raw = bytearray(base64.b64decode(data[0]))
                raw[offset] ^= 1
                if name == "farm":
                    raw[57:65] = bytes(8)
                with patch.dict(bank.accounts[name], data=[base64.b64encode(raw).decode(), "base64"]):
                    with self.assertRaises(Refused):
                        bank.snapshot()
        with patch.dict(bank.accounts["price"], owner=str(DLMM)), self.assertRaises(Refused):
            bank.snapshot()
        with patch.dict(bank.accounts, observations=None), self.assertRaises(Refused):
            bank.snapshot("observe")
        with patch.dict(bank.accounts["price"], data=["A" * 32, "base64"]), self.assertRaises(Refused):
            bank.snapshot()


class RpcFixture(unittest.TestCase):
    abi = V3

    def setUp(self):
        cfg, self.bank = fixture(self.abi)
        self.raw = json.dumps(cfg).encode()
        self.args = ["--version", self.abi[-2:], "--config", "unused",
                     "--payer", str(self.bank.keys["payer"]), "--action", "buy"]
        self.requests = []
        self.hash = str(Hash.new_unique())
        self.responses = dict(getGenesisHash=GENESIS, getBlockHeight=100,
                              getMultipleAccounts=self.context(list(self.bank.accounts.values())),
                              getLatestBlockhash=self.context(dict(blockhash=self.hash, lastValidBlockHeight=150), 1),
                              simulateTransaction=self.context(dict(err=None, unitsConsumed=60000,
                                                                   innerInstructions=[]), 2))

    def context(self, value, offset=0):
        return dict(context=dict(slot=SLOT + offset), value=value)

    def invoke(self, *options, http=200, wrong_id=False):
        out, err = io.StringIO(), io.StringIO()
        env = {"KEEPER_RPC_URL": "https://rpc.invalid/v1?key=REDACT", "KEEPER_MANIFEST_SHA256": digest(self.raw)}
        with patch.dict(os.environ, env), patch.object(Path, "read_bytes", return_value=self.raw), \
                patch("keeper.rpc.http.client.HTTPSConnection") as transport, \
                patch("keeper.__main__.time.sleep") as sleep, \
                redirect_stdout(out), redirect_stderr(err):
            self.sleep = sleep
            conn = transport.return_value
            response = conn.getresponse.return_value
            response.status = http

            def post(verb, path, body, headers):
                self.assertEqual((verb, path), ("POST", "/v1?key=REDACT"))
                msg = json.loads(body)
                self.requests.append(msg)
                value = self.responses[msg["method"]]
                if isinstance(value, list):
                    value = value.pop(0)
                envelope = dict(jsonrpc="2.0", id=msg["id"] + int(wrong_id), result=value)
                if value is None:
                    envelope.pop("result")
                    envelope.update(error=dict(code=-32016, message="REDACT"))
                response.read.return_value = json.dumps(envelope).encode()

            conn.request.side_effect = post
            status = main(self.args + list(options))
        self.assertNotIn("REDACT", out.getvalue() + err.getvalue())
        return status, out.getvalue(), err.getvalue()

class RpcTests(RpcFixture):
    def test_wire_over_rpc(self):
        status, output, _ = self.invoke("--once", "--prepare")
        self.assertEqual(status, 0)
        self.assertEqual([r["method"] for r in self.requests], ["getGenesisHash", "getMultipleAccounts",
                         "getLatestBlockhash", "simulateTransaction", "simulateTransaction", "getBlockHeight"])
        self.assertEqual(self.requests[1]["params"][0], list(map(str, self.bank.keys.values())))
        self.assertEqual(self.requests[2]["params"][0]["minContextSlot"], SLOT)
        wire, options = self.requests[4]["params"]
        self.assertEqual(options, dict(minContextSlot=SLOT+2, encoding="base64", sigVerify=False,
                                       replaceRecentBlockhash=False, innerInstructions=True, commitment="confirmed"))
        self.assertEqual(json.loads(output)["candidates"][0]["unsignedTransactionBase64"], wire)
        tx = Transaction.from_bytes(base64.b64decode(wire))
        self.assertEqual(str(tx.message.recent_blockhash), self.hash)
        self.assertEqual(tx.message.instructions[0].data, pack("<BI", 2, 72000))
        self.assertFalse(tx.is_signed())

    def test_band_turn_exports_only_tag_two_and_bad_tick_stops_before_simulation(self):
        self.args[-1] = "reprice"
        price = pack("<4Q", NOW - 30, 100, 100, 100)
        self.bank.accounts["price"]["data"][0] = base64.b64encode(price).decode()
        status, output, _ = self.invoke("--prepare")
        self.assertEqual(status, 0)
        candidate, = json.loads(output)["candidates"]
        tx = Transaction.from_bytes(base64.b64decode(candidate["unsignedTransactionBase64"]))
        self.assertEqual(tx.message.instructions[1].data, b"\x02")
        self.assertFalse(tx.is_signed())
        self.requests.clear()
        tick = pack("<BQQ", 3, NOW - 900, 100) + bytes(88) + b"\x0a"
        self.bank.accounts["tick"]["data"][0] = base64.b64encode(tick).decode()
        status, output, errors = self.invoke("--prepare")
        self.assertEqual((status, output), (1, ""))
        self.assertIn("sale remainder", errors)
        self.assertEqual([r["method"] for r in self.requests], ["getGenesisHash", "getMultipleAccounts"])

    def test_bounded_watch(self):
        status, output, _ = self.invoke("--watch", "--polls", "2", "--dry-run")
        self.assertEqual(status, 0)
        self.assertEqual(len(output.splitlines()), 2)
        self.assertNotIn("unsignedTransactionBase64", output)
        self.assertEqual(sum(r["method"] == "getGenesisHash" for r in self.requests), 2)
        self.assertEqual(self.requests[7]["params"][1]["minContextSlot"], SLOT)

    def test_failed_final_simulation_never_exports(self):
        self.responses["simulateTransaction"] = [self.responses["simulateTransaction"],
                                                  self.context(dict(err="BlockhashNotFound"), 3)]
        status, output, _ = self.invoke("--prepare")
        self.assertEqual(status, 1)
        self.assertIn("BlockhashNotFound", output)
        self.assertNotIn("unsignedTransactionBase64", output)

    def test_observation_no_system_cpi(self):
        self.args[-1] = "observe"
        status, output, _ = self.invoke("--prepare")
        self.assertEqual(status, 0)
        self.assertIn("unsignedTransactionBase64", output)
        self.responses["simulateTransaction"]["value"]["innerInstructions"] = [{"index": 1}]
        status, output, _ = self.invoke("--prepare")
        self.assertEqual(status, 1)
        self.assertNotIn("unsignedTransactionBase64", output)

    def test_watch_recovers_with_fresh_snapshot(self):
        self.responses["getMultipleAccounts"] = [None, self.responses["getMultipleAccounts"]]
        status, output, errors = self.invoke("--watch", "--polls", "2")
        self.assertEqual(status, 1)
        self.assertEqual(json.loads(errors)["poll"], 1)
        self.assertEqual(json.loads(output)["candidates"][0]["action"], "buy")

    def test_cli_rejects_extra_powers(self):
        for option in ("--amount", "--destination", "--signer", "--send", "--action"):
            with self.subTest(option=option), self.assertRaises(SystemExit):
                self.invoke(option, "3")
        self.assertEqual(self.requests, [])
        self.assertEqual(self.invoke("--version", "v4")[0], 2)
        self.args[-1] = "request"
        with self.assertRaises(SystemExit) as rejected:
            self.invoke("--consent", "--max-fee-lamports", "1")
        self.assertEqual(rejected.exception.code, 2)
        self.assertEqual(self.requests, [])

    def test_refuse_rpc_failures(self):
        for method, bad in [("getGenesisHash", "wrong"), ("getMultipleAccounts", self.context([])),
                            ("getLatestBlockhash", self.context(dict(blockhash="!", lastValidBlockHeight=101))),
                            ("simulateTransaction", self.context(dict(err=None, unitsConsumed=50))),
                            ("simulateTransaction", self.context({}, 2)), ("simulateTransaction", None),
                            ("getBlockHeight", 150)]:
            with self.subTest(method=method), patch.dict(self.responses, {method: bad}):
                status, output, _ = self.invoke("--prepare")
                self.assertEqual(status, 1)
                self.assertNotIn("unsignedTransactionBase64", output)
        self.assertEqual(self.invoke(http=429)[0], 1)
        self.assertEqual(self.invoke(wrong_id=True)[0], 1)
        with self.assertRaises(Refused):
            RPC("https://rpc.invalid").call("sendTransaction")

    def test_program_failure(self):
        error = dict(InstructionError=[1, dict(Custom=6056)])
        self.responses["simulateTransaction"] = self.context(
            dict(err=error, logs=[f"Program {DLMM} failed: custom program error"]), 2)
        status, output, _ = self.invoke("--prepare")
        self.assertEqual(status, 1)
        self.assertIn("6056", output)
        self.assertIn(str(DLMM), output)
        self.assertNotIn("unsignedTransactionBase64", output)

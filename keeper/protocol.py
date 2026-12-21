"""Reviewed release bindings, canonical account order and permissionless work."""

import hashlib
import json
import re
from dataclasses import dataclass, field
from pathlib import Path
from struct import pack

from solders.compute_budget import ID as COMPUTE, set_compute_unit_limit
from solders.hash import Hash
from solders.instruction import AccountMeta, Instruction
from solders.message import Message
from solders.pubkey import Pubkey
from solders.sysvar import CLOCK
from solders.transaction import Transaction

GENESIS = "5eykt4UsFv8P8NJdTREpY1vzqKqZKvdpKuc147dw2N9d"
DLMM = Pubkey.from_string("LBUZKhRxPF3XUpBCjp4YzTKgLccjZhTSDM9YuVaPwxo")
CP = Pubkey.from_string("cpamdpZCGKUy5JxQXB4dcpGPiikHawvSWAd6mEn1sGG")
LEAN = Pubkey.from_string("9NEgTJH6AD3deyLiWstiSPJ81whV5FArjpXXmkV83fbs")
LEAN_INSTANT = Pubkey.from_string("5QF8ShqABQuYEyA1WESXtKYKVmvAVTD1cBgQtJAUbyDq")
# Frozen Lean SOL DAMM v2 executables. LEAN remains the v5 Split default.
LEAN_BUILDS = {
    LEAN: (68_152, "2e1c6ebdf14be80d924cc9d1a64f765898ba0b77d45dd5bee89496a3b53661ab"),
    LEAN_INSTANT: (69_032, "7932bffd0748c69e1a39a0348690b999986f8455687b3d9998437777e7720792"),
}
ATA = Pubkey.from_string("ATokenGPvbdGVxr1b2hvZbsiqW5xWH25efTNsLJA8knL")
TOKEN_2022 = Pubkey.from_string("TokenzQdBNbLqP5VEhdkAS6EPFLC1PHnBqCXEpPxuEb")
ILM_BASE = Pubkey.from_string("MFGQxwAmB91SwuYX36okv2Qmdc9aMuHTwWGUrp4AtB1")
TOKEN = Pubkey.from_string("TokenkegQfeZyiNwAJbNbGKPFXCWuBvf9Ss623VQ5DA")
WSOL = Pubkey.from_string("So11111111111111111111111111111111111111112")
LOADER = Pubkey.from_string("BPFLoaderUpgradeab1e11111111111111111111111")
SYSTEM = Pubkey.default()
PROGRAMS = ("market", "observer", "dlmm")
V3 = "integrated-price32-v3"
V4 = "integrated-price520-v4"
V5 = "integrated-price520-v5"
VERSIONS = {"v5": V5, "v4": V4, "v3": V3}
DAMM_PROGRAMS = ("market", "observer", "cp")
DEFAULT_LIMIT = 600_000


class Refused(Exception):
    """Safe, operator-facing error. Never include RPC URLs or arbitrary response bodies."""


def require(ok, reason):
    if not ok:
        raise Refused(reason)


def public_key(value):
    require(isinstance(value, str), "expected a public address")
    try:
        return Pubkey.from_string(value)
    except ValueError:
        raise Refused("invalid public address") from None


def unique_fields(items):
    obj = dict(items)
    require(len(obj) == len(items), "duplicate JSON field")
    return obj


def digest(data):
    return hashlib.sha256(data).hexdigest()


def pda(program, *seeds):
    return Pubkey.find_program_address([bytes(s) for s in seeds], program)[0]


def classic_pair(x):
    return pda(DLMM, ILM_BASE, *sorted([x, WSOL], key=bytes))


def damm_pool(x):
    return pda(CP, b"cpool", *sorted((x, WSOL), key=bytes, reverse=True))


def inherited_position(holder, lp_key):
    """Lean transfers this NFT to the holder's ATA during Finalize."""
    return dict(passive=lp_key, passivePosition=pda(CP, b"position", lp_key),
                passiveNFTAccount=pda(ATA, holder, TOKEN_2022, lp_key))


def damm_eligible_at(last):
    due = last + 120
    require(due < 2**64, "DAMM settlement time overflow")
    return due


def damm_addresses(market, observer, x, payer, launch=None, passive=None, *, lean_program=LEAN):
    """Build-time roles, plus custody roles once the launch and lpKey are known."""
    require(all(isinstance(k, Pubkey) for k in (market, observer, x, payer))
            and payer.is_on_curve(), "invalid bindings or payer")
    require(isinstance(lean_program, Pubkey) and lean_program in LEAN_BUILDS, "unsupported leanProgram")
    pool = damm_pool(x)
    keys = dict(market=market, observer=observer, x=x, y=WSOL, payer=payer,
                token=TOKEN, cp=CP, lean=lean_program, clock=CLOCK, system=SYSTEM, compute=COMPUTE,
                pool=pool, pool_authority=pda(CP, b"pool_authority"),
                event=pda(CP, b"__event_authority"),
                rx=pda(CP, b"token_vault", x, pool), ry=pda(CP, b"token_vault", WSOL, pool))
    for role in (*DAMM_PROGRAMS, "lean"):
        keys[role + "_data"] = pda(LOADER, keys[role])
    for seed in ("farm", "tick", "book", "asset", "proceeds", "treasury", "lp",
                 "position", "mint", "working-x", "working-y"):
        keys[seed] = pda(market, seed.encode())
    for seed in ("price", "observations"):
        keys[seed] = pda(observer, seed.encode())
    keys["workPosition"] = pda(CP, b"position", keys["position"])
    keys["workNFTAccount"] = pda(CP, b"position_nft_account", keys["position"])
    if launch is not None or passive is not None:
        require(isinstance(launch, Pubkey) and isinstance(passive, Pubkey), "missing launch or lpKey")
        keys.update(launch=launch, **inherited_position(keys["mint"], passive))
    require(len(set(keys.values()) | {LOADER, TOKEN_2022, ATA}) == len(keys) + 3,
            "aliased DAMM account")
    return keys


@dataclass(frozen=True)
class Release:
    market: Pubkey
    observer: Pubkey
    x: Pubkey
    pair: Pubkey
    fee_wallet: Pubkey
    code: dict[str, str]
    venue_authority: Pubkey | None
    abi: str = V5
    launch: Pubkey | None = field(default=None, kw_only=True)
    lp_key: Pubkey | None = field(default=None, kw_only=True)
    lean_program: Pubkey = field(default=LEAN, kw_only=True)

    @property
    def authorities(self):
        return {"cp" if self.abi == V5 else "dlmm": self.venue_authority}

    @property
    def programs(self):
        if self.abi == V5:
            return DAMM_PROGRAMS
        require(self.abi in (V3, V4), "unsupported keeper ABI")
        return PROGRAMS + ("orao",) if self.abi == V4 else PROGRAMS

    @classmethod
    def load(cls, file: Path, pin: str):
        require(re.fullmatch("[0-9a-f]{64}", pin), "set trusted KEEPER_MANIFEST_SHA256")
        try:
            raw = file.read_bytes()
            require(digest(raw) == pin, "release manifest digest mismatch")
            cfg = json.loads(raw, object_pairs_hook=unique_fields)
        except (OSError, ValueError, RecursionError):
            raise Refused("unreadable release manifest") from None
        require(isinstance(cfg, dict) and cfg.get("cluster") == "mainnet-beta"
                and cfg.get("abi") in VERSIONS.values(),
                "wrong cluster or ABI")
        damm = cfg["abi"] == V5
        names = ("market", "observer", "x", "pool" if damm else "pair", "fee_wallet")
        venue_pin = "cp_authority" if damm else "dlmm_authority"
        fields = {"cluster", "abi", *names, "code", venue_pin}
        if damm:
            fields.update(("launch", "lpKey"))
            if "leanProgram" in cfg:
                fields.add("leanProgram")
        if cfg["abi"] == V4:
            fields.add("orao_authority")
        require(set(cfg) == fields, "unexpected manifest fields")
        keys = [public_key(cfg[k]) for k in names]
        sale = dict(launch=public_key(cfg["launch"]), lp_key=public_key(cfg["lpKey"])) if damm else {}
        if "leanProgram" in cfg:
            sale["lean_program"] = public_key(cfg["leanProgram"])
            require(sale["lean_program"] in LEAN_BUILDS, "unsupported leanProgram")
        require(all(len(set(bytes(k))) > 1 for k in (*keys, *sale.values())), "placeholder or lab address")
        require(pda(SYSTEM, b"bungeefi-treasury-lab") not in (*keys, *sale.values()), "local lab program")
        authority = None if cfg[venue_pin] is None else public_key(cfg[venue_pin])
        code = cfg["code"]
        if cfg["abi"] == V4:
            provider = cfg["orao_authority"]
            release = V4Release(*keys, code, authority, V4, None if provider is None else public_key(provider))
        else:
            release = cls(*keys, code, authority, cfg["abi"], **sale)
        require(isinstance(code, dict) and set(code) == set(release.programs) and
                all(isinstance(v, str) and re.fullmatch("[0-9a-f]{64}", v)
                    for v in code.values()), "invalid program digest pins")
        return release

    def addresses(self, payer):
        require(isinstance(payer, Pubkey) and payer.is_on_curve(), "payer must be an on-curve public key")
        if self.abi == V5:
            require(self.launch is not None and self.lp_key is not None, "missing launch or lpKey")
            k = damm_addresses(self.market, self.observer, self.x, payer, self.launch, self.lp_key,
                               lean_program=self.lean_program)
            require(k["pool"] == self.pair, "unexpected DAMM pool")
            self._exclude(k, TOKEN_2022, ATA)
            return k
        require(self.pair == classic_pair(self.x), "unexpected classic DLMM pair")
        k = dict(payer=payer, market=self.market, observer=self.observer, x=self.x,
                 y=WSOL, pair=self.pair, token=TOKEN, dlmm=DLMM, clock=CLOCK,
                 system=SYSTEM, compute=COMPUTE, event=pda(DLMM, b"__event_authority"),
                 rx=pda(DLMM, self.pair, self.x), ry=pda(DLMM, self.pair, WSOL),
                 oracle=pda(DLMM, b"oracle", self.pair))
        for index, name in enumerate(("lo", "hi")):
            k[name] = pda(DLMM, b"bin_array", self.pair, pack("<q", index))
        if self.abi == V4:
            from .live import NETWORK, ORAO

            k.update(orao=ORAO, orao_network=NETWORK)
        for role in self.programs:
            k[role + "_data"] = pda(LOADER, k[role])
        for seed in ("farm", "tick", "book", "asset", "proceeds", "treasury",
                     "lp", "position", "mint", "working-x", "working-y"):
            k[seed] = pda(self.market, seed.encode())
        for seed in ("price", "observations"):
            k[seed] = pda(self.observer, seed.encode())
        self._exclude(k, ILM_BASE)
        return k

    def _exclude(self, keys, *extra):
        reserved = [*keys.values(), self.fee_wallet, LOADER, *extra]
        reserved.extend(set(self.authorities.values()) - {None})
        require(len(set(reserved)) == len(reserved), "account alias or excluded fee wallet")


@dataclass(frozen=True)
class V4Release(Release):
    """The archived DLMM manifest alone has a second upgrade authority."""
    abi: str = V4
    orao_authority: Pubkey | None = None

    @property
    def authorities(self):
        return dict(super().authorities, orao=self.orao_authority)


# A suffix marks write access. Only the observer sees the payer in its metas.
SWAP = "book+ price treasury asset+ proceeds+ pair+ rx+ ry+ oracle+ lo+ event x+ y token dlmm"
ABI = {
    "sale": ("market", 0, SWAP),
    "buy": ("market", 1, SWAP + " farm+"),
    "reprice": ("market", 2, "tick+ price lp working-x+ working-y+ pair+ rx+ ry+ lo+ event "
                "x+ y token dlmm hi+ position+ mint asset+ book+ farm+"),
    "observe": ("observer", 0, "payer+ price+ observations+ pair oracle system"),
}


def unsigned(keys, action, blockhash: Hash, limit: int):
    require(isinstance(action, str) and action in ABI, "unsupported keeper action")
    require("cp" not in keys and "pool" not in keys, "DAMM requires v5 builders")
    require(action != "reprice" or not ({"orao", "request", "orao_network"} & keys.keys()),
            "live reprice requires a committed request")
    program, tag, roles = ABI[action]
    metas = []
    for entry in roles.split():
        name = entry.removesuffix("+")
        metas.append(AccountMeta(keys[name], name == "payer", entry.endswith("+")))
    ix = Instruction(keys[program], bytes([tag]), metas)
    return compile_unsigned(keys["payer"], blockhash, limit, ix)


def compile_unsigned(payer, blockhash, limit, *instructions):
    msg = Message.new_with_blockhash([set_compute_unit_limit(limit), *instructions], payer, blockhash)
    tx = Transaction.new_unsigned(msg)
    tx.sanitize()
    wire = bytes(tx)
    require(len(wire) <= 1232 and [bytes(s) for s in tx.signatures] == [bytes(64)],
            "unexpected transaction size or signer count")
    return wire


@dataclass(frozen=True)
class Snapshot:
    now: int
    observed: int
    price: int
    high: int
    prior: int
    sample_due: bool
    tick: int
    tick_high: int
    pending: int
    accounted: int
    start: int
    budget: int
    last: int
    spent: int
    sale_at: int
    buy_at: int

    def eligible(self, *, abi=V5):
        # Only screen for useful work. The on-chain calls set all quantities.
        require(abi in VERSIONS.values(), "unsupported keeper ABI")
        actions = ["observe"] if self.sample_due else []
        if not self.price or self.now - self.observed > 90:
            return actions
        turn = self.now // 900
        if (self.pending and self.price * 100 > self.high * 95
                and (not self.sale_at or self.now - self.sale_at >= 900)):
            actions.append("sale")
        if (self.accounted and self.price * 5 <= self.high * 4 and self.last <= turn
                and (not self.buy_at or self.now - self.buy_at >= 900)):
            elapsed = turn - self.start
            if (not self.budget or elapsed >= 24 or
                    (self.spent < self.budget and elapsed < self.budget)):
                actions.append("buy")
        # V4 needs a separate check against its archived provider account.
        if abi == V5 and self.now >= damm_eligible_at(self.tick) and self.high >= self.tick_high:
            actions.append("reprice")
        if abi == V3 and self.now - self.tick >= 900 and self.prior >= self.tick_high:
            actions.append("reprice")
        return actions

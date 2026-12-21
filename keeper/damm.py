"""Permissionless DAMM v2 (v5) instructions. No network, key store or signing.

Use addresses() to derive the role map. The offline caller authenticates the
bank, venue, custody and ledgers. The polling CLI does that in accounts.Bank.
"""

from dataclasses import dataclass
from struct import Struct

from solders.hash import Hash
from solders.instruction import AccountMeta, Instruction
from solders.pubkey import Pubkey
from solders.transaction import Transaction

from .damm_state import decode_pool, observation_due
from .protocol import (CP, DEFAULT_LIMIT, compile_unsigned, damm_addresses as addresses,
                       damm_eligible_at, pda, require)
from .rates import _key, _read, _u64, accrual_intervals, decode_feed, read_feed, sample_rate

TICK = Struct("<BQQBQQ")
REPRICE_LIMIT = 1_400_000
SWAP = "book+ price treasury asset+ proceeds+ pool+ rx+ ry+ pool_authority event x+ y token cp"
REPRICE = ("tick+ price lp working-x+ working-y+ pool+ rx+ ry+ pool_authority event "
           "x+ y token cp workPosition+ workNFTAccount mint asset+ book+ observations farm+")
ABI = {
    "observe": ("observer", 0, "payer+ price+ observations+ pool system"),
    "sale": ("market", 0, SWAP),
    "buy": ("market", 1, SWAP + " farm+"),
    "reprice": ("market", 2, REPRICE),
}


@dataclass(frozen=True)
class Tick:
    last: int
    high: int
    remainder: int
    dust_x: int
    dust_y: int


def read_tick(keys, accounts, now):
    market, key = _key(keys, "market"), _key(keys, "tick")
    require(key == pda(market, b"tick"), "wrong tick PDA")
    raw = _read(accounts, key, market, "tick")
    require(len(raw) == TICK.size, "invalid DAMM tick size")
    version, last, high, remainder, dust_x, dust_y = TICK.unpack(raw)
    require(version == 5 and _u64(now) and 0 < last <= now and remainder < 10,
            "invalid DAMM tick")
    return Tick(last, high, remainder, dust_x, dust_y)


def eligible_at(keys, accounts, now):
    """First eligible chain Clock second, independent of the local polling cadence."""
    return damm_eligible_at(read_tick(keys, accounts, now).last)


def settlement_intervals(keys, accounts, now):
    tick = read_tick(keys, accounts, now)
    require(now >= damm_eligible_at(tick.last), "settlement too early")
    return accrual_intervals(keys, accounts, now, tick)


def _checked(keys):
    roles = ("market", "observer", "x", "payer", "launch", "passive")
    expected = addresses(*(_key(keys, role) for role in roles), lean_program=_key(keys, "lean"))
    for role, key in expected.items():
        require(keys.get(role) == key, f"wrong or missing {role}")
    checked = dict(keys)
    require(checked.keys() <= expected.keys() | {"fee_wallet"}
            and all(isinstance(key, Pubkey) for key in checked.values()), "invalid DAMM roles")
    require(len(set(checked.values())) == len(checked), "aliased or excluded account")
    return checked


def _instruction(keys, action):
    program, tag, roles = ABI[action]
    metas = []
    for entry in roles.split():
        role = entry.removesuffix("+")
        metas.append(AccountMeta(keys[role], role == "payer", entry.endswith("+")))
    return Instruction(keys[program], bytes([tag]), metas)


def reprice_instruction(keys, accounts, now):
    settlement_intervals(keys, accounts, now)
    return _instruction(_checked(keys), "reprice")


def swap_instruction(keys, accounts, now, *, action):
    require(action in ("sale", "buy"), "unsupported treasury action")
    rows = read_feed(keys, accounts, now)
    require(rows, "unpublished live feed")
    _, price, high, *_ = rows[0]
    require(price * 100 > high * 95 if action == "sale" else price * 5 <= high * 4,
            "treasury price threshold not met")
    return _instruction(_checked(keys), action)


def observe_instruction(keys, accounts, now):
    keys = _checked(keys)
    raw = _read(accounts, keys["price"], keys["observer"], "price")
    rows = decode_feed(raw, now, allow_stale=True)
    history = _read(accounts, keys["observations"], keys["observer"], "observations")
    require(observation_due(history, rows, now), "observation too early")
    pool = decode_pool(keys, _read(accounts, keys["pool"], CP, "pool"), now)
    require(pool.spot, "DAMM spot below one lamport per X")
    return _instruction(keys, "observe")


def unsigned(keys, accounts, now, blockhash, *, action, limit=None):
    """One budget instruction and one fixed one-byte tag. No caller-supplied route."""
    ceiling = REPRICE_LIMIT if action == "reprice" else DEFAULT_LIMIT
    if limit is None:
        limit = ceiling
    require(isinstance(blockhash, Hash) and blockhash != Hash.default()
            and type(limit) is int and 0 < limit <= ceiling, "invalid blockhash or compute limit")
    require(isinstance(action, str) and action in ABI, "unsupported DAMM action")
    if action == "reprice":
        ix = reprice_instruction(keys, accounts, now)
    elif action == "observe":
        ix = observe_instruction(keys, accounts, now)
    else:
        ix = swap_instruction(keys, accounts, now, action=action)
    return compile_unsigned(keys["payer"], blockhash, limit, ix)


def verify_unsigned(wire, keys, accounts, now, blockhash, **options):
    expected = unsigned(keys, accounts, now, blockhash, **options)
    require(isinstance(wire, bytes) and wire == expected, "DAMM transaction mismatch")
    return Transaction.from_bytes(expected)

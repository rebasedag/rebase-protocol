"""Archived DLMM live-rate v4. Public snapshots in, unsigned legacy bytes out.

keys is a validated role -> Pubkey map. accounts maps public addresses to
solders Account snapshots from one bank, with None for an observed absence.
Only the new live-rate inputs are decoded here. See README for trust boundaries.
"""

from dataclasses import dataclass
from hashlib import sha256
from struct import Struct, pack, unpack_from

from solders.account import Account
from solders.compute_budget import ID as COMPUTE
from solders.hash import Hash
from solders.instruction import AccountMeta, Instruction
from solders.pubkey import Pubkey
from solders.transaction import Transaction

from .protocol import DEFAULT_LIMIT, DLMM, SYSTEM, TOKEN, WSOL, classic_pair, compile_unsigned, pda, require
# Keep the historical rate helpers available to the comparison simulators.
from .rates import (FEED_TAG, READING, _key, _read, _region, _reset, _u64, accrual_intervals,
                    decode_feed, read_feed, sample_rate)

ORAO = Pubkey.from_string("VRFzZoJdhFWL8rkvu87LpKM3RbcVezpMEc6X5GVDr7y")
NETWORK = pda(ORAO, b"orao-vrf-network-configuration")
NETWORK_TAG = sha256(b"account:NetworkState").digest()[:8]
RESULT_TAG = sha256(b"account:RandomnessV2").digest()[:8]
TICK = Struct("<BQQB32sQQBB6s")
REPRICE_LIMIT = 800_000
REQUEST_LIMIT = DEFAULT_LIMIT
REQUEST = "tick+ payer+ orao_network+ orao_treasury+ request+ system orao"
REPRICE = ("tick+ price lp working-x+ working-y+ pair+ rx+ ry+ lo+ event "
           "x+ y token dlmm hi+ position+ mint asset+ book+ request farm+")


@dataclass(frozen=True)
class Tick:
    last: int
    high: int
    remainder: int
    request: Pubkey | None
    requested_at: int
    carry: int = 0
    direction: int = 0
    bin_id: int = 0


@dataclass(frozen=True)
class Quote:
    request: Pubkey
    treasury: Pubkey
    fee_lamports: int


def read_tick(keys, accounts, now):
    market, key = _key(keys, "market"), _key(keys, "tick")
    require(key == pda(market, b"tick"), "wrong tick PDA")
    raw = _read(accounts, key, market, "tick")
    require(len(raw) == TICK.size, "invalid live tick size")
    version, last, high, remainder, request, at = unpack_from("<BQQB32sQ", raw)
    require(version == 4 and _u64(now) and 0 < last <= now and remainder < 10,
            "invalid live tick")
    require((not any(request) and at == 0) or (any(request) and last <= at <= now),
            "inconsistent request commitment")
    carry, direction, bin_id, reserved = unpack_from("<QBB6s", raw, 58)
    if keys.get("range_lab") is True:
        require(1 <= reserved[0] <= 40 and reserved[1] < reserved[0] and not any(reserved[2:]),
                "invalid range checkpoint")
    else:
        require(not any(reserved), "nonzero reserved tick fields")
    require((carry == direction == bin_id == 0) or
            (0 < carry < 10**9 and direction in (1, 2) and bin_id < 70 and high > 0),
            "invalid live sub-bin carry")
    return Tick(last, high, remainder, Pubkey.from_bytes(request) if at else None, at,
                carry, direction, bin_id)


def request_force(market, payer, last):
    require(isinstance(market, Pubkey) and isinstance(payer, Pubkey) and _u64(last) and last,
            "invalid request context")
    return sha256(b"rebase/interval/v1" + bytes(market) + bytes(payer) + pack("<Q", last)).digest()


def request_address(market, payer, last):
    return pda(ORAO, b"orao-vrf-randomness-request", request_force(market, payer, last))


def request_quote(keys, accounts, now):
    """Read the native ORAO fee. Account funding and chain fees are separate."""
    return _quote(keys, accounts, read_tick(keys, accounts, now))


def _quote(keys, accounts, tick):
    require(tick.request is None, "request already committed")
    request = request_address(keys["market"], _key(keys, "payer"), tick.last)
    data = _read(accounts, NETWORK, ORAO, "ORAO network")
    require(len(data) == 472 and data[:8] == NETWORK_TAG, "invalid ORAO NetworkState")
    treasury = Pubkey.from_bytes(data[40:72])
    fee, count = unpack_from("<QI", data, 72)
    require(1 <= count <= 10, "invalid ORAO authority count")
    option = 84 + count * 32
    require(data[option] in (0, 1) and option + 1 + 72 * data[option] + 8 <= len(data),
            "invalid ORAO network config")
    require(treasury != SYSTEM, "missing ORAO treasury")
    return Quote(request, treasury, fee)


def _eligible_at(market, tick, accounts):
    require(tick.request is not None, "no committed request")
    data = _read(accounts, tick.request, ORAO, "ORAO request")
    require(len(data) >= 73 and data[:8] == RESULT_TAG, "invalid ORAO RandomnessV2")
    # The original request payer can differ from the permissionless settler.
    client = Pubkey.from_bytes(data[9:41])
    require(client != SYSTEM and data[41:73] == request_force(market, client, tick.last)
            and tick.request == request_address(market, client, tick.last), "wrong ORAO commitment")
    if data[8] == 0:
        require(len(data) == 749 and unpack_from("<I", data, 73)[0] <= 7, "invalid pending request")
        return None
    require(data[8] == 1 and len(data) == 137 and any(data[73:]), "invalid fulfilled request")
    due = tick.requested_at + 120 + unpack_from("<Q", data, 73)[0] % 181
    require(_u64(due), "request time overflow")
    return due


def eligible_at(keys, accounts, now):
    """Earliest settlement timestamp, or None for a validated pending request."""
    tick = read_tick(keys, accounts, now)
    return _eligible_at(keys["market"], tick, accounts)


def _settlement(keys, accounts, now, tick):
    due = _eligible_at(keys["market"], tick, accounts)
    require(due is not None and now >= due, "ORAO pending or settlement too early")
    return accrual_intervals(keys, accounts, now, tick)


def settlement_intervals(keys, accounts, now):
    """Chronological intervals since the last change between mint, pause and burn."""
    return _settlement(keys, accounts, now, read_tick(keys, accounts, now))


def _instruction(keys, tag, roles, **derived):
    for name, value in derived.items():
        require(keys.get(name, value) == value, f"wrong {name}")
    keys = {**keys, **derived}
    payer, market = _key(keys, "payer"), _key(keys, "market")
    require(payer.is_on_curve(), "invalid payer")
    metas = []
    for entry in roles.split():
        role = entry.removesuffix("+")
        metas.append(AccountMeta(_key(keys, role), role == "payer", entry.endswith("+")))
    used = [market, COMPUTE, *(meta.pubkey for meta in metas)]
    if tag == 2:
        used.extend((payer, keys["observer"], SYSTEM, ORAO, NETWORK))
    for name in ("fee_wallet", "treasury", "proceeds"):
        if name in keys:
            used.append(_key(keys, name))
    require(len(used) == len(set(used)), "aliased or excluded account")
    return Instruction(market, bytes([tag]), metas)


def request_instruction(keys, accounts, now, *, consent=False, max_fee_lamports=None):
    """Tag 4. The cap only checks the snapshot's SOL request fee."""
    return _paid_request(keys, accounts, request_quote(keys, accounts, now), consent, max_fee_lamports)


def _paid_request(keys, accounts, quote, consent, max_fee_lamports):
    require(consent is True and _u64(max_fee_lamports), "explicit consent and ORAO fee cap required")
    require(quote.fee_lamports <= max_fee_lamports, "ORAO request fee exceeds cap")
    require(quote.request in accounts, "missing request account lookup")
    existing = accounts[quote.request]
    require(existing is None or (isinstance(existing, Account) and existing.owner == SYSTEM
                                 and not existing.executable and not existing.data),
            "ORAO request already allocated")
    return _instruction(keys, 4, REQUEST, system=SYSTEM, orao=ORAO, orao_network=NETWORK,
                        orao_treasury=quote.treasury, request=quote.request)


def range_route(keys, accounts, now, *, extend=False):
    """Local multi-position fixture. Derive the only admissible route from this bank."""
    require(keys.get("range_lab") is True, "range fixture required")
    read_tick(keys, accounts, now)
    market, pair = _key(keys,"market"), _key(keys,"pair")
    require(pair == classic_pair(_key(keys,"x")), "wrong pair")
    count = accounts[keys["tick"]].data[68]
    raw = _read(accounts, pair, DLMM, "pair")
    require(len(raw)==904 and raw[:8]==bytes([33,11,49,98,181,101,177,13]) and
            raw[80:83]==bytes([50,0,0]) and raw[88:120]==bytes(keys["x"]) and
            raw[120:152]==bytes(WSOL), "invalid range pair")
    current = unpack_from("<i",raw,76)[0] // 70
    require(0 <= current < count, "active price outside funded ranges")
    index = count if extend else current
    require(index<40, "all launch positions funded")
    pos = pda(market,b"position",bytes([index])) if index else pda(market,b"position")
    return dict(position=pos, lo=pda(DLMM,b"bin_array",pair,pack("<q",index)),
                hi=pda(DLMM,b"bin_array",pair,pack("<q",index+1)))


def extend_instruction(keys, accounts, now):
    """A payer may fund the next position. No rebase, price or amount arguments."""
    route=range_route(keys,accounts,now,extend=True)
    pair=keys["pair"]
    for name in ("lp","working-x","working-y","mint","asset","book"):
        require(_key(keys,name)==pda(keys["market"],name.encode()), f"wrong {name} PDA")
    roles=REPRICE.split(" request ")[0]+" payer+ system rent"
    return _instruction({**keys,**route},5,roles,dlmm=DLMM,token=TOKEN,y=WSOL,
                        system=SYSTEM,rent=Pubkey.from_string("SysvarRent111111111111111111111111111111111"),
                        rx=pda(DLMM,pair,keys["x"]),ry=pda(DLMM,pair,WSOL),
                        event=pda(DLMM,b"__event_authority"))


def reprice_instruction(keys, accounts, now):
    """Tag 2. The market integrates prices and decides the supply change."""
    tick = read_tick(keys, accounts, now)
    _settlement(keys, accounts, now, tick)
    pair = _key(keys, "pair")
    require(pair == classic_pair(_key(keys, "x")), "wrong classic pair")
    if keys.get("range_lab") is True:
        route=range_route(keys,accounts,now)
    else:
        route=dict(position=pda(keys["market"],b"position"),
                   lo=pda(DLMM,b"bin_array",pair,pack("<q",0)),
                   hi=pda(DLMM,b"bin_array",pair,pack("<q",1)))
    require(_key(keys,"position")==route["position"],"wrong position PDA")
    for name in ("lp", "working-x", "working-y", "mint", "asset", "book", "farm"):
        require(_key(keys, name) == pda(keys["market"], name.encode()), f"wrong {name} PDA")
    return _instruction(keys, 2, REPRICE, request=tick.request, dlmm=DLMM, token=TOKEN, y=WSOL,
                        rx=pda(DLMM, pair, keys["x"]), ry=pda(DLMM, pair, WSOL),
                        lo=route["lo"], hi=route["hi"],
                        event=pda(DLMM, b"__event_authority"))


def unsigned(keys, accounts, now, blockhash, *, action, limit=None,
             consent=False, max_fee_lamports=None):
    """Build one unsigned transaction. No RPC, signing, fee bid or fallback."""
    ceiling = REPRICE_LIMIT if action in ("reprice", "extend") else REQUEST_LIMIT
    if limit is None:
        limit = ceiling
    require(isinstance(blockhash, Hash) and blockhash != Hash.default()
            and type(limit) is int and 0 < limit <= ceiling,
            "invalid blockhash or compute limit")
    prefix = []
    if action == "request":
        ix = request_instruction(keys, accounts, now, consent=consent, max_fee_lamports=max_fee_lamports)
    elif action == "extend":
        require(consent is True and max_fee_lamports is None, "position rent consent required")
        ix = extend_instruction(keys, accounts, now)
        route = range_route(keys, accounts, now, extend=True)
        hi = route["hi"]
        require(hi in accounts, "missing next array lookup")
        if accounts[hi] is None:
            index = accounts[keys["tick"]].data[68] + 1
            data = sha256(b"global:initialize_bin_array").digest()[:8] + pack("<q", index)
            prefix.append(Instruction(DLMM, data, [
                AccountMeta(keys["pair"], False, False), AccountMeta(hi, False, True),
                AccountMeta(keys["payer"], True, True), AccountMeta(SYSTEM, False, False)]))
    else:
        require(action == "reprice" and consent is False and max_fee_lamports is None,
                "invalid live action or request options")
        ix = reprice_instruction(keys, accounts, now)
    return compile_unsigned(keys["payer"], blockhash, limit, *prefix, ix)


def verify_unsigned(wire, keys, accounts, now, blockhash, **options):
    """Revalidate the snapshot and compare every byte including the zero signature."""
    expected = unsigned(keys, accounts, now, blockhash, **options)
    require(isinstance(wire, bytes) and wire == expected, "live transaction mismatch")
    return Transaction.from_bytes(expected)

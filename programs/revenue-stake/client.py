"""Unsigned revenue-stake instructions and offline SOL reward quotes.

Amounts are raw mint units for stake/unstake and lamports for fund/claim.
No RPC, signing, or key material. Use account data from a single bank and
verify its addresses and program ownership before quoting.

    instruction(PROGRAM, owner, STAKE, 1_000_000)
    instruction(PROGRAM, payer, FUND, 1_000_000_000)
    instruction(PROGRAM, owner, CLAIM)
"""
from struct import Struct, pack
from typing import NamedTuple

from solders.instruction import AccountMeta, Instruction
from solders.pubkey import Pubkey
from solders.system_program import ID as SYSTEM
from solders.token import ID as TOKEN
from solders.token.associated import get_associated_token_address

PROGRAM = Pubkey.from_string("124S3Ya1vhymNkh7xbqxcp8cFrxC9PzpNppx9usdDLT7")
MINT = Pubkey.from_string("5tConchMtiR35zP76Vbz1uv8xoG5APhwchX36Cj8base")
ATA = Pubkey.from_string("ATokenGPvbdGVxr1b2hvZbsiqW5xWH25efTNsLJA8knL")
POOL = Pubkey.find_program_address([b"pool"], PROGRAM)[0]
INIT, STAKE, UNSTAKE, CLAIM, FUND = range(5)
DAY = 86_400
_POOL = Struct("<8sQQ16sQQQQQQ")
_STAKE = Struct("<8sQ16sQQ")


class Addresses(NamedTuple):
    pool: Pubkey
    stake: Pubkey
    vault: Pubkey
    owner_ata: Pubkey


def ata(owner: Pubkey) -> Pubkey:
    return get_associated_token_address(owner, MINT, TOKEN)


def addresses(program: Pubkey, owner: Pubkey) -> Addresses:
    pool = Pubkey.find_program_address([b"pool"], program)[0]
    stake = Pubkey.find_program_address([b"stake", bytes(owner)], program)[0]
    return Addresses(pool, stake, ata(pool), ata(owner))


def instruction(program: Pubkey, owner: Pubkey, action: int, amount: int | None = None,
                *, destination: Pubkey | None = None) -> Instruction:
    """Owner signs each action. For INIT and FUND pass the payer as owner.

    STAKE takes tokens from the owner's ATA. UNSTAKE defaults to the same
    account or accepts a reBase token account owned by the signer with
    no delegate or separate close authority.
    CLAIM needs no token accounts and creates no accounts.
    """
    if type(action) is not int or action not in range(5):
        raise ValueError("unknown action")
    if action != UNSTAKE and destination is not None:
        raise ValueError("only unstake accepts a destination")
    data = bytes([action])
    if action in (STAKE, UNSTAKE, FUND):
        if type(amount) is not int or not 0 < amount < 1 << 64:
            raise ValueError("expected a positive u64 amount")
        data += pack("<Q", amount)
    elif amount is not None:
        raise ValueError("unexpected amount")

    a = addresses(program, owner)
    writable = [owner, a.pool]
    readonly = []
    if action == INIT:
        writable.append(a.vault)
        readonly = [MINT, TOKEN, SYSTEM, ATA]
    elif action == FUND:
        readonly = [SYSTEM]
    elif action == CLAIM:
        writable.append(a.stake)
    else:
        writable.extend([a.stake, a.vault, a.owner_ata if destination is None else destination])
        readonly = [MINT, TOKEN]
        if action == STAKE:
            readonly.append(SYSTEM)
    if len(set(writable + readonly)) != len(writable) + len(readonly):
        raise ValueError("duplicate instruction accounts")
    metas = [AccountMeta(k, i == 0, True) for i, k in enumerate(writable)]
    metas.extend(AccountMeta(k, False, False) for k in readonly)
    return Instruction(program, data, metas)


class Pool(NamedTuple):
    total: int
    accounted: int
    index: int
    lifetime: int
    last: int
    window: int
    elapsed: int
    queued: int
    paid: int

    def unreleased(self, seconds: int = 0) -> int:
        """Remaining lamports after additional active seconds."""
        end = self.elapsed + seconds
        first = self.window * min(DAY, end) // DAY
        second = self.queued * min(DAY, max(0, end - DAY)) // DAY
        return self.window + self.queued - first - second


class Stake(NamedTuple):
    units: int
    checkpoint: int
    pending: int
    fraction: int


def decode_pool(data: bytes) -> Pool:
    if len(data) != _POOL.size or data[:8] != b"RBSTAKE1":
        raise ValueError("unknown pool layout")
    _, total, accounted, index, *rest = _POOL.unpack(data)
    p = Pool(total, accounted, int.from_bytes(index, "little"), *rest)
    if (p.elapsed >= DAY or (not p.window and (p.elapsed or p.queued))
            or p.window + p.queued > p.lifetime
            or p.lifetime - p.paid != p.accounted or p.unreleased() > p.accounted
            or p.index > (p.lifetime - p.unreleased()) << 64):
        raise ValueError("inconsistent pool accounting")
    return p


def decode_stake(data: bytes) -> Stake:
    if len(data) != _STAKE.size or data[:8] != b"RBSTPOS1":
        raise ValueError("unknown stake layout")
    _, units, checkpoint, pending, fraction = _STAKE.unpack(data)
    return Stake(units, int.from_bytes(checkpoint, "little"), pending, fraction)


def claimable(pool: bytes, stake: bytes, now: int) -> int:
    """Whole lamports payable at the supplied Unix second, including after exit."""
    p, s = decode_pool(pool), decode_stake(stake)
    if type(now) is not int:
        raise ValueError("expected integer Unix seconds")
    if s.units > p.total or s.checkpoint > p.index:
        raise ValueError("inconsistent position")
    index = p.index
    remaining = reserve = p.unreleased()
    if p.total:
        remaining = p.unreleased(max(0, now - p.last))
        # One Q64 division for all lamports released by this checkpoint.
        index += ((reserve - remaining) << 64) // p.total
    credit = s.units * (index - s.checkpoint) + s.fraction
    due = s.pending + (credit >> 64)
    if due > p.accounted - remaining:
        raise ValueError("position exceeds released SOL")
    return due

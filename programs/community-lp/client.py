"""Unsigned instructions only. Amounts in raw units. No RPC, keys or sending."""
from struct import pack
from solders.pubkey import Pubkey
from solders.instruction import AccountMeta, Instruction

CP = Pubkey.from_string("cpamdpZCGKUy5JxQXB4dcpGPiikHawvSWAd6mEn1sGG")
CFG = Pubkey.from_string("HQ6vW45Kug23h2A4LkyUqB4UFfGx4LqY1uZLLfQemEjU")
X = Pubkey.from_string("5tConchMtiR35zP76Vbz1uv8xoG5APhwchX36Cj8base")
Y = Pubkey.from_string("So11111111111111111111111111111111111111112")
POOL = Pubkey.from_string("3Pu6Nb3ZxKgngsVP5kuTbpjy48WuBQAKwBgdMVdAG6uG")
TOKEN = Pubkey.from_string("TokenkegQfeZyiNwAJbNbGKPFXCWuBvf9Ss623VQ5DA")
T22 = Pubkey.from_string("TokenzQdBNbLqP5VEhdkAS6EPFLC1PHnBqCXEpPxuEb")
ATA = Pubkey.from_string("ATokenGPvbdGVxr1b2hvZbsiqW5xWH25efTNsLJA8knL")
INIT, ADD, REMOVE, CLAIM, CLOSE = range(5)


def pda(program, *seeds):
    return Pubkey.find_program_address([bytes(s) for s in seeds], program)[0]


def ata(owner, mint):
    return pda(ATA, owner, TOKEN, mint)


def ensure_atas(payer, owner):
    """Optional idempotent prep. The caller pays rent only for missing accounts."""
    for mint in (X, Y):
        yield Instruction(ATA, b"\x01", [
            AccountMeta(payer, True, True),
            AccountMeta(ata(owner, mint), False, True),
            AccountMeta(owner, False, False),
            AccountMeta(mint, False, False),
            AccountMeta(Pubkey.default(), False, False),
            AccountMeta(TOKEN, False, False),
        ])


def addresses(program, owner):
    mint = pda(program, b"receipt", owner)
    return [
        owner, pda(program, b"venue"), pda(program, b"member", owner),
        mint, pda(CP, b"position_nft_account", mint), pda(CP, b"position", mint),
        POOL, pda(CP, b"token_vault", X, POOL), pda(CP, b"token_vault", Y, POOL),
        ata(owner, X), ata(owner, Y), X, Y, pda(CP, b"pool_authority"),
        pda(CP, b"__event_authority"), CP, TOKEN, T22, Pubkey.default(), CFG,
    ]


def instruction(program: Pubkey, owner: Pubkey, action: int, *, liquidity=0,
                x=0, y=0, deadline=0, sqrt_price=0) -> Instruction:
    """INIT/ADD use maximum inputs, REMOVE uses minimum outputs. Clock is Unix seconds."""
    if action not in range(5):
        raise ValueError("unknown action")
    data = bytes([action])
    if action in (INIT, ADD, REMOVE):
        if liquidity <= 0 or deadline <= 0 or not (x or y):
            raise ValueError("supply positive liquidity, limits and deadline")
        data += liquidity.to_bytes(16, "little") + pack("<QQQ", x, y, deadline)
        if action == INIT:
            if not 4295048016 < sqrt_price < 79226673521066979257578248091:
                raise ValueError("starting price outside full range")
            data += sqrt_price.to_bytes(16, "little")
    elif any((liquidity, x, y, deadline, sqrt_price)):
        raise ValueError("unexpected parameters")
    if sqrt_price and action != INIT:
        raise ValueError("only initialization sets price")
    write = {2, 5}
    if action != CLAIM:
        write.add(6)
    if action != CLOSE:
        write.update((7, 8, 9, 10))
    if action in (INIT, ADD, CLOSE):
        write.update((0, 3, 4))
    if action == INIT:
        write.add(1)
    metas = [AccountMeta(k, i == 0 and action != CLAIM, i in write)
             for i, k in enumerate(addresses(program, owner))]
    return Instruction(program, data, metas)


def owner_exit(program: Pubkey, owner: Pubkey, action: int, rebase_account: Pubkey,
               wsol_account: Pubkey, **limits) -> Instruction:
    """Owner-signed recovery. The program checks both token accounts belong to owner."""
    if action not in (REMOVE, CLAIM) or rebase_account == wsol_account:
        raise ValueError("expected a withdrawal or claim and separate token accounts")
    ix = instruction(program, owner, action, **limits)
    metas = ix.accounts
    metas[0] = AccountMeta(owner, True, metas[0].is_writable)
    metas[9] = AccountMeta(rebase_account, False, True)
    metas[10] = AccountMeta(wsol_account, False, True)
    return Instruction(program, ix.data, metas)


def claimable(pool: bytes, position: bytes, member: bytes, now: int) -> tuple[int, int]:
    """Use one getMultipleAccounts bank. Return accrued lamports and seconds until eligible."""
    if (len(pool), len(position), len(member)) != (1112, 408, 16):
        raise ValueError("unknown account layout")
    if member[:8] != b"RBLMEMB1" or position[8:40] != bytes(POOL):
        raise ValueError("wrong membership or pool")
    last = int.from_bytes(member[8:], "little")
    if not 0 < last <= now:
        raise ValueError("invalid claim clock")
    growth = int.from_bytes(pool[520:552], "little")
    paid = int.from_bytes(position[104:136], "little")
    old = int.from_bytes(position[144:152], "little")
    liquidity = int.from_bytes(position[152:168], "little")
    delta = (growth - paid) % (1 << 256)
    owed = min((1 << 64) - 1, old + ((liquidity * delta) >> 128))
    return owed, max(0, last + 300 - now)

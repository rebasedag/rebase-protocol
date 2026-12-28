"""Run with python -B tests/vm.py [path/to/revenue_stake.so]. Offline only."""
from collections import Counter
from hashlib import sha256
from pathlib import Path
from random import Random
from struct import pack, unpack_from
import sys

from solders.account import Account
from solders.instruction import AccountMeta, Instruction
from solders.keypair import Keypair
from solders.litesvm import LiteSVM
from solders.pubkey import Pubkey
from solders.rent import Rent
from solders.system_program import transfer, TransferParams
from solders.transaction import Transaction
from solders.transaction_metadata import FailedTransactionMetadata

from ledger import DAY, Q, Ledger

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent))
from client import (PROGRAM, POOL, MINT, TOKEN, SYSTEM, ATA, INIT, STAKE, UNSTAKE,
                    CLAIM, FUND, addresses, ata, instruction, claimable, decode_pool, decode_stake)

if not __debug__:
    raise SystemExit("Run with assertions enabled")

START = 1_798_445_500
SOL = 1_000_000_000
SUPPLY = 10_000_000_000
VAULT = ata(POOL)
MAX = (1 << 64) - 1
ARGS = "InvalidInstructionData"
BAD = "InvalidAccountData"
SEEDS = "InvalidSeeds"
counts, compute, sizes = Counter(), Counter(), Counter()


def ix(owner, action, amount=None, **kwargs):
    return instruction(PROGRAM, owner, action, amount, **kwargs)


def replace(original, index, key=None, signer=None, writable=None):
    metas = original.accounts
    old = metas[index]
    metas[index] = AccountMeta(key if key is not None else old.pubkey,
                               old.is_signer if signer is None else signer,
                               old.is_writable if writable is None else writable)
    return Instruction(PROGRAM, original.data, metas)


class Bank:
    def __init__(self, binary, rate=2575):
        self.vm = vm = LiteSVM()
        assert vm.get_sigverify()
        vm.set_rent(Rent(rate))
        vm.add_program(PROGRAM, binary)
        self.rent = vm.minimum_balance_for_rent_exemption
        self.balance = vm.get_balance
        self.ledger = Ledger()
        self.gifts = self.token_gifts = 0
        self.clock(0)
        # All signers exist only in memory in this VM. A separate fee payer
        # makes every owner debit, rent charge and SOL payout exact.
        self.sponsor = Keypair()
        self.signers = {w.pubkey(): w for w in (Keypair(), Keypair(), Keypair())}
        self.alice, self.bob, self.donor = self.signers
        for key in [self.sponsor.pubkey(), *self.signers]:
            vm.set_account(key, Account(20 * SOL, b"", SYSTEM))
        mint = bytes(36) + pack("<QBB", len(self.signers) * SUPPLY, 6, 1) + bytes(36)
        vm.set_account(MINT, Account(self.rent(82), mint, TOKEN))
        for key in self.signers:
            self.token_account(ata(key), key, SUPPLY)

    def clock(self, offset):
        clock = self.vm.get_clock()
        clock.unix_timestamp = START + offset
        self.vm.set_clock(clock)
        self.now = clock.unix_timestamp

    def token_account(self, key, owner, amount):
        data = bytearray(165)
        data[:72] = bytes(MINT) + bytes(owner) + pack("<Q", amount)
        data[108] = 1
        self.vm.set_account(key, Account(self.rent(165), bytes(data), TOKEN))

    def data(self, key):
        return self.vm.get_account(key).data

    def tokens(self, key):
        return unpack_from("<Q", self.data(key), 64)[0]

    def quote(self, owner):
        stake = addresses(PROGRAM, owner).stake
        return claimable(self.data(POOL), self.data(stake), self.now)

    def send(self, *instructions, error=None):
        vm = self.vm
        vm.expire_blockhash()  # a repeated claim must reach the handler
        payer = self.sponsor.pubkey()
        metas = [m for i in instructions for m in i.accounts]
        signers = [self.sponsor, *(self.signers[k] for k in {m.pubkey for m in metas if m.is_signer})]
        tx = Transaction.new_signed_with_payer(instructions, payer, signers, vm.latest_blockhash())
        size = len(bytes(tx))
        assert size <= 1232
        before = {m.pubkey: vm.get_account(m.pubkey) for m in metas} if error else {}
        native = self.balance(payer)
        result = vm.send_transaction(tx)
        failed = isinstance(result, FailedTransactionMetadata)
        meta = result.meta() if failed else result
        if failed:
            detail = f"{result.err()}\n" + "\n".join(meta.logs())
            assert error and error in str(result.err()), detail
            assert any(line.startswith(f"Program {PROGRAM} failed:") for line in meta.logs()), detail
            assert all(vm.get_account(k) == old for k, old in before.items()), detail
            counts["rejected"] += 1
        else:
            assert not error, f"unexpected success, expected {error}: {instructions}"
            counts["accepted"] += 1
            if instructions[0].program_id == PROGRAM:
                tag = instructions[0].data[0]
                cu = meta.compute_units_consumed()
                assert 0 < cu < 200_000
                compute[tag] = max(compute[tag], cu)
                sizes[tag] = max(sizes[tag], size)
        assert self.balance(payer) == native - meta.fee()
        return meta

    def reconcile(self):
        model = self.ledger
        pool = decode_pool(self.data(POOL))
        assert pool == model.pool_fields(), (pool, model.pool_fields())
        assert self.vm.get_account(POOL).owner == PROGRAM
        assert self.balance(POOL) == self.rent(88) + model.funded - model.paid + self.gifts
        assert self.vm.get_account(VAULT).owner == TOKEN
        assert self.data(VAULT)[:64] == bytes(MINT) + bytes(POOL)
        assert self.tokens(VAULT) == model.total + self.token_gifts
        for key, units in model.units.items():
            stake = addresses(PROGRAM, key).stake
            assert self.vm.get_account(stake).owner == PROGRAM
            position = decode_stake(self.data(stake))
            assert position.units == units and position.checkpoint <= pool.index
            unsettled = units * (pool.index - position.checkpoint)
            assert position.pending * Q + position.fraction + unsettled == model.credit[key]
            assert self.quote(key) == model.credit[key] // Q

    def ok(self, key, action, amount=None, **kwargs):
        call = ix(key, action, amount, **kwargs)
        a = addresses(PROGRAM, key)
        ledger = self.ledger
        native = self.balance(key)
        payout = 0
        ledger.advance(max(0, self.now))
        if action == INIT:
            pool_balance = self.balance(POOL) or 0
            self.gifts = max(0, pool_balance - self.rent(88))
            native -= max(0, self.rent(88) - pool_balance)
            native -= max(0, self.rent(165) - (self.balance(VAULT) or 0))
            if self.vm.get_account(VAULT) and self.data(VAULT):
                self.token_gifts = self.tokens(VAULT)
        elif action == FUND:
            ledger.fund(amount)
            native -= amount
        elif action in (STAKE, UNSTAKE):
            delta = amount if action == STAKE else -amount
            wallet = call.accounts[4].pubkey
            old = self.tokens(wallet)
            if key not in ledger.units:
                native -= max(0, self.rent(48) - (self.balance(a.stake) or 0))
            ledger.units[key] += delta
        else:
            payout = ledger.claim(key)
            assert payout > 0 and self.quote(key) == payout
            native += payout
            stake_rent = self.balance(a.stake)
        meta = self.send(call)
        assert self.balance(key) == native, (action, self.balance(key), native)
        if action in (STAKE, UNSTAKE):
            assert self.tokens(wallet) == old - delta
        if action == CLAIM:
            assert self.balance(a.stake) == stake_rent and not any(meta.inner_instructions())
        if action in (STAKE, UNSTAKE, CLAIM):
            assert decode_stake(self.data(a.stake)).checkpoint == ledger.index
        self.reconcile()
        return payout

    def donate(self, lamports, tokens):
        self.send(transfer(TransferParams(from_pubkey=self.donor, to_pubkey=POOL,
                                          lamports=lamports)))
        self.gifts += lamports
        self.reconcile()
        self.send(Instruction(TOKEN, pack("<BQ", 3, tokens), [
            AccountMeta(ata(self.donor), False, True), AccountMeta(VAULT, False, True),
            AccountMeta(self.donor, True, False)]))
        self.token_gifts += tokens
        self.reconcile()


def one_day(binary):
    b = Bank(binary)
    a, other, d = b.signers
    b.ok(d, INIT)
    b.ok(a, STAKE, 1_000_000)
    b.ok(d, FUND, SOL)
    assert b.quote(a) == 0
    b.send(ix(a, CLAIM), error="Custom(2)")
    b.clock(DAY - 1)
    # The index floor and then the owner floor can leave one lamport.
    assert b.quote(a) == SOL * (DAY - 1) // DAY - 1
    b.clock(DAY)
    assert b.quote(a) == SOL
    claim = ix(a, CLAIM)
    b.send(replace(claim, 0, other), error=SEEDS)
    b.send(replace(claim, 0, signer=False), error="MissingRequiredSignature")
    b.send(claim, claim, error="Custom(2)")  # rollback the first payout too
    assert b.ok(a, CLAIM) == SOL
    b.send(claim, error="Custom(2)")
    assert b.balance(POOL) == b.rent(88)
    b.ok(a, UNSTAKE, 1_000_000)
    assert b.tokens(ata(a)) == SUPPLY


def two_owners(binary):
    b = Bank(binary)
    a, c, d = b.signers
    b.ok(d, INIT)
    b.ok(d, FUND, 1)
    b.clock(DAY)
    b.ok(c, FUND, 1000 * DAY - 1)  # idle time and initial dust cannot defer this grant
    b.donate(7_777_777, 53)
    b.ok(a, STAKE, 4)
    assert b.quote(a) == 0
    b.clock(DAY + DAY // 4)
    b.ok(c, STAKE, 12)
    assert b.quote(a) == 21_600_000 and b.quote(c) == 0
    b.clock(DAY + DAY // 2)
    b.ok(a, STAKE, 4)
    b.clock(DAY + 3 * DAY // 4)
    b.ok(c, UNSTAKE, 4)
    b.clock(2 * DAY)
    for key in (a, c):
        b.ok(key, UNSTAKE, 8)
        assert b.tokens(ata(key)) == SUPPLY
    # Alice's shares in the four quarters were 1, 1/4, 2/5 and 1/2.
    b.clock(10 * DAY)
    assert b.ok(a, CLAIM) == 46_440_000
    assert b.ok(c, CLAIM) == 39_960_000
    assert b.balance(POOL) == b.rent(88) + 7_777_777 and b.tokens(VAULT) == 53
    b.ok(a, STAKE, 1)
    b.clock(20 * DAY)
    b.send(ix(a, CLAIM), error="Custom(2)")
    b.send(ix(a, UNSTAKE, 2), error="Custom(1)")
    b.ok(a, UNSTAKE, 1)


def clock_and_queue(binary):
    b = Bank(binary)
    a, c, d = b.signers
    b.ok(d, INIT)
    b.ok(a, STAKE, 2)
    b.ok(d, FUND, 1)
    b.ok(d, FUND, DAY - 1)
    b.clock(10)
    b.ok(d, FUND, 2 * DAY - 1)
    b.clock(-START - 1)
    b.ok(c, FUND, 1)
    assert b.quote(a) == 10
    b.clock(20)
    b.ok(a, UNSTAKE, 2)
    restart = 20 + 9 * DAY
    b.clock(restart)
    assert b.ok(a, CLAIM) == 20  # both tranches paused while empty
    b.ok(c, STAKE, 1)
    assert b.quote(c) == 0
    b.clock(restart + DAY - 20 + 7)
    assert b.ok(c, CLAIM) == DAY - 20 + 14
    b.ok(d, FUND, 19)
    b.clock(36500 * DAY)
    assert b.ok(c, CLAIM) == 2 * DAY - 14 + 19
    assert b.balance(POOL) == b.rent(88)
    b.ok(d, FUND, 1)
    assert b.quote(c) == 0
    b.clock(36501 * DAY)
    assert b.ok(c, CLAIM) == 1


def fractions(binary):
    b = Bank(binary)
    a, c, d = b.signers
    b.ok(d, INIT)
    b.ok(a, STAKE, 3)
    b.ok(d, FUND, 1)
    b.clock(1)
    b.ok(d, FUND, 2)
    b.clock(2 * DAY)
    # A separate index division for each tranche would pay just two.
    assert b.ok(a, CLAIM) == 3
    b.ok(a, UNSTAKE, 2)
    b.ok(c, STAKE, 2)
    b.ok(d, FUND, DAY)
    b.clock(2 * DAY + 1)
    b.ok(a, UNSTAKE, 1)
    stake = addresses(PROGRAM, a).stake
    assert decode_stake(b.data(stake)).fraction == Q // 3
    b.ok(a, STAKE, 1)
    b.clock(2 * DAY + 3)
    assert b.ok(c, CLAIM) == 1 and b.quote(a) == 0
    b.clock(2 * DAY + 4)
    assert b.ok(a, CLAIM) == 1
    assert decode_stake(b.data(stake)).fraction == Q // 3 - 1
    assert b.ok(c, CLAIM) == 1
    b.clock(3 * DAY)
    for key in (a, c):
        b.ok(key, CLAIM)
    assert 0 < b.balance(POOL) - b.rent(88) <= 3  # only fractional and index dust


def walk(binary):
    b = Bank(binary)
    a, c, d = b.signers
    rng = Random(86400)
    b.ok(d, INIT)
    b.ok(a, STAKE, 1_201_911)
    b.ok(c, STAKE, 1_000_003)
    b.ok(d, FUND, SOL)
    for step in range(96):
        b.clock(step * 4531 + rng.randrange(-4000, 4001))
        key = rng.choice((a, c))
        units = b.ledger.units[key]
        if step % 5 == 0:
            b.ok(d, FUND, rng.randrange(1, 100_000_000))
        elif step % 5 == 1 or units == 0:
            b.ok(key, STAKE, rng.randrange(1, 10_000_000))
        elif step % 5 == 2:
            b.ok(key, UNSTAKE, units if step % 3 else rng.randint(1, units))
        elif b.quote(key):
            b.ok(key, CLAIM)
        else:
            b.send(ix(key, CLAIM), error="Custom(2)")
    b.ok(a, STAKE, 1)
    b.clock(10 * DAY)
    for key in (a, c):
        if b.ledger.units[key]:
            b.ok(key, UNSTAKE, b.ledger.units[key])
        if b.quote(key):
            b.ok(key, CLAIM)
        assert b.tokens(ata(key)) == SUPPLY
    assert b.ledger.funded == b.ledger.released and b.ledger.paid > 0
    assert b.tokens(VAULT) == b.ledger.total == 0


def reject_value(fn, *args, **kwargs):
    try:
        fn(*args, **kwargs)
    except ValueError:
        return
    raise AssertionError(f"{fn.__name__} accepted invalid input")


def invalid_inputs(binary):
    b = Bank(binary)
    a, c, d = b.signers
    for action, amount in [(INIT, 1), (CLAIM, 0), (STAKE, None), (STAKE, True),
                           (UNSTAKE, -1), (FUND, 0), (FUND, MAX + 1), (5, 1)]:
        reject_value(ix, a, action, amount)
    reject_value(ix, a, CLAIM, destination=ata(c))
    reject_value(ix, a, UNSTAKE, 1, destination=VAULT)
    assert ix(d, FUND, MAX).data == b"\x04" + bytes([255]) * 8
    for tag in range(5):
        amount = 513 if tag in (1, 2, 4) else None
        call = ix(a, tag, amount)
        expected = bytes([tag]) + (pack("<Q", 513) if amount else b"")
        assert call.data == expected
        assert len(call.accounts) == (7, 8, 7, 3, 3)[tag]
        for i, meta in enumerate(call.accounts):
            assert meta.is_signer == (i == 0)
            assert meta.is_writable == (i < (3, 5, 5, 3, 2)[tag])
        for data in (expected[:-1], expected + b"\0", bytes([tag]) + bytes(8)):
            b.send(Instruction(PROGRAM, data, call.accounts), error=ARGS)
        for metas in (call.accounts[:-1], call.accounts + [AccountMeta(c, False, False)]):
            b.send(Instruction(PROGRAM, expected, metas), error=ARGS)
        b.send(replace(call, 0, signer=False), error="MissingRequiredSignature")
        b.send(replace(call, 1, writable=False), error=BAD)
    b.send(Instruction(PROGRAM, b"\x05" + pack("<Q", 1), ix(d, FUND, 1).accounts), error=ARGS)
    b.send(replace(ix(d, INIT), 2, ata(a)), error=SEEDS)
    b.send(replace(ix(d, INIT), 6, ata(a)), error="IncorrectProgramId")
    b.ok(d, INIT)
    b.send(ix(c, INIT), error="AccountAlreadyInitialized")
    b.send(ix(a, CLAIM), error="UninitializedAccount")
    b.send(ix(a, UNSTAKE, 1), error="UninitializedAccount")
    # A CPI failure on the very first transfer must undo stake creation too.
    result = b.send(ix(a, STAKE, SUPPLY + 1), error="Custom(1)")
    assert any(line.startswith(f"Program {TOKEN} failed:") for line in result.logs())
    assert b.vm.get_account(addresses(PROGRAM, a).stake) is None
    result = b.send(ix(a, FUND, b.balance(a) + 1), error="Custom(1)")
    assert any(line.startswith(f"Program {SYSTEM} failed:") for line in result.logs())
    b.ok(a, STAKE, 1)
    b.ok(d, FUND, 1)
    pool, stake = b.data(POOL), b.data(addresses(PROGRAM, a).stake)
    for data, decoder in ((pool, decode_pool), (stake, decode_stake)):
        for malformed in (data[:-1], data + b"\0", bytes(8) + data[8:]):
            reject_value(decoder, malformed)
    reject_value(decode_pool, pool[:80] + pack("<Q", 1))  # paid / accounted mismatch
    reject_value(decode_pool, pool[:64] + pack("<Q", DAY) + pool[72:])
    reject_value(claimable, pool, stake[:16] + bytes([1]) + stake[17:], b.now)
    reject_value(claimable, pool, stake[:32] + pack("<Q", 1) + stake[40:], b.now)


def account_checks(binary):
    b = Bank(binary)
    a, c, d = b.signers
    b.ok(d, INIT)
    b.ok(a, STAKE, 8)
    b.ok(c, STAKE, 8)
    b.ok(d, FUND, SOL)
    b.clock(DAY)
    add, remove, claim = ix(a, STAKE, 1), ix(a, UNSTAKE, 1), ix(a, CLAIM)
    stake = addresses(PROGRAM, a).stake
    duplicate = Pubkey.new_unique()
    b.vm.set_account(duplicate, b.vm.get_account(POOL))
    for call in (add, remove, claim):
        b.send(replace(call, 0, c), error=SEEDS)
        b.send(replace(call, 1, duplicate), error=SEEDS)
        b.send(replace(call, 2, addresses(PROGRAM, c).stake), error=SEEDS)
        b.send(replace(call, 2, POOL), error="InvalidArgument")
        b.send(replace(call, 2, writable=False), error=BAD)
    for call in (add, remove):
        b.send(replace(call, 3, ata(c)), error=SEEDS)
        b.send(replace(call, 4, VAULT), error="InvalidArgument")
        b.send(replace(call, 5, ata(c)), error=BAD)
        b.send(replace(call, 6, ATA), error="IncorrectProgramId")
    b.send(replace(add, 4, ata(c)), error=SEEDS)
    b.send(replace(remove, 4, ata(c)), error=BAD)
    b.send(replace(ix(d, FUND, 1), 2, TOKEN), error="IncorrectProgramId")
    b.send(replace(add, 7, ATA), error="IncorrectProgramId")
    # Alter the account at the correct address, one invariant at a time.
    for key, call, offsets in [
        (POOL, claim, [0, 16, 80]), (stake, claim, [0]),
        (MINT, add, [44, 45, 46]), (VAULT, remove, [0, 32, 72, 108, 129]),
        (ata(a), remove, [0, 32, 72, 108, 109, 121, 129]),
    ]:
        old = b.vm.get_account(key)
        b.vm.set_account(key, Account(old.lamports, old.data, ATA))
        b.send(call, error=BAD)
        for offset in offsets:
            data = bytearray(old.data)
            data[offset] ^= 1
            b.vm.set_account(key, Account(old.lamports, bytes(data), old.owner))
            b.send(call, error=BAD)
        b.vm.set_account(key, old)
    # A clean non-ATA destination works for exit only.
    alt = Pubkey.new_unique()
    b.token_account(alt, a, 0)
    b.send(replace(add, 4, alt), error=SEEDS)
    b.ok(a, UNSTAKE, 8, destination=alt)
    assert b.tokens(alt) == 8 and b.ok(a, CLAIM) == SOL // 2
    assert b.ok(c, CLAIM) == SOL // 2
    b.ok(c, UNSTAKE, 8)


def backing(binary):
    for rate in (2575, 6960):
        b = Bank(binary, rate)
        a, c, d = b.signers
        # Pre-funded addresses and an existing vault must remain usable.
        for key, value in [(POOL, b.rent(88) + 7), (VAULT, b.rent(0)),
                           (addresses(PROGRAM, a).stake, b.rent(0)),
                           (addresses(PROGRAM, c).stake, b.rent(48) + 1)]:
            b.vm.set_account(key, Account(value, b"", SYSTEM))
        if rate == 6960:
            b.token_account(VAULT, POOL, 13)
        b.ok(d, INIT)
        b.ok(a, STAKE, 2)
        b.ok(c, STAKE, 2)
        b.ok(d, FUND, SOL)
        b.clock(DAY)
        old = b.vm.get_account(POOL)
        b.vm.set_account(POOL, Account(b.rent(88) + SOL - 1, old.data, PROGRAM))
        b.send(ix(a, CLAIM), error="Custom(4)")
        b.send(ix(c, FUND, 1), error="Custom(4)")
        b.vm.set_account(POOL, old)
        old = b.vm.get_account(VAULT)
        b.token_account(VAULT, POOL, 3)
        for action in (STAKE, UNSTAKE):
            b.send(ix(a, action, 1), error="Custom(4)")
        b.vm.set_account(VAULT, old)
        for key in (a, c):
            b.ok(key, UNSTAKE, 2)
            assert b.ok(key, CLAIM) == SOL // 2
        assert b.balance(POOL) == b.rent(88) + 7


def lifetime_cap(binary):
    b = Bank(binary)
    a, _, d = b.signers
    b.ok(d, INIT)
    # Seed a fully paid past grant at one unit of supply. No huge balance
    # or fake SOL transfer is needed to exercise the final index increment.
    prior = MAX - 1
    raw = bytearray(b.data(POOL))
    raw[24:48] = pack("<QQQ", 0, prior, prior)
    raw[80:88] = pack("<Q", prior)
    b.vm.set_account(POOL, Account(b.rent(88), bytes(raw), PROGRAM))
    b.ledger.grants[-DAY] = b.ledger.paid = prior
    b.ledger.index = prior * Q
    b.ok(a, STAKE, 1)
    b.ok(d, FUND, 1)
    b.send(ix(d, FUND, 1), error="Custom(3)")
    b.clock(DAY)
    assert b.ok(a, CLAIM) == 1
    assert decode_pool(b.data(POOL)).index == MAX * Q
    b.send(ix(d, FUND, 1), error="Custom(3)")
    b.ok(a, UNSTAKE, 1)


if __name__ == "__main__":
    artifact = Path(sys.argv[1]) if len(sys.argv) > 1 else HERE.parents[2] / ".local/revenue_stake.so"
    binary = artifact.read_bytes()
    assert binary[:4] == b"\x7fELF" and binary[16:20] == pack("<HH", 3, 247)
    assert binary[48:52] == pack("<I", 3), "expected sBPF v3"
    print(f"revenue_stake.so {len(binary)} bytes, SHA-256 {sha256(binary).hexdigest()}")
    assert str(POOL) == "BnbdL2LYy8gBbjidQ8V39pvQcC1SECyxt4vZ9Pfne9kg"
    assert str(VAULT) == "BEss6D2A9Bh6dUGERnDjc7uURo4VB6GdWbf8jrUkUaVx"
    for case in (one_day, two_owners, clock_and_queue, fractions, walk,
                 invalid_inputs, account_checks, backing, lifetime_cap):
        case(binary)
        print(f"  passed {case.__name__}")
    for tag, name in enumerate(("Init", "Stake", "Unstake", "Claim", "Fund")):
        print(f"  {name:8} peak {compute[tag]:6} CU, {sizes[tag]} bytes")
    print(f"LiteSVM passed {counts['accepted']} accepted and {counts['rejected']} rejected transactions")

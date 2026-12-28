"""Local-only transaction tests using production DAMM and public account fixtures."""
from base64 import b64decode, b64encode
from hashlib import sha256
import json
from pathlib import Path
from struct import pack
import sys
from random import Random
import replay
from solders.account import Account
from solders.compute_budget import set_compute_unit_limit
from solders.instruction import AccountMeta, Instruction
from solders.keypair import Keypair
from solders.litesvm import LiteSVM
from solders.pubkey import Pubkey
from solders.rent import Rent
from solders.system_program import transfer, TransferParams
from solders.transaction import Transaction
from solders.transaction_metadata import FailedTransactionMetadata

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent))
from client import (CP, X, Y, TOKEN, T22, POOL, INIT, ADD, REMOVE, CLAIM, CLOSE,
                    addresses, instruction, ata, claimable, ensure_atas, owner_exit)
from mainnet import IMAGE, PROGRAM
from preflight import DAMM_HASH
if not __debug__:
    raise SystemExit("These local verification checks require Python assertions")

DEFAULT = HERE.parents[2] / ".local"
binary = Path(sys.argv[1] if len(sys.argv) > 1 else DEFAULT / "community_lp.so").read_bytes()
digest = sha256(binary).hexdigest()
if digest != IMAGE:
    raise SystemExit(f"Wrapper SHA-256 mismatch: VM input {digest}, mainnet.IMAGE {IMAGE}")
damm = Path(sys.argv[2] if len(sys.argv) > 2 else DEFAULT / "damm-current-readonly.so").read_bytes()
if sha256(damm).hexdigest() != DAMM_HASH:
    raise SystemExit("DAMM SHA-256 mismatch")
pid = PROGRAM

start = 1798445500
unit = 5_000_000_000 << 64
root = 8 << 64
minimum = 2 << 64
low, high = 4295048016, 79226673521066979257578248091
slippage = "Custom(6002)"  # DAMM ExceededSlippage
sol = 10**9
token = 10**6
calls = 0


def new_vm(rate=2575):
    bank = LiteSVM()
    bank.set_rent(Rent(rate))
    bank.add_program(CP, damm)
    bank.add_program(pid, binary)
    bank.warp_to_slot(486915916)
    for key, item in json.loads((HERE / "public.json").read_text()).items():
        bank.set_account(Pubkey.from_string(key), Account(
            item["lamports"], b64decode(item["data"][0]), Pubkey.from_string(item["owner"])))
    return bank


def clock(offset):
    c = vm.get_clock()
    c.unix_timestamp = start + offset
    vm.set_clock(c)


def token_account(key, user, mint, amount):
    rent = vm.minimum_balance_for_rent_exemption(165)
    data = bytearray(165)
    data[:64] = bytes(mint) + bytes(user)
    data[64:72] = pack("<Q", amount)
    data[108] = 1
    if mint == Y:
        data[109:121] = pack("<IQ", 1, rent)
    vm.set_account(key, Account(rent + (amount if mint == Y else 0), bytes(data), TOKEN))


def wallet():
    signer = Keypair()
    user = signer.pubkey()
    vm.airdrop(user, 10 * sol)
    for mint, amount in [(X, 10000 * token), (Y, 500 * sol)]:
        token_account(ata(user, mint), user, mint, amount)
    return signer


def check_principal(ix, before):
    # Independent full-range amounts at the pre-trade price, in raw units.
    keys = [m.pubkey for m in ix.accounts]
    tag = ix.data[0]
    liquidity = int.from_bytes(ix.data[1:17], "little")
    price = int.from_bytes(ix.data[41:57] if tag == INIT else before[POOL].data[456:472], "little")
    ratios = ((high - price, high * price), (price - low, 1 << 128))
    for i, (num, den) in enumerate(ratios):
        whole, rem = divmod(liquidity * num, den)
        debit = -whole if tag == REMOVE else whole + bool(rem)
        vault, wallet_key = keys[7+i], keys[9+i]
        if tag == INIT:
            funding = before[vault].lamports if before[vault] else 0
            opening = max(0, funding - vm.minimum_balance_for_rent_exemption(165)) if i else 0
        else:
            opening = int.from_bytes(before[vault].data[64:72], "little")
        prior = int.from_bytes(before[wallet_key].data[64:72], "little")
        assert prior - balance(wallet_key) == balance(vault) - opening == debit, (tag, i, debit)


def check_receipt(keys):
    mint, holding = (vm.get_account(k) for k in keys[3:5])
    assert mint.owner == holding.owner == T22 and len(mint.data) == 465
    assert mint.data[:36] == pack("<I", 1) + bytes(keys[13])
    assert mint.data[36:46] == pack("<QBB", 1, 0, 1)
    assert mint.data[46:82] == pack("<I", 1) + bytes(POOL)
    assert holding.data[72:76] == holding.data[129:133] == bytes(4)
    assert holding.data[108] == 1 and holding.data[121:129] == bytes(8)


def submit(signer, instructions):
    global calls
    vm.expire_blockhash()
    tx = Transaction.new_signed_with_payer([set_compute_unit_limit(300_000), *instructions],
                                            signer.pubkey(), [signer], vm.latest_blockhash())
    assert len(bytes(tx)) <= 1232
    result = vm.send_transaction(tx)
    calls += 1
    if not isinstance(result, FailedTransactionMetadata):
        assert result.compute_units_consumed() < 300_000
    return result


def transact(signer, ix, reject=False, prepare=()):
    payer = signer.pubkey()
    tracked = {m.pubkey for m in ix.accounts if m.pubkey != payer}
    before = {k: vm.get_account(k) for k in tracked}
    native_before = vm.get_balance(payer)
    result = submit(signer, [*prepare, ix])
    if isinstance(result, FailedTransactionMetadata):
        if not reject:
            print("\n".join(result.meta().logs()[-20:]))
            raise RuntimeError(str(result.err()))
        assert all(vm.get_account(k) == v for k, v in before.items())
        assert vm.get_balance(payer) == native_before - 5000
        if isinstance(reject, str):
            assert reject in str(result.err()), result.err()
        return
    assert not reject, f"unexpected success {ix.data.hex()}"
    if ix.program_id == pid:
        replay.check_case(vm, ix, before)
        keys = [m.pubkey for m in ix.accounts]
        if ix.data[0] == CLOSE:
            refund = sum(before[k].lamports for k in keys[2:6])
            assert vm.get_balance(payer) == native_before + refund - 5000
        else:
            check_receipt(keys)
        if ix.data[0] in (INIT, ADD, REMOVE):
            check_principal(ix, before)


def ix(w, action, liquidity=0, x=None, y=None, deadline=None):
    if action in (CLAIM, CLOSE):
        return instruction(pid, w.pubkey(), action)
    default = (1, 1) if action == REMOVE else (6000 * token, 450 * sol)
    return instruction(pid, w.pubkey(), action, liquidity=liquidity,
                       x=default[0] if x is None else x, y=default[1] if y is None else y,
                       deadline=deadline or start+100000, sqrt_price=root if action == INIT else 0)


def swap(w, amount, buy=True):
    a = addresses(pid, w.pubkey())
    order = [13, 6, 10 if buy else 9, 9 if buy else 10, 7, 8, 11, 12, 0, 16, 16, 15, 14, 15]
    metas = [AccountMeta(a[i], i == 0, i in range(6, 11)) for i in order]
    data = sha256(b"global:swap2").digest()[:8] + pack("<QQB", amount, 1, 0)
    transact(w, Instruction(CP, data, metas))


def data(k):
    return vm.get_account(k).data


def balance(k):
    return int.from_bytes(data(k)[64:72], "little")


def pending(w):
    a = addresses(pid, w.pubkey())
    return claimable(data(POOL), data(a[5]), data(a[2]), vm.get_clock().unix_timestamp)


vm = new_vm()
clock(0)
alice, bob, caller = wallet(), wallet(), wallet()
a, b = [addresses(pid, w.pubkey()) for w in (alice, bob)]
def replace_account(original, i, replacement):
    metas = original.accounts
    metas[i] = AccountMeta(replacement, metas[i].is_signer, metas[i].is_writable)
    return Instruction(pid, original.data, metas)


def pay(w, payer):
    keys = addresses(pid, w.pubkey())
    amount, wait = pending(w)
    assert amount and not wait
    before = [balance(k) for k in keys[7:11]]
    transact(payer, ix(w, CLAIM))
    assert [balance(k) for k in keys[7:11]] == [
        before[0], before[1]-amount, before[2], before[3]+amount]
    assert pending(w) == (0, 300)
    return amount


# A failed cap check after pool creation must also unwind every account/rent debit.
native = vm.get_balance(a[0])
transact(alice, ix(alice, INIT, unit, y=1), "Custom(3)")
assert vm.get_balance(a[0]) == native - 5000
assert vm.get_account(POOL) is None and vm.get_account(a[1]) is None
rent = vm.minimum_balance_for_rent_exemption
position_rent = sum(map(rent, (465, 165, 408, 16)))
venue_rent = sum(map(rent, (1112, 40, 165, 165)))
transact(alice, ix(alice, INIT, unit))
assert vm.get_balance(a[0]) == native - 2*5000 - position_rent - venue_rent
assert data(POOL)[648:680] == bytes(a[2])
assert data(a[4])[32:64] == bytes(a[2])
assert int.from_bytes(data(POOL)[8:16], "little") == 20_000_000
assert data(POOL)[16:40] == bytes(24) and data(POOL)[56] == 0
assert data(POOL)[484] == 1
assert pending(alice) == (0, 300)
transact(bob, ix(bob, INIT, unit), True)
transact(bob, ix(bob, ADD, unit, deadline=start-1), "Custom(5)")
transact(bob, ix(bob, ADD, unit, x=1), True)
transact(bob, ix(bob, ADD, 1), "Custom(6)")
assert vm.get_account(b[2]) is None
native = vm.get_balance(b[0])
transact(bob, ix(bob, ADD, 3 * unit))
assert vm.get_balance(b[0]) == native - 5000 - position_rent
for dust in (1, (2 << 64) - 1):
    transact(bob, ix(bob, ADD, dust), "Custom(6)")
assert data(b[4])[32:64] == bytes(b[2])
for k in (b[9], b[10]):
    assert data(k)[72:76] == bytes(4)
swap(caller, sol)
assert pending(alice) == (3_999_999, 300) and pending(bob) == (11_999_999, 300)
clock(299)
transact(caller, ix(alice, CLAIM), "Custom(1)")
transact(alice, ix(alice, REMOVE, unit-1), "Custom(6)")
transact(bob, ix(bob, REMOVE, unit, y=200 * sol), True)
transact(alice, ix(alice, REMOVE, 2 * unit), "Custom(3)")
transact(bob, ix(bob, CLOSE), "Custom(3)")
clock(300)
if len(sys.argv) > 4:
    # Export only public test state, never keypairs. The web reader consumes real
    # DAMM account layouts at the first eligible claim for both liquidity shares.
    from solders.sysvar import CLOCK
    state = {}
    for k in set(a[:13] + b[:13] + [a[19], CLOCK]):
        account = vm.get_account(k)
        state[str(k)] = dict(owner=str(account.owner), executable=account.executable,
                             lamports=str(account.lamports), data=b64encode(account.data).decode())
    Path(sys.argv[4]).write_text(json.dumps(dict(program=str(pid), owners=[str(a[0]),str(b[0])],
        now=start+300, slot=vm.get_clock().slot, accounts=state)), encoding="utf-8")
# Substituting any of the twenty accounts must never redirect a payment.
for i in range(20):
    target = b[i] if b[i] != a[i] else Pubkey.new_unique()
    transact(caller, replace_account(ix(alice, CLAIM), i, target), True)
transact(caller, replace_account(ix(alice, CLAIM), 10, a[9]), True)
for action in (REMOVE, CLOSE, ADD):
    unauthorized = ix(alice, action, 0 if action == CLOSE else unit)
    metas = unauthorized.accounts
    metas[0] = AccountMeta(a[0], False, metas[0].is_writable)
    transact(caller, Instruction(pid, unauthorized.data, metas), "MissingRequiredSignature")
transact(caller, Instruction(pid, bytes([3, 0]), ix(alice, CLAIM).accounts), True)
transact(caller, Instruction(pid, bytes([5]), ix(alice, CLAIM).accounts), True)
assert pay(alice, caller) == 3_999_999 and pay(bob, bob) == 11_999_999
print("1 SOL buy: two LP payouts 0.003999999 / 0.011999999 wSOL")
transact(caller, ix(alice, CLAIM), "Custom(1)")
clock(600)
transact(caller, ix(alice, CLAIM), "Custom(2)")
assert pending(alice) == (0, 0)
swap(caller, token, False)
old_a, old_b = pending(alice), pending(bob)
assert old_a[0] > 0 and 0 <= old_b[0]-3*old_a[0] < 3
transact(alice, ix(alice, ADD, unit))
transact(bob, ix(bob, REMOVE, unit))
assert pending(alice) == old_a and pending(bob) == old_b
swap(caller, sol)
assert pending(alice)[0] - old_a[0] == pending(bob)[0] - old_b[0] == 7_999_999
pay(alice, caller)
clock(618)
swap(caller, 2 * sol)
owed_a = pending(alice)
transact(alice, ix(alice, REMOVE, 2*unit))
assert pending(alice) == owed_a
transact(alice, ix(alice, CLOSE), "Custom(3)")
swap(caller, sol)
assert pending(alice) == owed_a
clock(899)
transact(caller, ix(alice, CLAIM), "Custom(1)")
clock(900)
assert pay(alice, caller) == owed_a[0]
rents = sum(vm.get_balance(k) for k in a[2:6])
native = vm.get_balance(a[0])
transact(alice, ix(alice, CLOSE))
assert vm.get_balance(a[0]) == native + rents - 5000
assert all(vm.get_account(k) is None for k in a[2:6])
# Receipt recreation, late join and empty-claim griefing.
clock(1000)
transact(alice, ix(alice, ADD, unit))
assert pending(alice) == (0, 300)
clock(1300)
transact(caller, ix(alice, CLAIM), "Custom(2)")
swap(caller, sol)
assert pay(alice, caller) == 5_333_333
pay(bob, caller)
transact(alice, ix(alice, REMOVE, unit))
transact(alice, ix(alice, CLOSE))
transact(bob, ix(bob, REMOVE, 2*unit))
transact(bob, ix(bob, CLOSE))
assert int.from_bytes(data(POOL)[360:376], "little") == 0
transact(bob, ix(bob, ADD, unit))
assert pending(bob) == (0, 300)
# Deterministic sequence with interleaved buys, sells, resizing, claims
# and full exits. The expected fees use independent Python integers.
rng = Random(260128)
participants = [bob, alice, wallet(), wallet()]
sizes = [unit, 2 * unit, 3 * unit, 4 * unit]
for who, l in zip(participants[1:], sizes[1:]):
    transact(who, ix(who, ADD, l))
for step in range(48):
    clock(1600 + 101*step)
    before = [pending(w)[0] for w in participants]
    buy = step % 3 != 0
    size = rng.randint(10_000_000, 900_000_000) if buy else rng.randint(100_000, 5*token)
    swap(caller, size, buy)
    earned = [pending(w)[0] - due for w, due in zip(participants, before)]
    if buy:
        # Use the known 2% with 20% protocol allocation. CP rounds the
        # input fee upward and protocol cut downward. A floored checkpoint
        # changes each position's incremental payout by at most one unit.
        gross = (size + 49)//50
        available = gross - gross//5
        for l, gain in zip(sizes, earned):
            assert abs(gain - l*available//sum(sizes)) <= 1
    assert min(earned) > 0
    i = rng.randrange(len(participants))
    w = participants[i]
    accrued, wait = pending(w)
    if step % 2:
        delta = unit//5
        top_up = sizes[i] <= unit or rng.randrange(2)
        transact(w, ix(w, ADD if top_up else REMOVE, delta))
        sizes[i] += delta if top_up else -delta
        assert pending(w) == (accrued, wait)
    elif wait:
        transact(caller, ix(w, CLAIM), "Custom(1)")
    else:
        assert pay(w, caller) == accrued
clock(8000)
for w, l in zip(participants, sizes):
    owed_before = pending(w)[0]
    transact(w, ix(w, REMOVE, l))
    if owed_before:
        assert pay(w, caller) == owed_before
    transact(w, ix(w, CLOSE))
assert int.from_bytes(data(POOL)[360:376], "little") == 0
transact(alice, ix(alice, ADD, unit))
clock(8300)
swap(caller, sol)
fee = pending(alice)[0]
transact(alice, Instruction(TOKEN, bytes([9]), [
    AccountMeta(a[10], False, True), AccountMeta(a[0], False, True),
    AccountMeta(a[0], True, False)]))
assert vm.get_account(a[10]) is None
transact(caller, ix(alice, CLAIM), True)
transact(caller, ix(alice, CLAIM), prepare=ensure_atas(caller.pubkey(), a[0]))
assert balance(a[10]) == fee and pending(alice) == (0, 300)
transact(alice, ix(alice, REMOVE, unit))
transact(alice, ix(alice, CLOSE))

# A funded native vault opens with the excess above its SPL rent reserve.
# Only the provider's transfer counts toward the deposit and its limit.
for rate, surplus in [(2575, -1), (2575, 0), (2575, 1), (6960, 777_777)]:
    vm = new_vm(rate)
    clock(0)
    alice = wallet()
    a = addresses(pid, alice.pubkey())
    rent = vm.minimum_balance_for_rent_exemption
    for i in range(1, 9):
        funding = rent(165) + surplus if i == 8 else rent(0)
        vm.set_account(a[i], Account(funding, b"", Pubkey.default()))
    budget = sum(max(0, rent(size) - (vm.get_balance(a[i]) or 0))
                 for i, size in enumerate((40, 16, 465, 165, 408, 1112, 165, 165), 1))
    deposit = (unit * (root - low) + (1 << 128) - 1) >> 128
    native, wsol = vm.get_balance(a[0]), balance(a[10])
    transact(alice, ix(alice, INIT, unit, y=deposit-1), "Custom(3)")
    transact(alice, ix(alice, INIT, unit, y=deposit))
    assert vm.get_balance(a[0]) == native - budget - 2*5000
    assert wsol - balance(a[10]) == deposit
    assert balance(a[8]) == deposit + max(0, surplus)

    # Fresh ADD tops up only missing rent. Include exact and excess funding
    # on the receipt accounts, then recover the entire balance on close.
    bob = wallet()
    b = addresses(pid, bob.pubkey())
    costs = list(map(rent, (16, 465, 165, 408)))
    funded = [rent(0), rent(465) + surplus, rent(165), rent(408) - 1]
    for key, amount in zip(b[2:6], funded, strict=True):
        vm.set_account(key, Account(amount, b"", Pubkey.default()))
    topup = sum(max(0, cost - paid) for cost, paid in zip(costs, funded, strict=True))
    transact(bob, ix(bob, ADD, minimum, x=1, y=15), slippage)
    native = vm.get_balance(b[0])
    transact(bob, ix(bob, ADD, minimum, x=1, y=16))
    assert vm.get_balance(b[0]) == native - topup - 5000
    assert [vm.get_balance(k) for k in b[2:6]] == [
        max(cost, paid) for cost, paid in zip(costs, funded, strict=True)]
    transact(bob, ix(bob, REMOVE, minimum, x=0, y=15))
    transact(bob, ix(bob, CLOSE))
    assert vm.get_balance(b[0]) == native + sum(funded) - 3*5000


# At the exact minimum, each leg can independently round down to zero.
# At price 1 both legs round from just under two raw units to one.
for price, inputs, outputs in [
    (1 << 61, (16, 1), (15, 0)),
    (1 << 64, (2, 2), (1, 1)),
    (8 << 64, (1, 16), (0, 15)),
]:
    vm = new_vm()
    clock(0)
    alice = wallet()
    a = addresses(pid, alice.pubkey())
    for size in (minimum - 1, minimum):
        opening = instruction(pid, a[0], INIT, liquidity=size, x=inputs[0], y=inputs[1],
                              deadline=start, sqrt_price=price)
        transact(alice, opening, "Custom(6)" if size < minimum else False)
    transact(alice, ix(alice, ADD, minimum, *inputs, deadline=start))
    clock(1)
    transact(alice, ix(alice, REMOVE, minimum, *outputs, deadline=start), "Custom(5)")
    transact(alice, ix(alice, REMOVE, minimum + 1, *outputs), "Custom(6)")
    x, y = outputs
    transact(alice, ix(alice, REMOVE, minimum, x+1, y), slippage)
    transact(alice, ix(alice, REMOVE, minimum, x, y+1), slippage)
    for remaining in (minimum, 0):
        old = [balance(k) for k in a[9:11]]
        transact(alice, ix(alice, REMOVE, minimum, *outputs, deadline=start+1))
        assert tuple(balance(k) - n for k, n in zip(a[9:11], old)) == outputs
        assert int.from_bytes(data(a[5])[152:168], "little") == remaining
        assert int.from_bytes(data(POOL)[360:376], "little") == remaining
        assert pending(alice) == (0, 299)
    # A duplicate close in one transaction must roll back the first refund.
    transact(alice, ix(alice, CLOSE), "InvalidAccountData", prepare=(ix(alice, CLOSE),))
    transact(alice, ix(alice, CLOSE))
    transact(alice, ix(alice, CLOSE), "InvalidAccountData")


# The single-instruction replay cannot see intermediate state in this batch.
# Close, prefund the cleared member and reopen at a new timestamp atomically.
vm = new_vm()
clock(0)
alice = wallet()
a = addresses(pid, alice.pubkey())
transact(alice, ix(alice, INIT, unit))
transact(alice, ix(alice, REMOVE, unit))
clock(301)
native = vm.get_balance(a[0])
before = {k: vm.get_account(k) for k in a}
prefund = transfer(TransferParams(from_pubkey=a[0], to_pubkey=a[2],
                                  lamports=vm.minimum_balance_for_rent_exemption(0)))
reopen = ix(alice, ADD, minimum, 1, 16)
result = submit(alice, [ix(alice, CLOSE), prefund, reopen])
assert not isinstance(result, FailedTransactionMetadata), result
assert vm.get_balance(a[0]) == native - 5000
assert all(vm.get_balance(k) == before[k].lamports for k in a[2:6])
assert pending(alice) == (0, 300)
assert int.from_bytes(data(a[5])[152:168], "little") == minimum
assert int.from_bytes(data(POOL)[360:376], "little") == minimum
check_receipt(a)
check_principal(reopen, before)
transact(alice, ix(alice, REMOVE, minimum, 0, 15))
transact(alice, ix(alice, CLOSE))


# A pause or a changed fee blocks both new and existing deposits. Neither
# should block removal, settlement after a full exit, or rent recovery.
for offset, replacement in [(481, b"\x01"), (8, pack("<Q", 19_000_000))]:
    vm = new_vm()
    clock(0)
    alice, caller = wallet(), wallet()
    transact(alice, ix(alice, INIT, 2 * unit))
    swap(caller, sol)
    due, wait = pending(alice)
    assert due > 0 and wait == 300
    pool = vm.get_account(POOL)
    updated = bytearray(pool.data)
    updated[offset:offset+len(replacement)] = replacement
    vm.set_account(POOL, Account(pool.lamports, bytes(updated), pool.owner))
    for w in (alice, caller):
        transact(w, ix(w, ADD, unit), "InvalidAccountData")
    for _ in range(2):
        transact(alice, ix(alice, REMOVE, unit))
        assert pending(alice) == (due, wait)
    clock(300)
    assert pay(alice, caller) == due
    transact(alice, ix(alice, CLOSE))


def destinations(original, pair, signed=True):
    metas = original.accounts
    metas[0] = AccountMeta(metas[0].pubkey, signed, metas[0].is_writable)
    for i, key in enumerate(pair, 9):
        metas[i] = AccountMeta(key, False, True)
    return Instruction(pid, original.data, metas)


# Loss of authority over even the X ATA used to block wSOL-only claims.
vm = new_vm()
clock(0)
alice, caller = wallet(), wallet()
a = addresses(pid, alice.pubkey())
alt = [Pubkey.new_unique(), Pubkey.new_unique()]
token_account(alt[0], a[0], X, 1000 * token)
token_account(alt[1], a[0], Y, 100 * sol)
transact(alice, destinations(ix(alice, INIT, unit), alt), "InvalidSeeds")
transact(alice, ix(alice, INIT, unit))
transact(alice, destinations(ix(alice, ADD, unit), alt), "InvalidSeeds")
native = vm.get_balance(a[0])
transact(alice, ix(alice, ADD, 2 << 64))
assert vm.get_balance(a[0]) == native - 5000
transact(alice, Instruction(TOKEN, bytes([6, 2, 1]) + bytes(caller.pubkey()), [
    AccountMeta(a[9], False, True), AccountMeta(a[0], True, False)]))
swap(caller, sol)
clock(300)
owed, wait = pending(alice)
assert owed > 0 and wait == 0
remove = ix(alice, REMOVE, unit + (2 << 64))
claim = ix(alice, CLAIM)
transact(caller, claim, "InvalidAccountData")
transact(alice, remove, "InvalidAccountData")
transact(caller, destinations(claim, alt, False), "InvalidSeeds")
transact(caller, destinations(remove, alt, False), "MissingRequiredSignature")
for original in (remove, claim):
    for i, mint in enumerate((X, Y)):
        foreign = ata(caller.pubkey(), mint)
        transact(alice, replace_account(destinations(original, alt), 9+i, foreign), "InvalidAccountData")
    transact(alice, destinations(original, alt[::-1]), "InvalidAccountData")
    transact(alice, destinations(original, [alt[0], alt[0]]), "InvalidArgument")

# Recovery still rejects delegated accounts and third-party close authorities.
provider = AccountMeta(a[0], True, False)
x_dest, y_dest = [AccountMeta(k, False, True) for k in alt]
transact(alice, Instruction(TOKEN, bytes([4]) + pack("<Q", 1), [
    x_dest, AccountMeta(caller.pubkey(), False, False), provider]))
for original in (remove, claim):
    transact(alice, destinations(original, alt), "InvalidAccountData")
transact(alice, Instruction(TOKEN, bytes([5]), [x_dest, provider]))
transact(alice, Instruction(TOKEN, bytes([6, 3, 1]) + bytes(caller.pubkey()), [y_dest, provider]))
for original in (remove, claim):
    transact(alice, destinations(original, alt), "InvalidAccountData")
transact(caller, Instruction(TOKEN, bytes([6, 3, 0]), [
    y_dest, AccountMeta(caller.pubkey(), True, False)]))

old = [balance(k) for k in alt]
vaults = [balance(k) for k in a[7:9]]
transact(alice, owner_exit(pid, alice.pubkey(), REMOVE, *alt, liquidity=unit + (2 << 64),
                           x=1, y=1, deadline=start+100000))
for i in range(2):
    assert balance(alt[i]) - old[i] == vaults[i] - balance(a[7+i]) > 0
assert pending(alice) == (owed, 0)
old = [balance(k) for k in alt]
transact(alice, owner_exit(pid, alice.pubkey(), CLAIM, *alt))
assert [balance(k) for k in alt] == [old[0], old[1] + owed]
assert pending(alice) == (0, 300)
transact(alice, ix(alice, CLOSE))
print(f"Passed {calls} signed local transactions including rejected cases")
if len(sys.argv) > 3:
    replay.export(sys.argv[3])

"""Offline deployment rehearsal and budget, matching the existing loader-v3 deployer.
No RPC, saved keypairs or broadcasting. Pass the mainnet rent rate in lamports per
byte (including exemption multiplier) and payer balance for a specific dry run.
"""
from hashlib import sha256
from pathlib import Path
from struct import pack
from sys import argv

from solders.compute_budget import set_compute_unit_limit, set_compute_unit_price
from solders.instruction import AccountMeta, Instruction
from solders.keypair import Keypair
from solders.litesvm import LiteSVM
from solders.pubkey import Pubkey
from solders.rent import Rent
from solders.system_program import create_account, create_account_with_seed, ID as SYSTEM
from solders.sysvar import RENT, CLOCK
from solders.transaction import Transaction
from solders.transaction_metadata import FailedTransactionMetadata

assert __debug__
code = (Path(__file__).resolve().parents[3] / ".local" / "community_lp.so").read_bytes()
length = len(code)
loader = Pubkey.from_string("BPFLoaderUpgradeab1e11111111111111111111111")
rate = int(argv[1]) if len(argv) > 1 else 2575
start = int(argv[2]) if len(argv) > 2 else 2_000_000_000
bank = LiteSVM()
bank.set_rent(Rent(rate))
bank.warp_to_slot(486920353)
payer, authority, program = Keypair(), Keypair(), Keypair()
pay, auth, pid = (s.pubkey() for s in (payer, authority, program))
pd = Pubkey.find_program_address([bytes(pid)], loader)[0]
seed = "community-" + sha256(code).hexdigest()[:18]
buffer = Pubkey.create_with_seed(pay, seed, loader)
bank.airdrop(pay, start)
rent = bank.minimum_balance_for_rent_exemption


def meta(key, signer=False, writable=False):
    return AccountMeta(key, signer, writable)


def send(limit, instructions, signers):
    tx = Transaction.new_signed_with_payer(
        [set_compute_unit_limit(limit), set_compute_unit_price(10_000), *instructions],
        pay, signers, bank.latest_blockhash())
    assert len(bytes(tx)) <= 1232
    tx.verify()
    r = bank.send_transaction(tx)
    if isinstance(r, FailedTransactionMetadata):
        raise RuntimeError(r.err())


send(200_000, [
    create_account_with_seed(dict(from_pubkey=pay, to_pubkey=buffer, base=pay,
        seed=seed, lamports=rent(length+37), space=length+37, owner=loader)),
    Instruction(loader, bytes(4), [meta(buffer, False, True), meta(auth)])
], [payer])
offsets = range(0, length, 800)
for offset in offsets:
    chunk = code[offset:offset+800]
    send(40_000, [Instruction(loader, pack("<IIQ", 1, offset, len(chunk)) + chunk,
                              [meta(buffer, False, True), meta(auth, True)])], [payer, authority])
assert bank.get_account(buffer).data[37:] == code
send(1_400_000, [
    create_account(dict(from_pubkey=pay, to_pubkey=pid, lamports=rent(36), space=36, owner=loader)),
    Instruction(loader, pack("<IQ", 2, length), [
        meta(pay, True, True), meta(pd, False, True), meta(pid, False, True),
        meta(buffer, False, True), meta(RENT), meta(CLOCK), meta(SYSTEM), meta(auth, True)])
], [payer, authority, program])
assert bank.get_account(pid).executable and bank.get_account(pd).data[45:] == code
assert not bank.get_balance(buffer)
debit = start - bank.get_balance(pay)
locked = rent(36) + rent(length+45)
assert debit - locked == 7000 + 10400*len(offsets) + 29000
# Sizes of venue, member, receipt mint, holding, position, pool and token vaults.
setup = sum(map(rent, [40, 16, 465, 165, 408, 1112, 165, 165]))
print(f"Bytes {length}, transactions {len(offsets)+2}, rent {locked}, fees {debit-locked}, deploy {debit}")
print(f"Pool and first position rent {setup}, wSOL ATA {rent(165)}, balance after deployment {start-debit}")

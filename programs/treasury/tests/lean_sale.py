"""Offline Lean Split SOL -> DAMM v2 fixture. Only disposable LiteSVM signers.

In damm_vm.Lab, load the router, set the Clock, then call
    sale = launch(vm, MARKET, X)
    inherited = addresses(vm, sale)
before router preparation/adoption. Only the standalone handover test runs
the router. Both entry points honor --quote-first for Lean Finalize.
REBASE_FEE_CASE=lean selects the 50% -> 2% SOL-only form (X first).
Pass fees=FeeTerms(...) to exercise other valid selections.
See lean_sale.md for pins, fixture inputs and standalone checks.
"""
from dataclasses import astuple
from hashlib import sha256
from math import isqrt
import os
from pathlib import Path
from struct import pack
import sys

from solders.account import Account
from solders.address_lookup_table_account import (
    ADDRESS_LOOKUP_TABLE_ID, LOOKUP_TABLE_META_SIZE, AddressLookupTableAccount, LookupTableMeta,
)
from solders.compute_budget import request_heap_frame, set_compute_unit_limit
from solders.instruction import AccountMeta, Instruction
from solders.keypair import Keypair
from solders.litesvm import LiteSVM
from solders.message import MessageV0
from solders.pubkey import Pubkey
from solders.system_program import CreateAccountParams, TransferParams, create_account, transfer
from solders.sysvar import RENT
from solders.transaction import Transaction, VersionedTransaction
from solders.transaction_metadata import FailedTransactionMetadata
from solders.transaction_status import TransactionErrorInsufficientFundsForRent

sys.path.insert(0, str(Path(__file__).resolve().parents[3]))
from keeper.protocol import CP, LOADER, SYSTEM, TOKEN, TOKEN_2022, WSOL, damm_pool, pda
from keeper.damm_state import FeeTerms
from programs.handover import (FEE_LAYOUT, STATIC_FEES, announcement_fees, decode_fees,
                               validate_escrow_handoff)

TEMP = Path(os.environ["TEMP"])
LEAN = Pubkey.from_string("9NEgTJH6AD3deyLiWstiSPJ81whV5FArjpXXmkV83fbs")
LEAN_SHA = "2e1c6ebdf14be80d924cc9d1a64f765898ba0b77d45dd5bee89496a3b53661ab"
DAMM_SHA = "967ff9fb161eec2e62f66d2c899100739fb747c445f697b8625c86b31b9a2022"
TREASURY = Pubkey.from_string("5nz2dksxmDg2wwbbTEdQuYsn6KgwWmgMxog4xeYqC61F")
BUYBACK = Pubkey.from_string("5PHS2HPbzMHQ5PVWMJMdABqhUNoZdKvLjqDfybHdySk8")
ATA = Pubkey.from_string("ATokenGPvbdGVxr1b2hvZbsiqW5xWH25efTNsLJA8knL")
ALT = Pubkey.from_string("zUuxR62oX9oAEewDyX8ZgkwCcWsBt5o4hZR5Ch9BXqR")
POOL_AUTH = pda(CP, b"pool_authority")
EVENT = pda(CP, b"__event_authority")
LOW = 4_295_048_016
HIGH = 79_226_673_521_066_979_257_578_248_091
UNIT, SOL = 10**6, 10**9
BUYERS, POOL_X = 10_000 * UNIT, 90_000 * UNIT
SUPPLY = BUYERS + POOL_X
ACCEPTED = 51_280_000_000
END, DAY = 1_800_000_000, 86_400
QUOTE_FIRST = "--quote-first" in sys.argv
BIN = 1_844_674_407_370_955


def form_fees(trading, *, start=None, minutes=0, dynamic=False, sol_only=False):
    """Mirror Lean's form after conversion of percentages to numerators over 10**9."""
    if type(trading) is not int or not 100_000 <= trading <= 100_000_000:
        raise ValueError("trading fee must be 0.01% to 10%")
    params = dict(collect=int(sol_only), cliff=trading, periods=0, period=0, reduction=0,
                  dynamic=0, filter_period=0, decay=0, dyn_reduction=0, max_volatility=0, control=0)
    if start is not None or minutes:
        if (type(start) is not int or type(minutes) is not int or
                not trading < start <= 500_000_000 or not 1 <= minutes <= 1440):
            raise ValueError("invalid anti-sniper settings")
        params.update(cliff=start, periods=minutes, period=60, reduction=(start-trading)//minutes)
    if dynamic:
        # web/launch.js dynamicFeeTerms uses the entered trading fee, even
        # when integer division leaves the last scheduled fee slightly higher.
        volatility = ((isqrt((11500 << 128) // 10000) - (1 << 64)) // BIN) * 20_000
        control = ((trading // 5) * 10**11 - (10**11 - 1)) // volatility**2
        params.update(dynamic=1, filter_period=10, decay=120, dyn_reduction=5000,
                      max_volatility=volatility, control=control)
    return FeeTerms(**params)


LEAN_FEES = form_fees(20_000_000, start=500_000_000, minutes=8, dynamic=True, sol_only=True)
FEE_CASE = os.environ.get("REBASE_FEE_CASE", "legacy")
if FEE_CASE not in ("legacy", "lean"):
    raise ValueError("REBASE_FEE_CASE must be legacy or lean")
DEFAULT_FEES = LEAN_FEES if FEE_CASE == "lean" else STATIC_FEES


def _ordered(x, y):
    """Convert X/wSOL to DAMM A/B, or invert the same permutation."""
    return (y, x) if QUOTE_FIRST else (x, y)


def _data(vm, key, owner, size=None):
    acc = vm.get_account(key)
    assert acc and acc.owner == owner and (size is None or len(acc.data) == size), str(key)
    return acc.data


def _number(data, offset, width=8):
    return int.from_bytes(data[offset:offset + width], "little")


def _amount(vm, key, program=TOKEN):
    return _number(_data(vm, key, program), 64)


def _program_data(vm, program):
    key = pda(LOADER, program)
    assert _data(vm, program, LOADER, 36) == pack("<I", 2) + bytes(key)
    assert vm.get_account(program).executable
    data = _data(vm, key, LOADER)
    assert data[:4] == pack("<I", 3) and len(data) > 45
    return key, data


def _install(vm, program, filename, pin):
    if vm.get_account(program) is None:
        elf = (TEMP / filename).read_bytes()
        if sha256(elf).hexdigest() != pin:
            raise ValueError(f"SHA-256 mismatch for {filename}")
        vm.add_program(program, elf)
    _, data = _program_data(vm, program)
    if sha256(data[45:]).hexdigest() != pin:
        raise ValueError(f"unexpected installed program at {program}")


def _table(vm):
    # web/launch.js altAddresses(NETS.mainnet), deduplicated in insertion order.
    keys = [TOKEN, TOKEN_2022, SYSTEM, ATA, RENT, WSOL,
            Pubkey.from_string("EPjFWdd5AufqSSqeM2qN1xzybapC8G4wEGGkZwyTDt1v"), TREASURY, BUYBACK,
            Pubkey.from_string("BgUcdcjV71LtCFMa8cKqa2EitBgVVuSsffxC9cs57ptN"),
            Pubkey.from_string("CPMMoo8L3F4NbTegBCKVNunggL7H1ZpdTHKxQB5qKP1C"),
            Pubkey.from_string("D4FPEruKEHrG5TenZ2mpDGEfu1iUvTiqBxvpU8HLBvC2"),
            Pubkey.from_string("GpMZbSM2GgvTKHJirzeGfMFoaZ8UR2X7F4v8vHTvxFbL"),
            Pubkey.from_string("DNXgeM9EiiaAbaWvwjHj9fQQLAX5ZsfHyvmYUNRAdNC8"),
            CP, POOL_AUTH, EVENT,
            Pubkey.from_string("LockrWmn6K5twhz3y9w1dQERbmgSaRkfnTeTKbpofwE"),
            Pubkey.from_string("3f7GcQFG397GAaEnv51zR6tsTVihYRydnydDD1cXekxH"),
            Pubkey.from_string("metaqbxxUerdq28cj1RbAWkYQm3ybzjb6a8bt518x1s")]
    header = (pack("<I", 1) + bytes(LookupTableMeta())).ljust(LOOKUP_TABLE_META_SIZE, b"\0")
    raw = header + b"".join(map(bytes, keys))
    if vm.get_account(ALT) is None:
        vm.set_account(ALT, Account(vm.minimum_balance_for_rent_exemption(len(raw)), raw,
                                    ADDRESS_LOOKUP_TABLE_ID))
    assert _data(vm, ALT, ADDRESS_LOOKUP_TABLE_ID) == raw
    return AddressLookupTableAccount(ALT, keys)


def _terms(x, recipient, nft):
    pool = damm_pool(x)
    return dict(pool=pool, rx=pda(CP, b"token_vault", x, pool),
                ry=pda(CP, b"token_vault", WSOL, pool), passive=nft,
                passivePosition=pda(CP, b"position", nft),
                passiveNFTAccount=pda(ATA, recipient, TOKEN_2022, nft))


def addresses(vm, sale):
    """Derive the inherited accounts from a finalized sale. Price and L are current."""
    d = _data(vm, sale, LEAN, 744)
    assert d[:8] == b"LLAUNCH1" and d[9:14] == bytes([0, 3, 2, 6, 9])
    assert d[536:568] == d[644:676]
    keys = _terms(*(Pubkey.from_bytes(d[i:i+32]) for i in (16, 536, 712)))
    assert bytes(keys["pool"]) == d[320:352]
    pool = _data(vm, keys["pool"], CP, 1112)
    return dict(keys, sale=sale, sqrt_price=_number(pool, 456, 16), liquidity=_number(pool, 360, 16))


def _supported(a, b, sqrt):
    return min(a * sqrt * HIGH // (HIGH - sqrt), (b << 128) // (sqrt - LOW), (1 << 128) - 1)


def _inventory(liquidity, sqrt):
    """Redeemable X and wSOL, rounded down in each DAMM leg."""
    a = liquidity * (HIGH - sqrt) // (sqrt * HIGH)
    b = liquidity * (sqrt - LOW) >> 128
    return _ordered(a, b)


def damm_liquidity(x, y):
    """Lean's finite-range bisection. Inputs are raw amounts in DAMM A/B order."""
    lo, hi = LOW + 1, HIGH - 1
    while hi - lo > 1:
        s = (hi + lo) // 2
        if (s - LOW) * s * HIGH * x < (y * (HIGH - s)) << 128:
            lo = s
        else:
            hi = s
    return _supported(x, y, lo), lo


def _ro(key):
    return AccountMeta(key, False, False)


def _rw(key):
    return AccountMeta(key, False, True)


def _sign(key):
    return AccountMeta(key, True, True)


def _ata(payer, owner, mint):
    return Instruction(ATA, b"\x01", [
        _sign(payer), _rw(pda(ATA, owner, TOKEN, mint)), _ro(owner), _ro(mint),
        _ro(SYSTEM), _ro(TOKEN)])


def _fund(vm, amount):
    signer = Keypair()
    vm.set_account(signer.pubkey(), Account(amount, b"", SYSTEM))
    return signer


def _create(vm, payer, key, size, owner):
    return create_account(CreateAccountParams(from_pubkey=payer, to_pubkey=key, space=size,
                                              lamports=vm.minimum_balance_for_rent_exemption(size),
                                              owner=owner))


def _send(vm, label, signers, instructions, *, table=None, error=None):
    payer = signers[0].pubkey()
    block = vm.latest_blockhash()
    ixs = [request_heap_frame(256 * 1024), set_compute_unit_limit(1_400_000), *instructions]
    if table:
        tx = VersionedTransaction(MessageV0.try_compile(payer, ixs, [table], block), signers)
    else:
        tx = Transaction.new_signed_with_payer(ixs, payer, signers, block)
    size = len(bytes(tx))
    assert size <= 1232, (label, size)
    result = vm.send_transaction(tx)
    if isinstance(result, FailedTransactionMetadata):
        logs = result.meta().logs()
        if isinstance(error, Pubkey):
            # A runtime rent failure after Lean itself returned success.
            err = result.err()
            assert isinstance(err, TransactionErrorInsufficientFundsForRent), str(err)
            assert tx.message.account_keys[err.account_index] == error
            assert f"Program {LEAN} success" in logs
            return
        assert (error is not None and f"Custom({error})" in str(result.err())
                and f"Program {LEAN} failed: custom program error: {error:#x}" in logs), (
                    label, str(result.err()), "\n".join(logs[-25:]))
        return
    assert error is None, (label, error)
    if __name__ == "__main__":
        print(label, result.compute_units_consumed(), "CU", size, "bytes")
    return result


class Sale:
    """Single-use fixture on a fresh mint. Individual stages are exposed for tests."""

    def __init__(self, vm, router, mint, payer=None, *, recipient=None, contributors=BUYERS,
                 fees=DEFAULT_FEES):
        if not __debug__:
            raise RuntimeError("Lean fixture requires Python assertions")
        if not 0 < contributors < SUPPLY:
            raise ValueError("two positive token allocations required")
        self.buyers, self.pool_x = contributors, SUPPLY - contributors
        self.fees = fees
        self.vm, self.router, self.x = vm, router, mint
        self.recipient, self.bump = Pubkey.find_program_address([b"mint"], router)
        if recipient is not None and recipient != self.recipient:
            raise ValueError("expected the router mint PDA")
        self.program_data, raw = _program_data(vm, router)
        # solders 0.29 add_program already models a frozen loader-v3 deployment.
        assert raw[12] == 0 and len(raw) <= 45 + 2**20
        self.digest = sha256(raw[45:]).digest()
        _install(vm, LEAN, "lean_sale_split_damm.so", LEAN_SHA)
        _install(vm, CP, "rebase-dammv2-1214.so", DAMM_SHA)
        if vm.get_account(WSOL) is None:
            vm.set_account(WSOL, Account(vm.minimum_balance_for_rent_exemption(82),
                                         bytes(44) + bytes([9, 1]) + bytes(36), TOKEN))
        assert vm.get_account(damm_pool(mint)) is None
        self.launcher = payer if payer is not None else _fund(vm, 10 * SOL)
        self.payer = self.launcher.pubkey()
        self.record = Keypair()
        self.claimers = {}
        self.sale = self.record.pubkey()
        self.auth, self.auth_bump = Pubkey.find_program_address([b"auth", bytes(self.sale)], LEAN)
        self.vault = pda(ATA, self.auth, TOKEN, mint)
        self.source = pda(ATA, self.payer, TOKEN, mint)
        self.protocol_x = pda(ATA, self.recipient, TOKEN, mint)
        self.clock(END - 2 * DAY)
        # X is a fixed lab pubkey with no signer. Simulate only the empty mint,
        # then have the launcher mint the supply and retain authority until Announce.
        if vm.get_account(mint) is not None:
            assert _number(_data(vm, mint, TOKEN, 82), 36) == 0
        empty = pack("<I", 1) + bytes(self.payer) + bytes(8) + bytes([6, 1]) + bytes(36)
        vm.set_account(mint, Account(vm.minimum_balance_for_rent_exemption(82), empty, TOKEN))
        _send(vm, "SPL issuance", [self.launcher], [
            _ata(self.payer, self.payer, mint),
            _ata(self.payer, self.recipient, mint),
            Instruction(TOKEN, pack("<BQB", 14, SUPPLY, 6),
                        [_rw(mint), _rw(self.source), _sign(self.payer)])])
        assert _amount(vm, self.source) == SUPPLY
        self.check_mint(self.payer)

    def clock(self, when):
        c = self.vm.get_clock()
        c.unix_timestamp = when
        self.vm.set_clock(c)

    def check_mint(self, authority):
        data = _data(self.vm, self.x, TOKEN, 82)
        assert data == pack("<I", 1) + bytes(authority) + pack("<QBB", SUPPLY, 6, 1) + bytes(36)

    def state(self):
        return _data(self.vm, self.sale, LEAN, 744)

    def announce(self, soft, hard, *, check_rollback=False):
        vm = self.vm
        # Pro rata, no wallet limit, unlocked NFT.
        terms = bytearray(304)
        terms[:46] = pack("<BB5Q4B", 0, self.auth_bump, END - DAY, END, soft, hard,
                          9500, 1, 0, 4, self.bump)
        terms[46:82] = pack("<BQBQBQBQ", 1, self.buyers, 2, self.pool_x, 3, 0, 4, 0)
        terms[100:168] = bytes(self.router) + self.digest + b"mint"
        terms[197] = 1
        terms[198:240] = FEE_LAYOUT.pack(*astuple(self.fees))
        terms[240:272] = bytes(self.recipient)
        ix = Instruction(LEAN, bytes(terms), [
            _sign(self.sale), _sign(self.payer), _rw(self.source), _rw(self.vault), _ro(self.x),
            _ro(self.auth), _ro(TOKEN), _ro(self.payer), _ro(self.router), _ro(self.program_data)])
        self.announcement=ix
        # SetAuthority(MintTokens, Some(launch authority)) immediately precedes
        # Announce. An invalid launch must leave the launcher in control of X.
        prefix = [_create(vm, self.payer, self.sale, 744, LEAN), _ata(self.payer, self.auth, self.x),
                  Instruction(TOKEN, bytes([6, 0, 1]) + bytes(self.auth), [_rw(self.x), _sign(self.payer)])]
        signers = [self.launcher, self.record]
        assert validate_escrow_handoff([*prefix,ix],self.router,self.x,self.digest,
            soft=soft,hard=hard,now=vm.get_clock().unix_timestamp,
            window=(END-DAY,END),fees=self.fees)==self.recipient
        self.check_mint(self.payer)
        if check_rollback:
            invalid = bytearray(ix.data)
            invalid[132] ^= 1  # Lean rejects a mismatched router hash after SPL SetAuthority.
            bad = Instruction(LEAN, bytes(invalid), ix.accounts)
            _send(vm, "Rejected Announce", signers, [*prefix, bad], error=18)
            assert vm.get_account(self.sale) is None and vm.get_account(self.vault) is None
            assert _amount(vm, self.source) == SUPPLY
            self.check_mint(self.payer)
        _send(vm, "Announce", signers, [*prefix, ix])
        d = self.state()
        assert d[:16] == b"LLAUNCH1" + bytes([self.auth_bump, 0, 3, 1, 6, 9, 0, 0])
        assert d[16:80] == bytes(self.x) + bytes(self.vault)
        assert d[176:248] == pack("<9Q", END - 2 * DAY, END - DAY, END, END + 2 * DAY,
                                  soft, hard, self.buyers, self.pool_x, 0)
        assert d[448:468] == pack("<QQ4B", 9500, 0, 1, 0, 4, self.bump)
        assert d[472:568] == bytes(self.router) + self.digest + bytes(self.recipient)
        assert d[568:600] == b"mint".ljust(32, b"\0") and d[600:708] == terms[196:]
        assert decode_fees(d[602:644]) == announcement_fees(ix) == self.fees
        assert _amount(vm, self.source) == 0 and _amount(vm, self.vault) == SUPPLY
        self.check_mint(self.auth)

    def contribute(self, amount):
        vm = self.vm
        buyer, receipt = _fund(vm, amount + SOL), Keypair()
        user, key = buyer.pubkey(), receipt.pubkey()
        before = vm.get_balance(self.sale)
        ix = Instruction(LEAN, pack("<BQ", 2, amount),
                         [_rw(self.sale), _sign(key), _sign(user), _ro(SYSTEM)])
        _send(vm, "Contribute", [buyer, receipt], [_create(vm, user, key, 80, LEAN), ix])
        assert _data(vm, key, LEAN, 80) == b"LLRCPT01" + bytes(self.sale) + bytes(user) + pack("<Q", amount)
        assert vm.get_balance(self.sale) == before + amount
        self.claimers[key] = buyer
        return key

    def prepare_rent(self, accepted):
        """Top up only destinations whose incoming SOL would leave them below rent."""
        fee = accepted // 20
        remainder = accepted - fee - accepted * 9500 // 10_000
        rent = self.vm.minimum_balance_for_rent_exemption(0)
        topups = []
        for dest, payment in [(TREASURY, fee // 2), (BUYBACK, fee - fee // 2),
                              (self.recipient, remainder)]:
            balance = self.vm.get_balance(dest) or 0
            if payment and balance + payment < rent:
                topups.append(transfer(TransferParams(from_pubkey=self.payer, to_pubkey=dest,
                                                       lamports=rent - balance)))
        if topups:
            _send(self.vm, "Fund rent", [self.launcher], topups)

    def finalize(self, accepted, *, error=None):
        vm = self.vm
        self.check_mint(self.auth)
        finalizer, nft, wsol = _fund(vm, 3 * SOL), Keypair(), Keypair()
        payer, passive, quote = finalizer.pubkey(), nft.pubkey(), wsol.pubkey()
        keys = _terms(self.x, self.recipient, passive)
        original_nft = pda(CP, b"position_nft_account", passive)
        pool_y = accepted * 9500 // 10_000
        liq, sqrt = damm_liquidity(*_ordered(self.pool_x, pool_y))
        vault_a, vault_b = _ordered(keys["rx"], keys["ry"])
        # LP destination and protocol recipient are the same account (#22 and #27).
        ix = Instruction(LEAN, bytes([4, QUOTE_FIRST]) + liq.to_bytes(16, "little") + sqrt.to_bytes(16, "little"), [
            _rw(self.sale), _sign(payer), _rw(self.auth), _rw(self.vault), _rw(self.x), _ro(TOKEN),
            _rw(quote), _ro(WSOL), _ro(TOKEN), _ro(SYSTEM), _rw(TREASURY), _rw(BUYBACK), _ro(CP),
            _sign(passive), _rw(original_nft), _ro(POOL_AUTH), _rw(keys["pool"]),
            _rw(keys["passivePosition"]), _rw(vault_a), _rw(vault_b), _ro(TOKEN_2022),
            _ro(EVENT), _rw(self.recipient), _rw(keys["passiveNFTAccount"]), _ro(ATA),
            _ro(self.router), _ro(self.program_data), _rw(self.recipient), _rw(self.protocol_x),
            _rw(Pubkey.new_unique())])  # unused protocol quote account for SOL

        def balances():
            return tuple(vm.get_balance(k) or 0 for k in (TREASURY, BUYBACK, self.recipient))

        before = balances()
        d = self.state()
        _send(vm, "Finalize", [finalizer, nft, wsol], [
            _create(vm, payer, quote, 165, TOKEN),
            Instruction(TOKEN, bytes([18]) + bytes(self.auth), [_rw(quote), _ro(WSOL)]),
            transfer(TransferParams(from_pubkey=payer, to_pubkey=self.auth, lamports=SOL)), ix],
            table=_table(vm), error=error)
        if error is not None:
            assert d == self.state() and before == balances()
            assert all(vm.get_account(a) is None for a in [quote, *keys.values()])
            assert _amount(vm, self.vault) == SUPPLY
            self.check_mint(self.auth)
            return
        d = self.state()
        assert d[11] == 2 and d[272:288] == pack("<QQ", accepted, END)
        assert d[600:708] == self.announcement.data[196:304]
        assert addresses(vm, self.sale) == dict(keys, sale=self.sale, liquidity=liq, sqrt_price=sqrt)
        fee = accepted // 20
        remainder = accepted - pool_y - fee
        assert remainder == int(accepted % 20 != 0)
        assert tuple(a - b for a, b in zip(balances(), before)) == (fee // 2, fee - fee // 2, remainder)
        assert _amount(vm, self.protocol_x) == 0 and _amount(vm, self.vault) == self.buyers
        assert vm.get_account(quote) is None
        assert _amount(vm, original_nft, TOKEN_2022) == 0
        self.check_mint(self.recipient)
        self.check_pool(keys, liq, sqrt, pool_y)

    def check_pool(self, keys, liq, sqrt, pool_y):
        vm = self.vm
        pool = _data(vm, keys["pool"], CP, 1112)
        assert pool[:8] == bytes.fromhex("f19a6d0411b16dbc")
        # CP stores a padded linear scheduler, followed by dynamic parameters
        # in a different field order. Runtime volatility starts at zero.
        f = self.fees
        assert pool[8:48] == pack("<Q6xHQQ8x", f.cliff, f.periods, f.period, f.reduction)
        assert pool[54:56] == bytes(2)
        assert pool[56:152] == pack("<B7xII4H8xQ56x", f.dynamic, f.max_volatility,
                                    f.control, f.dynamic, f.filter_period, f.decay,
                                    f.dyn_reduction, BIN * f.dynamic)
        assert not (f.collect and QUOTE_FIRST)
        bindings = _ordered(self.x, WSOL) + _ordered(keys["rx"], keys["ry"])
        assert pool[168:296] == b"".join(map(bytes, bindings))
        assert _number(pool, 152, 16) == _number(pool, 456, 16) == sqrt
        assert _number(pool, 424, 16) == LOW and _number(pool, 440, 16) == HIGH
        assert _number(pool, 472) == END and pool[480:487] == bytes([1, 0, 0, 0, f.collect, 1, 1])
        assert _number(pool, 360, 16) == liq > 0 and not any(pool[552:568])
        assert pool[680:697] == pack("<QQB", *_ordered(self.pool_x, pool_y), 1)
        x, y = _inventory(liq, sqrt)
        assert 0 <= self.pool_x - x <= 1 and 0 <= pool_y - y <= 1
        for key, mint, amount in [(keys["rx"], self.x, self.pool_x), (keys["ry"], WSOL, pool_y)]:
            vault = _data(vm, key, TOKEN, 165)
            assert vault[:72] == bytes(mint) + bytes(POOL_AUTH) + pack("<Q", amount)
        pos = _data(vm, keys["passivePosition"], CP, 408)
        nft = bytes(keys["passive"])
        assert pos[:72] == bytes.fromhex("aabc8fe47a40f7d0") + bytes(keys["pool"]) + nft
        assert _number(pos, 152, 16) == liq and not any(pos[168:200]) and not any(pos[392:396])
        mint = _data(vm, keys["passive"], TOKEN_2022, 465)
        assert mint[36:46] == pack("<QBB", 1, 0, 1)
        holding = _data(vm, keys["passiveNFTAccount"], TOKEN_2022, 170)
        assert holding[:72] == nft + bytes(self.recipient) + pack("<Q", 1)
        assert holding[72:] == bytes(36) + b"\1" + bytes(56) + bytes([2, 7, 0, 0, 0])

    def claim(self, receipt, *, buyer=None):
        vm = self.vm
        raw = _data(vm, receipt, LEAN, 80)
        user = Pubkey.from_bytes(raw[40:72])
        dest = pda(ATA, user, TOKEN, self.x)
        d = self.state()
        amount, raised = _number(raw, 72), _number(d, 256)
        share = amount * self.buyers // raised
        excess = amount * (raised - _number(d, 272)) // raised
        balance = vm.get_balance(user) + vm.get_balance(receipt)
        ix = Instruction(LEAN, b"\x05", [
            _rw(self.sale), _rw(receipt), _rw(user), _rw(dest),
            _rw(self.vault), _ro(self.x), _ro(self.auth), _ro(TOKEN)])
        _send(vm, "Claim", [self.launcher], [_ata(self.payer, user, self.x), ix])
        assert vm.get_account(receipt) is None and vm.get_balance(user) == balance + excess
        assert _amount(vm, dest) == share
        assert _number(self.state(), 296) == _number(d, 296) + share
        claimant = self.claimers.pop(receipt)
        if buyer is not None:
            # Only the disposable contributor signs for its X. Lab's buyer
            # receives the tokens without signing or spending SOL.
            owner = buyer.pubkey()
            target = pda(ATA, owner, TOKEN, self.x)
            prior = _amount(vm, target) if vm.get_account(target) else 0
            move = Instruction(TOKEN, pack("<BQB", 12, share, 6),
                               [_rw(dest), _ro(self.x), _rw(target), AccountMeta(user, True, False)])
            _send(vm, "Transfer claimed X", [self.launcher, claimant],
                  [_ata(self.payer, owner, self.x), move])
            assert _amount(vm, dest) == 0 and _amount(vm, target) == prior + share

    def reclaim(self, *, error=None):
        """Tag 9 cancels before open or reclaims unsold X after failure."""
        vm = self.vm
        d = self.state()
        ix = Instruction(LEAN, b"\x09", [
            _rw(self.sale), _sign(self.payer), _rw(self.source), _rw(self.vault),
            _ro(self.x), _ro(self.auth), _ro(TOKEN)])
        _send(vm, "Reclaim", [self.launcher], [ix], error=error)
        if error is not None:
            assert self.state() == d
            assert _amount(vm, self.source) == 0 and _amount(vm, self.vault) == SUPPLY
            return
        assert self.state()[11] == 3 and vm.get_account(damm_pool(self.x)) is None
        assert _amount(vm, self.source) == SUPPLY and _amount(vm, self.vault) == 0
        # Reclaim returns tokens, but does not reassign the SPL mint authority.
        self.check_mint(self.auth)

    def refund(self, receipt, *, error=None):
        vm = self.vm
        raw = _data(vm, receipt, LEAN, 80)
        user = Pubkey.from_bytes(raw[40:72])
        amount = _number(raw, 72)
        d = self.state()
        before, rent = vm.get_balance(user), vm.get_balance(receipt)
        escrow = vm.get_balance(self.sale)
        ix = Instruction(LEAN, b"\x07", [_rw(self.sale), _rw(receipt), _rw(user)])
        _send(vm, "Refund", [self.launcher], [ix], error=error)
        if error is not None:
            assert self.state() == d and vm.get_balance(self.sale) == escrow
            assert vm.get_balance(user) == before and vm.get_balance(receipt) == rent
            assert _data(vm, receipt, LEAN, 80) == raw
            return
        assert vm.get_account(receipt) is None and vm.get_balance(user) == before + rent + amount
        assert vm.get_balance(self.sale) == escrow - amount
        assert _number(self.state(), 288) == _number(d, 288) + amount
        assert _number(self.state(), 264) == _number(d, 264) - 1
        self.claimers.pop(receipt)


def launch(vm, router, mint, payer=None, *, accepted=ACCEPTED, recipient=None, buyer=None,
           contributors=BUYERS, fees=DEFAULT_FEES):
    """Return the launch Pubkey after Finalize and claims. Caps are local test inputs.

    Pass an already loaded router, the X mint pubkey and optionally a funded
    disposable LiteSVM Keypair. buyer receives all claimed X at its classic ATA.
    CLI --quote-first selects wSOL as token A without changing the X/wSOL roles.
    A nonmultiple of 20 lamports leaves 1 lamport at the protocol destination.
    Fund its rent locally first in that case.
    """
    if accepted < 10_000_000:
        raise ValueError("minimum request is 0.01 SOL")
    if QUOTE_FIRST and fees.collect:
        raise ValueError("Lean SOL-only fees require X/wSOL (omit --quote-first)")
    s = Sale(vm, router, mint, payer, recipient=recipient, contributors=contributors, fees=fees)
    s.announce(accepted // 2, accepted * 2)
    s.clock(END - DAY)
    # Use one receipt for odd totals to avoid stranding a base unit in claim floors.
    halves = accepted >= 20_000_000 and accepted % 2 == 0 and contributors % 2 == 0
    amounts = [accepted // 2] * 2 if halves else [accepted]
    receipts = [s.contribute(amount) for amount in amounts]
    assert s.state()[256:272] == pack("<QQ", accepted, len(receipts))
    s.clock(END)
    s.prepare_rent(accepted)
    s.finalize(accepted)
    for receipt in receipts:
        s.claim(receipt, buyer=buyer)
    assert s.state()[264:312] == pack("<6Q", 0, accepted, END, 0, contributors, 0)
    assert _amount(vm, s.vault) == 0
    if buyer is not None:
        assert _amount(vm, pda(ATA, buyer.pubkey(), TOKEN, mint)) == contributors
    assert vm.get_balance(s.sale) == _number(s.state(), 312)
    return s.sale


def _fixture():
    """Load the same local router and clock as Lab without running its constructor."""
    import damm_vm as lab

    vm = LiteSVM().with_transaction_history(0)
    c = vm.get_clock()
    c.slot, c.unix_timestamp = 500_000_000, END
    if lab.REHEARSAL:
        c.epoch = 1100
    vm.set_clock(c)
    vm.add_program_from_file(lab.MARKET, str(TEMP / lab.router_file))
    return vm, lab.MARKET, lab.X


def _success():
    vm, router, x = _fixture()
    _install(vm, CP, "rebase-dammv2-1214.so", DAMM_SHA)
    buyer = _fund(vm, 50 * SOL)
    clock = vm.get_clock()
    sale = launch(vm, router, x, _fund(vm, 10 * SOL), recipient=pda(router, b"mint"), buyer=buyer)
    assert vm.get_clock() == clock and vm.get_balance(buyer.pubkey()) == 50 * SOL
    keys = addresses(vm, sale)
    if QUOTE_FIRST:
        assert keys["sqrt_price"] == 25_072_934_508_775_087_116
        assert keys["liquidity"] == 1_221_453_077_916_041_465_449_273_592_945
    else:
        assert keys["sqrt_price"] == 13_571_700_863_408_932_291
        assert keys["liquidity"] == 1_221_453_077_916_041_465_403_673_592_937
    assert _inventory(keys["liquidity"], keys["sqrt_price"]) == (POOL_X - 1, 48_715_999_999)
    assert _amount(vm, keys["ry"]) == 48_716_000_000
    assert vm.get_balance(pda(router, b"mint")) is None
    print("PASS 51.28 SOL, 90,000 X / 48.716 wSOL, unlocked NFT, mint authority and buyer ATA")


def _rent_replay():
    s = Sale(*_fixture())
    amount = ACCEPTED + 1
    s.announce(SOL, 2 * amount)
    s.clock(END - DAY)
    receipt = s.contribute(amount)
    s.clock(END - 1)
    s.finalize(amount, error=7)
    s.clock(END)
    assert s.vm.get_account(s.recipient) is None
    s.finalize(amount, error=s.recipient)
    assert s.vm.get_account(s.recipient) is None
    s.prepare_rent(amount)
    rent = s.vm.minimum_balance_for_rent_exemption(0)
    assert s.vm.get_balance(s.recipient) == rent
    s.finalize(amount)
    assert s.vm.get_balance(s.recipient) == rent + 1
    s.claim(receipt)
    assert _amount(s.vm, s.vault) == 0
    print("PASS early and unfunded Finalize refused, 51.280000001 SOL settled after rent top-up", rent)


def _overfunded():
    s = Sale(*_fixture())
    s.announce(SOL, 100 * SOL)
    s.clock(END - DAY)
    receipts = [s.contribute(amount * SOL) for amount in (30, 90)]
    s.clock(END)
    s.finalize(100 * SOL)
    root = addresses(s.vm, s.sale)["sqrt_price"]
    assert (root < 1 << 64) if QUOTE_FIRST else (root > 1 << 64)
    for receipt in receipts:
        s.claim(receipt)
    assert s.state()[256:304] == pack("<6Q", 120 * SOL, 0, 100 * SOL, END, 20 * SOL, BUYERS)
    assert _amount(s.vm, s.vault) == 0 and s.vm.get_balance(s.sale) == _number(s.state(), 312)
    print("PASS alternate price and unequal pro rata claims with 20 SOL excess returned")


def _handover():
    """Use a deliberately asymmetric pool to catch swapped X and wSOL amounts."""
    from damm_vm import Lab
    from keeper.damm_state import decode_pool

    x, y = POOL_X, 95 * SOL
    inherited, root = damm_liquidity(*_ordered(x, y))
    passive = inherited // 100
    withdrawn = _inventory(inherited - passive, root)
    work = _supported(*_ordered(*withdrawn), root)
    m = Lab(quiet=True, claimed=True, accepted=100 * SOL)
    assert m.sp() == root and m.liq("passivePosition") == passive
    assert m.liq("workPosition") == work and m.liq("pool") == passive + work
    for role, owner in (("passiveNFTAccount", "mint"), ("workNFTAccount", "lp")):
        nft = _data(m.vm, m.k[role], TOKEN_2022)
        assert nft[32:64] == bytes(m.k[owner]) and _number(nft, 64) == 1

    def check_inventory():
        pool = decode_pool(m.k, _data(m.vm, m.k["pool"], CP, 1112), m.now)
        assert pool.quote_first == QUOTE_FIRST
        assert pool.liquidity == m.liq("workPosition") + passive
        for liquidity in (pool.liquidity, m.liq("workPosition"), passive):
            assert pool.inventory(liquidity) == _inventory(liquidity, pool.root)
        mint = _data(m.vm, m.k["x"], TOKEN, 82)
        assert mint[:36] == pack("<I", 1) + bytes(m.k["mint"])
        # Vault balances include fees. Each leg plus working dust and treasury
        # must reconcile to all X outside the buyer ATA and all original wSOL.
        assert m.bal("rx") + m.bal("working-x") + m.bal("asset") + m.bal("ux") == m.read("x", 36)
        assert m.bal("ry") + m.bal("working-y") == y
        return pool.spot

    assert m.read("x", 36) == SUPPLY and m.bal("ux") == BUYERS
    opening = check_inventory()
    assert opening == 1_055_555
    m.clock(300)
    m.publish(2 * UNIT, 2 * UNIT, UNIT)
    minted = SUPPLY * 300 // 108_000
    m.settle(minted)
    after_mint = check_inventory()
    assert after_mint < opening and m.bal("asset") == minted // 10
    m.clock(600)
    m.publish(UNIT, 2 * UNIT, 2 * UNIT)
    m.settle(-((SUPPLY + minted) * 300 // 432_000))
    assert check_inventory() > after_mint
    print("PASS 99/1 handover, X/wSOL inventory, mint and burn")


def _cancel():
    s = Sale(*_fixture())
    s.announce(2 * SOL, 4 * SOL, check_rollback=True)
    s.clock(END - DAY - 1)
    s.reclaim()
    assert not any(s.state()[256:312])
    print("PASS atomic Announce rollback, pre-open cancellation returns all X, authority stays with Lean")


def _refund(expired):
    s = Sale(*_fixture())
    s.announce(2 * SOL, 4 * SOL)
    s.clock(END - DAY)
    paid = 2 * SOL if expired else SOL
    receipt = s.contribute(paid)
    when = END + 2 * DAY if expired else END
    s.clock(when - 1)
    s.refund(receipt, error=7)
    s.reclaim(error=7)
    s.clock(when)
    s.finalize(paid, error=7)
    s.reclaim()
    s.refund(receipt)
    assert s.vm.get_balance(s.sale) == _number(s.state(), 312)
    assert s.state()[256:304] == pack("<6Q", paid, 0, 0, 0, paid, 0)
    print("PASS reclaim and full refund at", "deadline" if expired else "missed soft cap")


if __name__ == "__main__":
    print("Lean Split DAMM order", "wSOL/X" if QUOTE_FIRST else "X/wSOL")
    _success()
    _rent_replay()
    _overfunded()
    _cancel()
    _refund(expired=False)
    _refund(expired=True)
    _handover()

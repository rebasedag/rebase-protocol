"""Offline regression for a bound market.so / observer.so pair.

    python -B programs/treasury/tests/replacement_launch.py --bound

Use the public mainnet configuration and the pair in REBASE_VM_DIR.
Every sale and receipt starts empty. See docs/testing.md for venue fixtures.
"""
from dataclasses import astuple, dataclass
from functools import partial
from struct import pack
import os
import sys
import unittest
from unittest.mock import patch

from solders.system_program import create_account_with_seed

import damm_vm as lab
import lean_sale as lean
from lean_sale import DAY, END, SOL, SUPPLY, UNIT, Instruction, Pubkey, _ro, _rw, _sign
from price_continuity import due, releases
from programs.treasury.tests.lp_fees import check_claim, instructions


INSTANT = Pubkey.from_string("5QF8ShqABQuYEyA1WESXtKYKVmvAVTD1cBgQtJAUbyDq")
INSTANT_SHA = "7932bffd0748c69e1a39a0348690b999986f8455687b3d9998437777e7720792"
INSTANT_FILE = os.environ.get("REBASE_INSTANT_ELF", "lean_sale_instant_damm.so")
SPLIT, SPLIT_SHA = lean.LEAN, lean.LEAN_SHA
OPEN = END - DAY
SOFT, HARD, LIMIT = 25 * SOL, 45 * SOL, 5 * SOL
FIRST_COME, PRO_RATA = 1, 0


@dataclass(frozen=True)
class Case:
    program: Pubkey
    notice: int
    mode: int
    buyers: int
    bids: tuple[int, ...]


# Cross the hard cap with the same 2 SOL order in both modes. First-come
# credits just the remaining 1 SOL. Pro rata collects 50 and returns 5.
CROSS_CAP = (LIMIT,) * 8 + (4 * SOL, 2 * SOL)
OVERFUNDED = CROSS_CAP + (4 * SOL,)
CASES = {
    "instant-immediate-first-soft": Case(INSTANT, 0, FIRST_COME, 15_000 * UNIT, (LIMIT,) * 5),
    "instant-immediate-first-hard": Case(INSTANT, 0, FIRST_COME, 15_000 * UNIT, CROSS_CAP),
    "instant-immediate-pro-rata": Case(INSTANT, 0, PRO_RATA, 15_000 * UNIT, OVERFUNDED),
    "instant-scheduled-first": Case(INSTANT, DAY, FIRST_COME, 60_000 * UNIT, (LIMIT,) * 6 + (SOL + 1,)),
    "instant-scheduled-pro-rata": Case(INSTANT, DAY, PRO_RATA, 10_000 * UNIT, OVERFUNDED),
    "split-scheduled-first": Case(SPLIT, DAY, FIRST_COME, 15_000 * UNIT, CROSS_CAP),
    "split-scheduled-pro-rata": Case(SPLIT, DAY, PRO_RATA, 52_630 * UNIT, OVERFUNDED),
}


def announce(s, notice, mode, *, error=None):
    """Sale.announce is specific to uncapped pro rata Split with one day's notice."""
    s.clock(OPEN - notice)
    # Instant interprets zero as "open now" and the second field as a duration.
    start, end = (OPEN, END) if notice else (0, DAY)
    terms = bytearray(312)
    terms[:46] = pack("<BB5Q4B", 0, s.auth_bump, start, end, SOFT, HARD, 9500, 1, 0, 4, s.bump)
    terms[46:82] = pack("<BQBQBQBQ", 1, s.buyers, 2, s.pool_x, 3, 0, 4, 0)
    terms[100:168] = bytes(s.router) + s.digest + b"mint"
    terms[196:198] = bytes([mode, 1])
    terms[198:240] = lean.FEE_LAYOUT.pack(*astuple(s.fees))
    terms[240:272] = bytes(s.recipient)
    terms[304:] = pack("<Q", LIMIT)
    s.announcement = Instruction(lean.LEAN, bytes(terms), [
        _sign(s.sale), _sign(s.payer), _rw(s.source), _rw(s.vault), _ro(s.x),
        _ro(s.auth), _ro(lean.TOKEN), _ro(s.payer), _ro(s.router), _ro(s.program_data)])
    assert s.vm.get_account(s.sale) is None and s.vm.get_account(s.vault) is None
    lean._send(s.vm, "Announce", [s.launcher, s.record], [
        lean._create(s.vm, s.payer, s.sale, 744, lean.LEAN),
        lean._ata(s.payer, s.auth, s.x),
        Instruction(lean.TOKEN, bytes([6, 0, 1]) + bytes(s.auth), [_rw(s.x), _sign(s.payer)]),
        s.announcement], error=error)
    if error is not None:
        assert s.vm.get_account(s.sale) is None and s.vm.get_account(s.vault) is None
        s.check_mint(s.payer)
        assert lean._amount(s.vm, s.source) == SUPPLY
        return
    state = s.state()
    assert state[176:248] == pack("<9Q", OPEN - notice, OPEN, END, END + 2 * DAY,
                                  SOFT, HARD, s.buyers, s.pool_x, 0)
    # Lean stores the low and high halves of the wallet limit in allocation padding.
    assert state[356:360] + state[372:376] == pack("<Q", LIMIT)
    assert state[472:568] == bytes(s.router) + s.digest + bytes(s.recipient)
    assert state[600:708] == terms[196:304]
    assert lean._amount(s.vm, s.source) == 0 and lean._amount(s.vm, s.vault) == SUPPLY
    s.check_mint(s.auth)


def contribute(s, buyer, amount, *, credit=None, error=None):
    """One seeded receipt per wallet. The launcher pays tx fees to isolate buyer debits."""
    vm, user = s.vm, buyer.pubkey()
    seed = "".join(chr(48 + (b & 63)) for b in bytes(s.sale))
    receipt = Pubkey.create_with_seed(user, seed, lean.LEAN)
    prior = vm.get_account(receipt)
    before, escrow, balance = s.state(), vm.get_balance(s.sale), vm.get_balance(user)
    instructions = []
    rent = 0
    if prior is None:
        rent = vm.minimum_balance_for_rent_exemption(80)
        instructions.append(create_account_with_seed(dict(
            from_pubkey=user, to_pubkey=receipt, base=user, seed=seed, lamports=rent,
            space=80, owner=lean.LEAN)))
    instructions.append(Instruction(lean.LEAN, pack("<BQ", 2, amount), [
        _rw(s.sale), _rw(receipt), _sign(user), _ro(lean.SYSTEM)]))
    lean._send(vm, "Contribute", [s.launcher, buyer], instructions, error=error)
    if error is not None:
        assert s.state() == before and vm.get_account(receipt) == prior
        assert vm.get_balance(s.sale) == escrow and vm.get_balance(user) == balance
        return
    paid = amount if credit is None else credit
    total = (lean._number(prior.data, 72) if prior else 0) + paid
    assert lean._data(vm, receipt, lean.LEAN, 80) == (
        b"LLRCPT01" + bytes(s.sale) + bytes(user) + pack("<Q", total))
    assert vm.get_balance(user) == balance - rent - paid
    assert vm.get_balance(s.sale) == escrow + paid
    s.claimers[receipt] = buyer


def launch(case, vm, router, mint, *, accepted, contributors, buyer, fees):
    if case.program == INSTANT:
        # Sale checks the installed ProgramData again before issuing any X.
        lean._install(vm, INSTANT, INSTANT_FILE, INSTANT_SHA)
    s = lean.Sale(vm, router, mint, contributors=contributors, fees=fees)
    announce(s, case.notice, case.mode)
    first = lean._fund(vm, 10 * SOL)
    if case.notice:
        s.clock(OPEN - 1)
        contribute(s, first, SOL, error=7)
    s.clock(OPEN)
    contribute(s, first, 4 * SOL)
    contribute(s, first, SOL + 1, error=23)
    contribute(s, first, SOL)
    assert case.bids[0] == LIMIT
    credits = [LIMIT]
    for bid in case.bids[1:]:
        paid = min(bid, HARD - sum(credits)) if case.mode == FIRST_COME else bid
        contribute(s, lean._fund(vm, 10 * SOL), bid, credit=paid)
        credits.append(paid)
    raised = sum(credits)
    assert s.state()[256:272] == pack("<QQ", raised, len(credits))
    if case.mode == FIRST_COME and raised == HARD:
        contribute(s, lean._fund(vm, 10 * SOL), SOL, error=21)
    s.clock(END - 1)
    s.finalize(accepted, error=7)
    s.clock(END)
    s.prepare_rent(accepted)
    s.finalize(accepted)
    for receipt in list(s.claimers):
        s.claim(receipt, buyer=buyer)
    # Per-receipt floors can leave X dust in escrow even after every claim.
    claimed = sum(c * contributors // raised for c in credits)
    refunded = sum(c * (raised - accepted) // raised for c in credits)
    assert s.state()[256:312] == pack("<7Q", raised, 0, accepted, END, refunded, claimed, 0)
    assert lean._amount(vm, s.vault) == contributors - claimed
    assert vm.get_balance(s.sale) == lean._number(s.state(), 312) + raised - accepted - refunded
    return s.sale


def exercise(m):
    """Deposit, trade through the fee schedule, publish real observations and rebase."""
    user = m.keys["user"]
    fee_before = m.vm.get_balance(lab.FEE)
    m.call(10, "user+ farm+ stake+ fee+ system", lab.u(SOL) + lab.u(500, 2))
    assert m.read("farm", 1) == m.read("stake", 1) == 950_000_000
    assert m.vm.get_balance(lab.FEE) - fee_before == 50_000_000
    for second, percent in ((0, 50), (59, 50), (60, 44), (479, 8), (480, 2)):
        m.clock(second)
        pool = m.pool()
        assert pool.fees.collect == pool.fees.dynamic == 1
        assert pool.fee_numerator == percent * 10**7 + pool.variable_fee
        m.trade(SOL // 2)
        assert m.pool().variable_fee > 0
        m.trade(10 * UNIT, sell=True)
    assert m.read("pool", 488, 32) == 0 < m.read("pool", 520, 32)

    root, price = m.sp(), m.price()
    m.observe(first=True)
    release = releases(m)
    assert release.lean_program == m.vm.get_account(m.k["launch"]).owner
    for minute in range(1, 18):
        m.clock(480 + minute * 60)
        if minute == 1:
            # The observer ProgramData must come from a prior slot.
            assert due(m, release) == ["observe"]
        m.observe()
        if minute == 15:
            assert m.read("price", 0) == m.now and m.read("price", 8) == price
            assert "reprice" in due(m, release)
            m.settle(0)  # First publication has no preceding observed interval.
            assert m.sp() == root
    assert m.read("price", 0) == m.now and m.read("price", 8) == price
    assert "reprice" in due(m, release)
    issued = 5_200 * UNIT * (m.now - END) // DAY
    minted = (SUPPLY + issued) * 120 // 21_600_000
    m.settle(minted)
    assert m.read("farm", 33) == issued and m.sp() < root
    assert m.bal("asset") == minted // 10 > 0
    before, tokens = m.vm.get_balance(user), m.bal("ux")
    m.exit()
    assert m.vm.get_balance(user) - before == 950_000_000
    assert m.read("farm", 1) == m.read("stake", 1) == 0
    reward = m.bal("ux") - tokens
    assert 0 < reward == m.read("farm", 65) <= issued
    assert m.read("x", 36) == SUPPLY + minted + reward
    assert m.read("farm", 49) == SUPPLY + minted + issued
    assert "reprice" not in due(m, release)


def run(case):
    accepted = min(sum(case.bids), HARD)
    digest = INSTANT_SHA if case.program == INSTANT else SPLIT_SHA

    def before_adoption(m):
        assert m.counts == {6: 1} and not any(m.vm.get_account(m.k["farm"]).data)
        record = lean._data(m.vm, m.k["launch"], case.program, 744)
        assert record[11] == 2 and record[600:602] == bytes([case.mode, 1])
        assert record[16:48] == bytes(m.k["x"]) and record[320:352] == bytes(m.k["pool"])
        creator = lean.pda(case.program, b"auth", m.k["launch"])
        pool = lean._data(m.vm, m.k["pool"], lean.CP, 1112)
        assert pool[648:680] == bytes(creator)
        assert record[712:744] == bytes(m.k["passive"])
        assert m.bal("rx") == SUPPLY - case.buyers and m.bal("ry") == accepted * 95 // 100

    # Lab imports lean_sale inside its constructor. Scope its program selection
    # and launch entry point to this VM, including Lab's post-Finalize decoder.
    with patch.multiple(lean, LEAN=case.program, LEAN_SHA=digest, launch=partial(launch, case)):
        m = lab.Lab(quiet=True, accepted=accepted, contributors=case.buyers,
                    fees=lean.LEAN_FEES, pre_adopt=before_adoption)
    assert m.counts == {6: 1, 3: 1} and m.liq("workPosition") > 0
    for prefix, nft, holder in (("passive", "passive", "mint"), ("work", "position", "lp")):
        position = lean._data(m.vm, m.k[prefix + "Position"], lean.CP, 408)
        receipt = lean._data(m.vm, m.k[prefix + "NFTAccount"], lean.TOKEN_2022)
        assert position[8:72] == bytes(m.k["pool"]) + bytes(m.k[nft])
        assert receipt[:72] == bytes(m.k[nft]) + bytes(m.k[holder]) + lab.u(1)
    exercise(m)
    assert sum(m.bal(r) for r in ("ux", "rx", "working-x", "asset")) + case.buyers == m.read("x", 36)
    # Tag 7 authenticates the same original NFT as adoption, on both launchers.
    m.trade(SOL // 2)
    check_claim(m, instructions(m))


class ReplacementLaunch(unittest.TestCase):
    def test_launch(self):
        for name, case in CASES.items():
            with self.subTest(case=name):
                run(case)
                print("PASS", name, flush=True)

    def test_split_requires_notice(self):
        s = lean.Sale(*lean._fixture(), contributors=15_000 * UNIT, fees=lean.LEAN_FEES)
        announce(s, 0, FIRST_COME, error=3)


if __name__ == "__main__":
    if not __debug__ or sys.argv[1:] != ["--bound"]:
        raise SystemExit("Use --bound with Python assertions enabled and X first")
    unittest.main(argv=[sys.argv[0]])

"""Live DAMM fees, legacy announcement validation and tag 2 guards. Offline only."""

from dataclasses import replace
from fractions import Fraction
from math import ceil
from struct import pack, pack_into
import unittest

from . import correction, damm
from .accounts import Bank
from .damm_state import FeeTerms, Pool, decode_pool, min_receive, swap_output, swap_quote
from .protocol import CP, LEAN, Refused
from .test_damm import (DammFixture, INITIAL_L, LAST, NOW, OPENED, Q, SLOT, START,
                        UNIT, address, feed, history, pool_data, sale_data, wide)


# Lean form's dynamicFeeTerms(20_000_000) for a 50% -> 2% eight-minute launch.
FORM = FeeTerms(1, 1, 8, 500_000_000, 60, 60_000_000, 10, 120, 5000, 14_460_000, 1913)
FIXED = FeeTerms(0, 0, 0, 20_000_000, 0, 0, 0, 0, 0, 0, 0)
VENUE_ONLY = (
    replace(FIXED, cliff=10_000, announcement=False),
    replace(FIXED, cliff=150_000_000, announcement=False),
    replace(FORM, cliff=650_000_000, period=12_000, control=1 << 24,
            max_volatility=1 << 24, announcement=False),
)


def launch_bytes(keys, market_hash, terms=FORM, opened=OPENED):
    raw = bytearray(sale_data(keys, market_hash, opened=opened))
    pack_into("<BBHQQQ", raw, 602, terms.collect, terms.dynamic, terms.periods, terms.cliff,
              terms.period, terms.reduction)
    pack_into("<HHHII", raw, 630, terms.filter_period, terms.decay, terms.dyn_reduction,
              terms.max_volatility, terms.control)
    return bytes(raw)


def pool_bytes(keys, terms=FORM, vol=0, activation=OPENED, **kwargs):
    raw = bytearray(pool_data(keys, activation=activation, **kwargs))
    pack_into("<Q", raw, 8, terms.cliff)
    pack_into("<HQQ", raw, 22, terms.periods, terms.period, terms.reduction)
    raw[484] = terms.collect
    if terms.dynamic:
        raw[56] = 1
        pack_into("<IIHHHHQ", raw, 64, terms.max_volatility, terms.control, 1, terms.filter_period,
                  terms.decay, terms.dyn_reduction, activation)
        raw[88:104] = wide(1_844_674_407_370_955)
        raw[104:120] = raw[456:472]
        raw[120:136] = wide(vol)
    return bytes(raw)


class FeeTests(unittest.TestCase):
    def setUp(self):
        self.k = damm.addresses(*(address() for _ in range(6)))

    def test_schedule_boundaries_and_stored_accumulator_after_decay(self):
        for vol, variable in ((0, 0), (1, 1), (14_460_000, 3_999_923)):
            data = pool_bytes(self.k, vol=vol)
            for age, base in ((0, 500), (59, 500), (60, 440), (119, 440), (120, 380),
                              (479, 80), (480, 20), (86_400, 20)):
                with self.subTest(age=age, vol=vol):
                    pool = decode_pool(self.k, data, OPENED + age)
                    self.assertEqual(pool.fees, FORM)
                    self.assertEqual(pool.fee_numerator, base * UNIT + variable)
        terms = replace(FORM, control=0xffffff)
        self.assertEqual(decode_pool(self.k, pool_bytes(self.k, terms, terms.max_volatility),
                                     NOW).fee_numerator, 990_000_000)

    def test_fixed_linear_and_dynamic_are_independent(self):
        # A non-divisible reduction stops at the stored ending rate.
        for terms in (FIXED, replace(FIXED, cliff=100_000), replace(FIXED, cliff=100_000_000),
                      replace(FORM, periods=0, period=0, reduction=0, cliff=2_500_000),
                      replace(FIXED, cliff=500_000_000, periods=1440, period=60, reduction=333_333)):
            pool = decode_pool(self.k, pool_bytes(self.k, terms), OPENED + 86_401)
            self.assertEqual(pool.fee_numerator, terms.cliff - terms.reduction * terms.periods)

    def test_reject_invalid_terms_and_pool_modes(self):
        for change in (dict(collect=2), dict(dynamic=2), dict(periods=0), dict(period=0),
                       dict(reduction=0), dict(period=10_801), dict(reduction=62_500_000),
                       dict(reduction=1), dict(cliff=500_000_001), dict(dynamic=0),
                       dict(decay=10), dict(dyn_reduction=10_000), dict(control=1 << 24),
                       dict(max_volatility=1 << 24)):
            with self.subTest(change=change), self.assertRaises(Refused):
                replace(FORM, **change)
        for offset in (16, 17, 40, 54, 57, 72, 88, 103, 486):
            raw = bytearray(pool_bytes(self.k))
            raw[offset] ^= 1
            with self.subTest(offset=offset), self.assertRaises(Refused):
                decode_pool(self.k, raw, NOW)
        for data in (pool_bytes(self.k, quote_first=True),
                     pool_bytes(self.k, vol=FORM.max_volatility + 1)):
            with self.assertRaises(Refused):
                decode_pool(self.k, data, NOW)

    def test_single_ceiling_including_subunit_fees_and_large_products(self):
        for terms in (FORM, FIXED):
            pool = decode_pool(self.k, pool_bytes(self.k, terms), NOW)
            for amount, price in ((1, UNIT), (51, 3_123_991), (10_000_001, 31_666), (Q-1, Q-1)):
                for sale in (True, False):
                    rate = Fraction(price, UNIT) if sale else Fraction(UNIT, price)
                    self.assertEqual(min_receive(pool, sale, amount, price),
                                     ceil(amount * rate * Fraction(99, 100) * Fraction(98, 100)))

    def test_sol_fee_applies_once_before_a_buy_or_after_a_sale(self):
        both = decode_pool(self.k, pool_bytes(self.k, FIXED, root=2*Q), NOW)
        sol = decode_pool(self.k, pool_bytes(self.k, replace(FIXED, collect=1), root=2*Q), NOW)
        for amount in (1, 51, 20_000_001):
            self.assertEqual(swap_quote(sol, True, amount), swap_quote(both, True, amount))
            root = 2*Q + ((amount * 98 // 100) << 128) // INITIAL_L
            expected = INITIAL_L * (root - 2*Q) // (root * 2*Q)
            self.assertEqual(swap_quote(sol, False, amount), (root, expected))
        self.assertNotEqual(swap_output(sol, False, amount), swap_output(both, False, amount))

    def test_burn_floor_before_and_after_deposit_in_both_orders(self):
        # One second at 10% drawdown burns one unit. With 2,161 X the
        # pre-check passes at equality but 540 Y supports only 2,159 X.
        supply = 2_160_000
        intervals = [(NOW-1, NOW, 90, 100, 100, 100)]
        self.assertEqual(correction.amounts(intervals, supply, 9), (0, 0, 1))
        for reverse, root in ((False, Q//2), (True, 2*Q)):
            for x, expected in ((2160, "burn_floor"), (2161, "post_deposit_floor"), (2165, "burn")):
                work = x * Q//2 + 10**15
                pool = Pool(work + work//99, root, 0, reverse, fees=FIXED)
                self.assertEqual(pool.inventory(work), (x, x//4))
                result = correction.projection(pool, work, supply, damm.Tick(LAST, 100, 9, 0, 0),
                                               intervals, history(NOW-1, 90), NOW-1, 100)
                self.assertEqual(result["status"], expected)

    def test_projected_spot_must_remain_readable(self):
        work = 90_000_000 * Q
        intervals = [(NOW-30, NOW, 100, 100, 1, 1)]
        for reverse, root in ((False, (Q+999)//1000), (True, 1000*Q)):
            pool = Pool(work + work//99, root, 0, reverse, fees=FIXED)
            self.assertEqual(pool.spot, 1)
            result = correction.projection(pool, work, START, damm.Tick(LAST, 1, 9, 0, 0),
                                           intervals, history(NOW-30, 100), NOW-30, 100)
            self.assertEqual(result, {"status": "projected_price_guard"})


class FeeBankTests(DammFixture):
    def install(self, terms=FORM, vol=0, opened=OPENED):
        self.put("launch", LEAN, launch_bytes(self.k, self.release.code["market"], terms, opened))
        self.put("pool", CP, pool_bytes(self.k, terms, vol, opened, root=2*Q))
        return Bank(self.release, self.k, SLOT, self.rows)

    def test_launch_binding_during_schedule_and_decimal_dust(self):
        bank = self.install(vol=14_460_000, opened=LAST)
        self.assertEqual(bank.snapshot()[2], ["observe", "buy", "reprice"])
        self.assertEqual(bank.monitor["baseFeeNumerator"], 380_000_000)
        self.assertEqual(bank.monitor["dynamicFeeNumerator"], 3_999_923)
        self.assertEqual(bank.monitor["swapFeeNumerator"], 383_999_923)
        self.assertEqual(bank.monitor["buyInputLamports"], UNIT)
        self.assertEqual(bank.monitor["settlement"]["status"], "burn")
        self.assertGreater(bank.monitor["settlement"]["correctionInput"], 0)

    def test_venue_fee_changes_apply_during_warmup_and_activation(self):
        self.put("price", self.k["observer"], bytes(520))
        self.put("observations", self.k["observer"], b"DAMMOBS1" +
                 pack("<QQQB", NOW-30, 4*UNIT, NOW-30, 0) + bytes(270))
        for change in (dict(collect=0), dict(cliff=499_999_999), dict(period=61),
                       dict(reduction=59_999_999), dict(control=1912), dict(max_volatility=14_459_999),
                       dict(filter_period=9), dict(decay=121), dict(dyn_reduction=4999)):
            bank = self.install()
            terms = replace(FORM, **change)
            self.put("pool", CP, pool_bytes(self.k, terms, activation=NOW-60, root=2*Q))
            with self.subTest(change=change):
                self.assertEqual(bank.snapshot("observe")[2], ["observe"])
                self.assertEqual(bank.snapshot(activation=True)[2], ["observe"])
                self.assertEqual(bank.monitor["baseFeeNumerator"], terms.base_at(60))
                self.assertEqual(bank.monitor["collectFeeMode"], terms.collect)

    def test_synthetic_venue_fees_outside_lean_announcement_limits(self):
        for terms in VENUE_ONLY:
            with self.subTest(terms=terms), self.assertRaises(Refused):
                replace(terms, announcement=True)
            self.put("pool", CP, pool_bytes(self.k, terms, activation=NOW-24_000, root=2*Q))
            bank = Bank(self.release, self.k, SLOT, self.rows)
            self.assertIn("observe", bank.snapshot(activation=True)[2])
            self.assertEqual(bank.monitor["swapFeeNumerator"], terms.base_at(24_000))
        for change in (dict(cliff=990_000_001), dict(reduction=62_500_001)):
            with self.assertRaises(Refused):
                replace(FORM, announcement=False, **change)

    def test_mint_veto_keeps_tag_two_eligible_and_never_reduces_target(self):
        price = 5 * UNIT
        self.put("price", self.k["observer"], feed((NOW-30, price, price, price, price)))
        for head, previous, status in ((4_500_000, 4_500_000, "mint_price_guard"),
                                       (4_500_001, 4_500_000, "mint"), (4_500_000, 4_500_001, "mint")):
            raw = bytearray(history(NOW-30, price))
            pack_into("<Q", raw, 16, head)
            pack_into("<Q", raw, 33, previous)
            self.put("observations", self.k["observer"], raw)
            bank = self.install(vol=14_460_000)
            self.assertIn("reprice", bank.snapshot()[2])
            result = bank.monitor["settlement"]
            self.assertEqual(result["status"], status)
            if status == "mint":
                self.assertEqual((result["depositX"], result["treasuryX"]), (124_999, 13_889))
                self.assertGreater(result["correctionOutput"], 0)
            else:
                self.assertEqual(result, {"status": status})

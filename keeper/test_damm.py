"""V5 wire, account, timing and CLI tests. No external programs or RPC required."""

import base64
import json
import unittest
from dataclasses import replace
from fractions import Fraction
from pathlib import Path
from struct import pack, pack_into
from unittest.mock import call, patch

from solders.account import Account
from solders.hash import Hash
from solders.pubkey import Pubkey
from solders.transaction import Transaction

from . import damm, live
from .accounts import SYSVAR, Bank
from .damm_state import (HIGH, LOW, POOL_TAG, POSITION_TAG, Q, START, UNIT, FeeTerms, Pool, buy_amount,
                         decode_pool, economic_supply, executable, observation_due, sale_amount, swap_output)
from .launch import decode_sale
from .protocol import (ATA, CP, LEAN, LEAN_BUILDS, LEAN_INSTANT, LOADER, SYSTEM, TOKEN, TOKEN_2022, V5, Refused,
                       Release, Snapshot, damm_pool, digest, pda)
from .test_keeper import NOW, SLOT, RpcFixture, address
from .test_live import feed

LAST = NOW - 120
OPENED = NOW - 3600
CLAIMS_X = 10_000 * UNIT
LP_X = 90_000 * UNIT
# Independent dammLiquidity(90_000e6, floor(used * .95)) vectors.
USED = 3_000_000_001
OPENING = 3_282_622_168_249_381_222
INITIAL_L = 295_435_995_154_685_196_841_616_219_392
# Same accepted quote with dammLiquidity(poolQuote, poolX), in native A/B order.
QUOTE_OPENING = 103_661_752_550_221_359_784
QUOTE_L = 295_435_995_154_685_196_840_416_219_386
LEGACY_FEES = FeeTerms(0, 0, 0, 3_000_000, 0, 0, 0, 0, 0, 0, 0)


def legacy_pool(liquidity, root, quote_first=False):
    return Pool(liquidity, root, 0, quote_first, fees=LEGACY_FEES)


def tick(last=LAST, remainder=9, dust=(0, 0)):
    return pack("<BQQBQQ", 5, last, UNIT, remainder, *dust)


def history(at, price):
    return b"DAMMOBS1" + pack("<QQQB", at, price, at - 900, 30) + pack("<QB", price, 30)*30


def wide(n):
    return n.to_bytes(16, "little")


def sale_data(keys, market_hash, used=USED, opened=OPENED, *, claims_x=CLAIMS_X, pool_x=LP_X, claimed=10):
    raw = bytearray(744)
    auth, bump = Pubkey.find_program_address([b"auth", bytes(keys["launch"])], keys["lean"])
    raw[:16] = b"LLAUNCH1" + bytes([bump, 0, 3, 2, 6, 9, 0, 0])
    raw[16:48] = bytes(keys["x"])
    raw[48:80] = bytes(pda(ATA, auth, TOKEN, keys["x"]))
    raw[112:176] = bytes(address()) * 2
    pack_into("<6Q", raw, 176, opened-200_000, opened-100_000, opened-1, opened+172_799,
              used // 2, used)
    pack_into("<12Q", raw, 224, claims_x, pool_x, 0, 15_768_000,
              used+124, 5, used, opened, 1, claimed, 0, 10_000_000)
    raw[320:352] = bytes(keys["pool"])
    part = claims_x // 10
    pack_into("<B7xQB7xQB7xQ", raw, 352, 2, pool_x, 1, claims_x - part, 1, part)
    pack_into("<I", raw, 356, 30_000_000)
    dest, bump = Pubkey.find_program_address([b"mint"], keys["market"])
    pack_into("<QQBBBB", raw, 448, 9500, 0, 1, 0, 4, bump)
    raw[472:572] = bytes(keys["market"]) + bytes.fromhex(market_hash) + bytes(dest) + b"mint"
    raw[601] = 1
    pack_into("<Q", raw, 606, 3_000_000)
    raw[644:676] = bytes(dest)
    raw[712:744] = bytes(keys["passive"])
    return bytes(raw)


def pool_data(keys, root=Q, liquidity=INITIAL_L, opening=OPENING, activation=OPENED, *, quote_first=False):
    raw = bytearray(1112)
    raw[:16] = POOL_TAG + pack("<Q", 3_000_000)
    raw[152:168] = wide(opening)
    roles = ("y", "x", "ry", "rx") if quote_first else ("x", "y", "rx", "ry")
    raw[168:296] = b"".join(bytes(keys[n]) for n in roles)
    raw[360:376] = wide(liquidity)
    raw[424:472] = wide(LOW) + wide(HIGH) + wide(root)
    pack_into("<QB", raw, 472, activation, 1)
    raw[485:487] = b"\1\1"
    if "launch" in keys:
        raw[648:680] = bytes(pda(keys["lean"], b"auth", keys["launch"]))
    # Pool counters always use native A/B order. Independent of the keeper decoder.
    a = liquidity * (HIGH - root) // (HIGH * root)
    b = liquidity * (root - LOW) // (1 << 128)
    raw[680:697] = pack("<QQB", a, b, 1)
    return bytes(raw)


class DammTests(unittest.TestCase):
    def setUp(self):
        market = pda(SYSTEM, b"bungeefi-treasury-lab")
        observer = Pubkey.from_bytes(bytes([77])*32)
        k = self.k = damm.addresses(market, observer, Pubkey.from_bytes(bytes([73])*32), address(),
                                    address(), Pubkey.from_bytes(bytes([72])*32))
        self.hash = Hash.new_unique()
        self.accounts = {
            k["tick"]: Account(1, tick(dust=(2**63, Q-1)), market),
            k["price"]: Account(1, feed((NOW-30, UNIT, UNIT, UNIT, UNIT)), observer),
            k["observations"]: Account(1, history(NOW-30, UNIT), observer),
            k["pool"]: Account(1, pool_data(k), CP),
        }

    def test_launcher_pins_and_synthetic_instant_handover(self):
        self.assertEqual({str(k): v for k, v in LEAN_BUILDS.items()}, {
            "9NEgTJH6AD3deyLiWstiSPJ81whV5FArjpXXmkV83fbs":
                (68_152, "2e1c6ebdf14be80d924cc9d1a64f765898ba0b77d45dd5bee89496a3b53661ab"),
            "5QF8ShqABQuYEyA1WESXtKYKVmvAVTD1cBgQtJAUbyDq":
                (69_032, "7932bffd0748c69e1a39a0348690b999986f8455687b3d9998437777e7720792"),
        })
        # Only the build inputs are real. The sale and its NFT are disposable.
        config = Path(__file__).resolve().parents[1] / "config"
        build = json.loads((config / "build.json").read_bytes())
        accounts = json.loads((config / "accounts.json").read_bytes())
        market_hash = build["elf_sha256"]["market"]
        ids = build["bindings"]
        key = Pubkey.from_string
        keys = damm.addresses(key(ids["ROUTER"]), key(ids["OBSERVER"]), key(ids["X"]),
                              address(), address(), address(), lean_program=LEAN_INSTANT)
        self.assertEqual(str(keys["pool"]), ids["POOL"])
        self.assertEqual(str(keys["mint"]), accounts["authority_and_lp_recipient"])
        receipt = bytearray(sale_data(keys, market_hash))
        receipt[600] = 1
        creator = decode_sale(keys, bytes(receipt), market_hash)
        self.assertEqual(creator, pda(LEAN_INSTANT, b"auth", keys["launch"]))
        self.assertEqual(receipt[48:80], bytes(pda(ATA, creator, TOKEN, keys["x"])))
        receipt[11] = 1
        with self.assertRaisesRegex(Refused, "finalized"):
            decode_sale(keys, bytes(receipt), market_hash)

    def test_canonical_bindings_and_tick(self):
        k = self.k
        for role, value in {
            "pool": "EMDSPx3WALfgErBSBHTM3jvX6kGRgcvHx2whrC79zWUp",
            "pool_authority": "HLnpSz9h2S4hiLQ43rnSD9XkcUThA7B8hQMKmDaiTLcC",
            "event": "3rmHSu74h1ZcmAisVcWerTCiRDQbUrBKmcwptYGjHfet",
            "rx": "AuuJH9ffVVd33DnTVq57vnfSVPtErsw1gwaQwCoaLQGq",
            "ry": "BJwHb4pb5N1RbNv29cbZB9bxaGANmW7cKym7Es8942Nu",
            "workPosition": "9SaoAwpLymYsJSYjHmqUCfZPEy68eyVgiHpFB9sZw4Um",
            "workNFTAccount": "2dFQNz7U4TUwgUDRu1r5mT9LYg88Mba3oYMTWj4eC7CW",
            "passiveNFTAccount": "Cnx2dxwr1PJMm9LBXKv9XbB7z6XwuiHAYT8d5NxBg43U",
        }.items():
            self.assertEqual(str(k[role]), value)
        self.assertEqual(damm.read_tick(k, self.accounts, NOW),
                         damm.Tick(LAST, UNIT, 9, 2**63, Q-1))
        self.assertEqual(damm.TICK.size, 34)
        self.assertEqual(k["passivePosition"], pda(CP, b"position", k["passive"]))
        self.assertNotEqual(k["passiveNFTAccount"], pda(CP, b"position_nft_account", k["passive"]))
        static = damm.addresses(k["market"], k["observer"], k["x"], k["payer"])
        self.assertEqual(k.keys() - static.keys(), {"launch", "passive", "passivePosition", "passiveNFTAccount"})
        with self.assertRaisesRegex(Refused, "launch"):
            damm.reprice_instruction(static, self.accounts, NOW)
        self.assertFalse({"orao", "orao_data", "orao_network", "orao_treasury", "request"} & k.keys())
        self.assertEqual(set(damm.ABI), {"observe", "reprice", "sale", "buy"})
        with self.assertRaises(Refused):
            live.read_tick(k, self.accounts, NOW)
        for bad in (tick()[:-1], tick()+b"\0", b"\4"+tick()[1:], tick()+bytes(40),
                    tick(last=0), tick(last=NOW+1), tick(remainder=10)):
            with patch.dict(self.accounts, {k["tick"]: Account(1, bad, k["market"])}), self.assertRaises(Refused):
                damm.read_tick(k, self.accounts, NOW)

    def test_chain_clock_boundary_and_accrual_cap(self):
        k = self.k
        for now in (LAST, NOW-1, NOW, NOW+1):
            self.assertEqual(damm.eligible_at(k, self.accounts, now), NOW)
        with self.assertRaisesRegex(Refused, "too early"):
            damm.reprice_instruction(k, self.accounts, NOW-1)
        other = dict(k, payer=address())
        damm.reprice_instruction(other, self.accounts, NOW)
        rows = [(NOW-30*i, UNIT, UNIT, UNIT, UNIT) for i in range(1, 13)]
        self.accounts[k["price"]] = Account(1, feed(*rows), k["observer"])
        for elapsed in (120, 299, 300, 301, 900):
            self.accounts[k["tick"]] = Account(1, tick(last=NOW-elapsed), k["market"])
            intervals = damm.settlement_intervals(k, self.accounts, NOW)
            self.assertEqual((intervals[0][0], intervals[-1][1]), (NOW-min(300, elapsed), NOW))
        self.accounts[k["tick"]] = Account(1, tick(last=Q-120), k["market"])
        with self.assertRaisesRegex(Refused, "overflow"):
            damm.eligible_at(k, self.accounts, Q-1)

    def check_wire(self, action, tag, roles, writable):
        k = self.k
        args = k, self.accounts, NOW, self.hash
        wire = damm.unsigned(*args, action=action)
        tx = damm.verify_unsigned(wire, *args, action=action)
        self.assertEqual([bytes(s) for s in tx.signatures], [bytes(64)])
        msg = tx.message
        self.assertEqual(msg.signer_keys(), [k["payer"]])
        budget, ix = msg.instructions
        self.assertEqual(budget.data, pack("<BI", 2, 1_400_000 if tag == 2 else 600_000))
        self.assertEqual(ix.data, bytes([tag]))
        self.assertEqual(msg.account_keys[ix.program_id_index], k["observer" if action == "observe" else "market"])
        self.assertEqual([msg.account_keys[i] for i in ix.accounts], [k[n] for n in roles.split()])
        cutoff = len(msg.account_keys) - msg.header.num_readonly_unsigned_accounts
        self.assertEqual({j for j, i in enumerate(ix.accounts) if i < cutoff}, writable)
        for role in ("launch", "passive", "passivePosition", "passiveNFTAccount"):
            self.assertNotIn(k[role], msg.account_keys)
        for bad in (wire[:-1], wire + b"\0", wire[:1] + b"\1" + wire[2:]):
            with self.assertRaises(Refused):
                damm.verify_unsigned(bad, *args, action=action)

    def test_order_flags_and_one_byte_tags(self):
        self.check_wire("observe", 0, "payer price observations pool system", {0, 1, 2})
        self.check_wire("reprice", 2, "tick price lp working-x working-y pool rx ry pool_authority "
                        "event x y token cp workPosition workNFTAccount mint asset book observations farm",
                        {0, 3, 4, 5, 6, 7, 10, 14, 17, 18, 20})
        roles = "book price treasury asset proceeds pool rx ry pool_authority event x y token cp"
        self.check_wire("sale", 0, roles, {0, 3, 4, 5, 6, 7, 10})
        self.accounts[self.k["price"]] = Account(
            1, feed((NOW-30, UNIT, 1_250_000, 1_250_000, 1_250_000)), self.k["observer"])
        self.check_wire("buy", 1, roles + " farm", {0, 3, 4, 5, 6, 7, 10, 14})

    def test_reject_mixed_roles_and_mutations(self):
        for role in ("cp", "pool", "rx", "ry", "lean", "lean_data", "workPosition", "workNFTAccount", "mint", "passive",
                     "book", "asset", "token", "request", "farm", "pool_authority", "event", "dlmm",
                     "orao", "orao_network", "orao_data", "orao_treasury", "passivePosition", "passiveNFTAccount"):
            with self.subTest(role=role), self.assertRaises(Refused):
                damm.reprice_instruction(dict(self.k, **{role: address()}), self.accounts, NOW)
        with self.assertRaises(Refused):
            damm.reprice_instruction(dict(self.k, fee_wallet=self.k["asset"]), self.accounts, NOW)
        for opts in (dict(action="extend"), dict(action="init"), dict(action="reprice", limit=1_400_001),
                     dict(action="request"), dict(action="reprice", limit=True)):
            with self.assertRaises(Refused):
                damm.unsigned(self.k, self.accounts, NOW, self.hash, **opts)

    def test_observer_window_gaps_and_lower_median(self):
        records = ((NOW-30, UNIT, UNIT, UNIT, UNIT),)
        raw = history(NOW-30, UNIT)[:33] + pack("<QB", UNIT, 30)*15 + pack("<QB", UNIT*2, 30)*15
        self.assertFalse(observation_due(raw, records, NOW-1))
        self.assertTrue(observation_due(raw, records, NOW))
        self.assertTrue(observation_due(raw, records, NOW+91))
        for bad in (bytes(199), raw[:-1], raw[:32]+b"\x1f"+raw[33:], raw[:-1]+b"\x1d",
                    raw[:33]+pack("<QB", UNIT*2, 30)+raw[42:]):
            with self.assertRaises(Refused):
                observation_due(bad, records, NOW)
        del self.accounts[self.k["price"]]
        with self.assertRaises(Refused):
            damm.observe_instruction(self.k, self.accounts, NOW)

    def test_timestamp_pool_and_sub_million_prices(self):
        k = self.k
        self.assertTrue(SLOT < NOW)
        self.assertTrue(observation_due(history(NOW-30, 1), [(NOW-30, 1)], NOW))
        for opening in (LOW + 1, OPENING, Q, HIGH - 1):
            raw = pool_data(k, root=Q//2, opening=opening, activation=NOW)
            pool = decode_pool(k, raw, NOW)
            self.assertEqual(pool.spot, 250_000)
            with self.assertRaisesRegex(Refused, "mode"):
                decode_pool(k, raw, NOW-1)
        for opening in (LOW, HIGH):
            with self.assertRaisesRegex(Refused, "curve"):
                decode_pool(k, pool_data(k, opening=opening), NOW)
        with self.assertRaisesRegex(Refused, "head"):
            observation_due(history(NOW-30, 0), [(NOW-30, 0)], NOW)
        self.accounts[k["pool"]] = Account(1, pool_data(k, root=LOW, liquidity=Q), CP)
        with self.assertRaisesRegex(Refused, "below one lamport"):
            damm.observe_instruction(k, self.accounts, NOW)

    def test_rates_supply_depth_and_budget(self):
        self.assertEqual(damm.sample_rate(1, 100, 100)*21600, Fraction(-99, 1000))
        self.assertEqual(damm.sample_rate(90, 100, 80)*21600, Fraction(-1, 100))
        self.assertEqual(damm.sample_rate(95, 100, 100)*21600, Fraction(1, 1000))
        self.assertEqual(damm.sample_rate(110, 110, 100)*10800, Fraction(1, 100))
        farm = pack("<BQQ16x5Q", 2, 1, NOW-86400, 30, 0, START+20, START+20, 10)
        self.assertEqual(economic_supply(farm, START-7, NOW), START+13+5_200*UNIT)
        self.assertEqual(legacy_pool(INITIAL_L, LOW).depth(True), (0, 0))
        pool = legacy_pool(50_000_000_000 * Q, Q*2)
        self.assertEqual(pool.depth(True), (249_999_999, 999_999_999))
        self.assertEqual(pool.depth(False), (999_999_996, 249_999_999))
        s = Snapshot(NOW, NOW-30, 4*UNIT, 5*UNIT, 5*UNIT, False, NOW-119, UNIT,
                     100*UNIT, 2_400_000_000, NOW//900, 0, 0, 0, NOW, NOW-900)
        self.assertEqual(s.eligible(abi=V5), ["buy"])
        self.assertEqual(replace(s, tick=LAST).eligible(abi=V5), ["buy", "reprice"])
        self.assertTrue(executable(pool, s, "buy"))
        for changes in (dict(price=4*UNIT+1), dict(buy_at=NOW-899), dict(last=NOW//900+1),
                        dict(budget=5000, spent=5000)):
            self.assertEqual(replace(s, **changes).eligible(abi=V5), [])
        self.assertFalse(executable(pool, replace(s, price=UNIT), "buy"))
        self.assertFalse(executable(pool, replace(s, budget=1), "buy"))
        self.assertTrue(executable(pool, replace(s, budget=1, spent=1, start=NOW//900-24), "buy"))
        s = replace(s, high=4*UNIT, sale_at=NOW-900, buy_at=NOW)
        self.assertTrue(executable(pool, s, "sale"))
        below = legacy_pool(INITIAL_L, OPENING)
        self.assertEqual((below.spot, below.inventory()), (31_666, (89_999_999_999, 2_849_999_999)))
        self.assertTrue(executable(below, replace(s, price=31_666), "sale"))
        self.assertEqual(replace(s, price=3_800_000).eligible(abi=V5), [])
        self.assertEqual(replace(s, price=3_800_001).eligible(abi=V5), ["sale"])

    def test_quote_first_spot_depth_and_boundaries(self):
        raw = pool_data(self.k, QUOTE_OPENING, QUOTE_L, QUOTE_OPENING, quote_first=True)
        pool = decode_pool(self.k, raw, NOW)
        self.assertTrue(pool.quote_first)
        self.assertEqual(pool.spot, 31_666)
        self.assertEqual(pool.inventory(), (89_999_999_999, 2_849_999_999))
        self.assertEqual(pool.depth(True), (899_999_967, 28_499_999))
        self.assertEqual(pool.depth(False), (28_500_000, 899_999_999))
        # The reciprocal rounds to 9,999 if first truncated to Q64.64. The
        # observer scales directly, and the router prices depth in native order.
        edge = replace(pool, root=10*Q, liquidity=10_001*Q)
        self.assertEqual(edge.spot, 10_000)
        self.assertEqual(edge.depth(False), (10, 1_000))
        self.assertEqual(replace(pool, root=HIGH).inventory()[1], 0)
        self.assertEqual(replace(pool, root=LOW).inventory()[0], 0)
        for root, reason in ((LOW, "curve"), (HIGH, "below one lamport")):
            raw = pool_data(self.k, root, Q, QUOTE_OPENING, quote_first=True)
            self.accounts[self.k["pool"]] = Account(1, raw, CP)
            with self.assertRaisesRegex(Refused, reason):
                damm.observe_instruction(self.k, self.accounts, NOW)

    def test_oracle_minimum_matches_both_native_swaps(self):
        state = Snapshot(NOW, NOW-30, 4*UNIT, 5*UNIT, 5*UNIT, False, LAST, UNIT,
                         UNIT, 24*UNIT, 0, 0, 0, 0, 0, 0)
        # DammOrderVM measures these net outputs for inputs of one X and 1e6 lamports.
        sale_max = 3_987_501 * 100_000 // (99 * 997)
        buy_min = (UNIT**2 * 99 * 997 + 100_000 * 249_242 - 1) // (100_000 * 249_242)
        for pool in (legacy_pool(INITIAL_L, 2*Q), legacy_pool(QUOTE_L, Q//2, quote_first=True)):
            with self.subTest(quote_first=pool.quote_first):
                self.assertEqual(sale_amount(pool, replace(state, price=sale_max)), UNIT)
                self.assertEqual(sale_amount(pool, replace(state, price=sale_max+1)), 999_541)
                self.assertEqual(buy_amount(pool, replace(state, price=buy_min)), UNIT)
                self.assertEqual(buy_amount(pool, replace(state, price=buy_min-1)), 923_921)

    def test_three_sol_buy_reduces_only_the_failing_slice(self):
        state = Snapshot(NOW, NOW-30, 31_571, 40_000, 40_000, False, LAST, 40_000,
                         0, 600_000_000, 0, 0, 0, 0, 0, 0)
        for pool in (legacy_pool(INITIAL_L, OPENING), legacy_pool(QUOTE_L, QUOTE_OPENING, quote_first=True)):
            with self.subTest(quote_first=pool.quote_first):
                self.assertEqual(pool.depth(False), (28_500_000, 899_999_999))
                self.assertEqual(swap_output(pool, False, 25_000_000), 780_260_867)
                self.assertEqual(buy_amount(pool, replace(state, price=31_666)), 25_000_000)
                self.assertLess(780_260_867 * state.price * 100_000, 25_000_000 * UNIT * 99 * 997)
                self.assertEqual(swap_output(pool, False, 20_000_000), 625_296_165)
                self.assertEqual(buy_amount(pool, replace(state, accounted=480_000_000)), 20_000_000)
                self.assertTrue(executable(pool, state, "buy"))
                amount = buy_amount(pool, state)
                self.assertEqual(amount, 20_090_902)
                self.assertEqual(swap_output(pool, False, amount), 628_118_305)
                self.assertGreaterEqual(628_118_305 * state.price * 100_000, amount * UNIT * 99 * 997)
                self.assertLess(swap_output(pool, False, amount+1) * state.price * 100_000,
                                (amount+1) * UNIT * 99 * 997)
                self.assertEqual(buy_amount(pool, replace(state, price=31_000)), 0)

    def test_buy_budget_remainder_spent_accounted_and_depth(self):
        state = Snapshot(NOW, NOW-30, 32_000, 40_000, 40_000, False, LAST, 40_000,
                         0, 900_000_000, NOW//900, 600_000_001, 0, 0, 0, 0)
        for pool in (legacy_pool(INITIAL_L, OPENING), legacy_pool(QUOTE_L, QUOTE_OPENING, quote_first=True)):
            with self.subTest(quote_first=pool.quote_first):
                self.assertEqual(buy_amount(pool, state), 25_000_001)
                later = replace(state, start=state.start-1, spent=20_090_902)
                self.assertEqual(buy_amount(pool, later), 25_000_000)
                self.assertEqual(buy_amount(pool, replace(later, accounted=2_000)), 2_000)
                self.assertEqual(buy_amount(pool, replace(later, spent=state.budget-1_000)), 1_000)
                self.assertEqual(buy_amount(pool, replace(later, spent=state.budget)), 0)
                reset = replace(state, start=state.start-24, spent=state.budget)
                self.assertEqual(buy_amount(pool, reset), 28_500_000)

    def test_sale_pending_depth_partial_and_no_fill_both_orders(self):
        state = Snapshot(NOW, NOW-30, 4*UNIT, 4*UNIT, 4*UNIT, False, LAST, UNIT,
                         100*UNIT, 24*UNIT, 0, 0, 0, 0, 0, 0)
        for pool in (legacy_pool(INITIAL_L, 2*Q), legacy_pool(QUOTE_L, Q//2, quote_first=True)):
            with self.subTest(quote_first=pool.quote_first):
                self.assertEqual(pool.depth(True), (80_078_086, 320_312_347))
                self.assertEqual(sale_amount(pool, replace(state, pending=0)), 0)
                self.assertEqual(sale_amount(pool, replace(state, pending=30*UNIT)), 30*UNIT)
                self.assertEqual(sale_amount(pool, replace(state, price=3_900_000)), 80_078_086)
                self.assertEqual(sale_amount(pool, state), 80_078_086)
                amount = sale_amount(pool, replace(state, price=4_012_000))
                self.assertEqual(amount, 56_693_399)
                self.assertEqual(swap_output(pool, True, amount), 224_503_840)
                self.assertLess(swap_output(pool, True, amount+1)*UNIT*100_000,
                                (amount+1)*4_012_000*99*997)
                self.assertFalse(executable(pool, replace(state, price=4_050_000), "sale"))
        self.assertNotIn("sale", replace(state, sale_at=NOW-899).eligible(abi=V5))
        self.assertIn("sale", replace(state, sale_at=NOW-900).eligible(abi=V5))

    def test_sale_dust_search_does_not_scan_for_rounded_islands(self):
        state = Snapshot(NOW, NOW-30, 31_761, 31_761, 31_761, False, LAST, UNIT,
                         3_253, 0, 0, 0, 0, 0, 0, 0)
        for pool in (legacy_pool(INITIAL_L, OPENING), legacy_pool(QUOTE_L, QUOTE_OPENING, quote_first=True)):
            self.assertEqual(sale_amount(pool, state), 3_253)
            self.assertEqual(swap_output(pool, True, 3_253), 102)
            self.assertEqual(sale_amount(pool, replace(state, pending=3_254)), 0)

    def test_sale_search_can_still_skip_a_whole_token_fill(self):
        state = Snapshot(NOW, NOW-30, 31_985, 31_985, 31_985, False, LAST, 31_985,
                         31*UNIT, 0, 0, 0, 0, 0, 0, 0)
        for pool in (legacy_pool(INITIAL_L, OPENING), legacy_pool(QUOTE_L, QUOTE_OPENING, quote_first=True)):
            with self.subTest(quote_first=pool.quote_first):
                self.assertEqual(sale_amount(pool, state), 0)
                self.assertEqual(sale_amount(pool, replace(state, pending=UNIT)), UNIT)
                self.assertEqual(swap_output(pool, True, UNIT), 31_571)

    def test_mints_and_vaults_must_have_the_same_order(self):
        for reverse in (False, True):
            raw = pool_data(self.k, quote_first=reverse)
            for start in (168, 232):
                changed = raw[:start] + raw[start+32:start+64] + raw[start:start+32] + raw[start+64:]
                with self.subTest(reverse=reverse, start=start), self.assertRaisesRegex(Refused, "bindings"):
                    decode_pool(self.k, changed, NOW)


class DammFixture(RpcFixture):
    def setUp(self):
        super().setUp()
        self.args = self.args[2:-2]  # Default version and action must select v5 auto.
        release = self.bank.release
        self.assertEqual(self.invoke()[0], 2)  # Reject an implicit downgrade.
        cfg = json.loads(self.raw)
        del cfg["pair"], cfg["dlmm_authority"], cfg["code"]["dlmm"]
        cfg["code"]["cp"] = digest(b"cp")
        self.authority = address()
        cfg.update(abi=V5, cp_authority=str(self.authority), pool=str(damm_pool(release.x)),
                   launch=str(address()), lpKey=str(address()))
        self.raw = json.dumps(cfg).encode()
        with patch.object(Path, "read_bytes", return_value=self.raw):
            self.release = Release.load(Path("unused"), digest(self.raw))
        k = self.k = self.release.addresses(self.bank.keys["payer"])
        self.rows = {name: self.bank.accounts.get(name) for name in k}
        # Dummy executable for the transport fixture. LiteSVM uses the real frozen hash.
        self.enterContext(patch.dict(LEAN_BUILDS, {
            LEAN: (4, digest(b"lean")), LEAN_INSTANT: (7, digest(b"instant")),
        }))
        self.put("lean", LOADER, pack("<I", 2) + bytes(k["lean_data"]), executable=True)
        self.put("lean_data", LOADER, pack("<IQB", 3, SLOT-1, 0) + bytes(32) + b"lean")
        self.put("cp", LOADER, pack("<I", 2) + bytes(k["cp_data"]), executable=True)
        self.put("cp_data", LOADER, pack("<IQB", 3, SLOT-1, 1) + bytes(self.authority) + b"cp")
        self.put("launch", LEAN, sale_data(k, cfg["code"]["market"]))
        self.put("pool", CP, pool_data(k, 2*Q))
        for role, amount in (("rx", LP_X), ("ry", START+100)):
            mint = role[-1]
            data = (bytes(k[mint]) + bytes(k["pool_authority"]) + pack("<Q", amount) + bytes(36)
                    + pack("<BIQ", 1, mint == "y", 2_000_000) + bytes(44))
            self.put(role, TOKEN, data)
        self.positions(INITIAL_L)
        self.put("price", k["observer"], feed((NOW-30, 4*UNIT, 5*UNIT, 5*UNIT, 5*UNIT)))
        self.put("observations", k["observer"], history(NOW-30, 4*UNIT))
        self.put("tick", k["market"], tick(dust=(9, 13)))
        self.put("book", k["market"], pack("<BQQ48x", 2, UNIT, 24*UNIT))
        self.load()

    def positions(self, initial):
        k = self.k
        for name, mint, holder, size, extension in (
                ("work", "position", "lp", initial-initial//100, b""),
                ("passive", "passive", "mint", initial//100, bytes([2, 7, 0, 0, 0]))):
            self.put(name+"Position", CP, POSITION_TAG + bytes(k["pool"]) + bytes(k[mint])
                     + bytes(80) + wide(size) + bytes(240))
            self.put(name+"NFTAccount", TOKEN_2022, bytes(k[mint]) + bytes(k[holder])
                     + pack("<Q", 1) + bytes(36) + b"\1" + bytes(56) + extension)
            authority = bytes(k["pool_authority"])
            target = authority + bytes(k[mint])
            self.put(mint, TOKEN_2022, pack("<I", 1) + authority
                     + pack("<QBBI", 1, 0, 1, 1) + bytes(k["pool"]) + bytes(83) + b"\1"
                     + pack("<HH", 18, 64) + target + pack("<HH", 3, 32) + authority
                     + pack("<HH", 19, 191) + target + bytes(127))

    def put(self, role, owner, data, executable=False):
        self.rows[role] = dict(owner=str(owner), executable=executable, lamports=10**12,
                               data=[base64.b64encode(data).decode(), "base64"])

    def load(self):
        self.responses["getMultipleAccounts"] = self.context(list(self.rows.values()))


class DammRpcTests(DammFixture):
    def test_bank_keeps_partial_buy_and_filters_failed_quotes(self):
        self.put("book", self.k["market"], pack("<BQQ48x", 2, 0, 600_000_000))
        self.put("tick", self.k["market"], pack("<BQQBQQ", 5, LAST, 40_000, 0, 0, 0))
        proceeds = bytearray(base64.b64decode(self.rows["proceeds"]["data"][0]))
        pack_into("<Q", proceeds, 64, 700_000_000)  # Unaccounted wSOL cannot raise the budget.
        self.put("proceeds", TOKEN, bytes(proceeds))
        for reverse, opening, initial in ((False, OPENING, INITIAL_L), (True, QUOTE_OPENING, QUOTE_L)):
            self.positions(initial)
            self.put("pool", CP, pool_data(self.k, opening, initial, opening, quote_first=reverse))
            for price, spend in ((31_666, 25_000_000), (31_571, 20_090_902), (31_000, 0)):
                with self.subTest(quote_first=reverse, price=price):
                    self.put("price", self.k["observer"], feed((NOW-30, price, 40_000, 40_000, 40_000)))
                    self.put("observations", self.k["observer"], history(NOW-30, price))
                    bank = Bank(self.release, self.k, SLOT, self.rows)
                    self.assertEqual("buy" in bank.snapshot()[2], bool(spend))
                    self.assertEqual(bank.buy_input, spend)

    def test_v5_poll_and_final_wire(self):
        status, out, err = self.invoke("--prepare")
        self.assertEqual((status, err), (0, ""))
        report = json.loads(out)
        self.assertEqual(report["abi"], V5)
        self.assertEqual(report["eligibleAt"], NOW)
        self.assertEqual(report["launch"], str(self.release.launch))
        self.assertEqual(report["lpKey"], str(self.release.lp_key))
        self.assertEqual(report["passiveLiquidity"], INITIAL_L // 100)
        self.assertEqual(report["leanProgram"], str(LEAN))
        self.assertEqual(report["workingLiquidity"], INITIAL_L - INITIAL_L // 100)
        self.assertFalse({"acceptedLamports", "poolQuoteLamports", "leanFeeLamports",
                          "protocolRoundingLamports"} & report.keys())
        self.assertNotIn("request", report)
        self.assertNotIn("oraoFeeLamports", report)
        self.assertIn("Confirm observe first", report["signerGuidance"])
        self.assertEqual((report["dustX"], report["untrackedX"], report["dustY"]), (9, 10**8-9, 13))
        self.assertEqual((report["economicSupply"], report["burnFloorX"]), (START, START//1000))
        self.assertEqual([a["action"] for a in report["candidates"]], ["observe", "buy", "reprice"])
        batches = [r["params"][0] for r in self.requests if r["method"] == "getMultipleAccounts"]
        self.assertEqual(batches, [list(map(str, self.k.values()))])
        self.assertNotIn(str(self.release.fee_wallet), batches[0])
        simulations = [r["params"] for r in self.requests if r["method"] == "simulateTransaction"]
        for candidate, (wire, opts) in zip(report["candidates"], simulations[1::2], strict=True):
            self.assertEqual(candidate["unsignedTransactionBase64"], wire)
            self.assertFalse(opts["sigVerify"] or opts["replaceRecentBlockhash"])
            self.assertFalse(Transaction.from_bytes(base64.b64decode(wire)).is_signed())
        self.assertEqual(report["candidates"][1]["computeLimit"], 600_000)
        self.assertEqual(simulations[2][0], simulations[3][0])
        self.assertEqual(report["candidates"][-1]["computeLimit"], 1_400_000)

    def test_both_orders_preserve_economic_units_and_unsigned_wires(self):
        # The current prices agree after trading away from two different opening roots.
        baseline = {}
        for reverse, root, initial, opening in ((False, 2*Q, INITIAL_L, OPENING),
                                                (True, Q//2, QUOTE_L, QUOTE_OPENING)):
            self.positions(initial)
            self.put("pool", CP, pool_data(self.k, root, initial, opening, quote_first=reverse))
            for action, high in (("sale", 4*UNIT), ("buy", 5*UNIT)):
                with self.subTest(quote_first=reverse, action=action):
                    self.put("price", self.k["observer"], feed((NOW-30, 4*UNIT, high, high, high)))
                    self.load()
                    status, out, err = self.invoke("--prepare")
                    self.assertEqual((status, err), (0, ""))
                    report = json.loads(out)
                    self.assertIs(report["quoteFirst"], reverse)
                    self.assertEqual(report["spot"], 4*UNIT)
                    self.assertEqual((report["activeX"], report["activeY"]), (8_007_808_690, 32_031_234_773))
                    self.assertEqual((report["workingX"], report["workingY"]), (7_927_730_603, 31_710_922_426))
                    self.assertEqual(report["passiveLiquidity"], initial // 100)
                    wires = {a["action"]: a["unsignedTransactionBase64"] for a in report["candidates"]}
                    self.assertEqual(list(wires), ["observe", action, "reprice"])
                    if reverse:
                        self.assertEqual(wires, baseline[action])
                    else:
                        baseline[action] = wires

    def test_quote_first_maps_fees_and_rejects_unbacked_vaults(self):
        self.positions(QUOTE_L)
        raw = bytearray(pool_data(self.k, Q//2, QUOTE_L, QUOTE_OPENING, quote_first=True))
        # Native fee A consumes all remaining wSOL backing.
        fee_y = START + 100 - 32_031_234_773
        pack_into("<QQ", raw, 392, fee_y, 1)
        self.put("pool", CP, raw)
        self.assertIn("buy", Bank(self.release, self.k, SLOT, self.rows).snapshot()[2])
        for offset, value, reason in ((392, pack("<Q", fee_y + 1), "unbacked"),
                                      (400, pack("<Q", START), "unbacked"),
                                      (680, pack("<Q", 32_031_234_772), "unbacked"),
                                      (688, pack("<Q", 8_007_808_689), "unbacked")):
            changed = raw[:offset] + value + raw[offset+len(value):]
            self.put("pool", CP, changed)
            with self.subTest(offset=offset), self.assertRaisesRegex(Refused, reason):
                Bank(self.release, self.k, SLOT, self.rows).snapshot()

    def test_reject_old_config_options_and_tick_before_simulation(self):
        cfg = json.loads(self.raw)
        self.assertEqual(set(self.release.programs), {"market", "observer", "cp"})
        for old in (cfg | {"orao_authority": None}, cfg | {"code": cfg["code"] | {"orao": digest(b"x")}}):
            with patch.object(self, "raw", json.dumps(old).encode()):
                self.assertEqual(self.invoke()[0], 2)
        for flags in (("--action", "request"), ("--consent",), ("--max-fee-lamports", "1"),
                      ("--watch", "--interval", "60"), ("--polls", "2"), ("--watch", "--polls", "0")):
            with self.subTest(flags=flags), self.assertRaises(SystemExit) as rejected:
                self.invoke(*flags)
            self.assertEqual(rejected.exception.code, 2)
        self.assertEqual(self.requests, [])
        self.put("tick", self.k["market"], tick()+bytes(40))
        self.load()
        for action in ("auto", "observe", "reprice", "buy", "sale"):
            status, out, err = self.invoke("--prepare", "--action", action)
            self.assertEqual((status, out), (1, ""))
            self.assertIn("tick size", err)
        self.assertFalse(any(r["method"] == "simulateTransaction" for r in self.requests))

    def test_require_pins_and_canonical_custody_paths(self):
        cfg = json.loads(self.raw)
        for field in ("launch", "lpKey"):
            for bad in ({k: v for k, v in cfg.items() if k != field},
                        cfg | {field: cfg["x"]}, cfg | {field: cfg["fee_wallet"]},
                        cfg | {field: str(LEAN)}, cfg | {field: None}):
                with self.subTest(field=field, value=bad.get(field)), \
                        patch.object(self, "raw", json.dumps(bad).encode()):
                    self.assertEqual(self.invoke()[0], 2)
        self.assertFalse(self.requests)
        k = self.k
        for changed in (dict(launch=address()), dict(passive=address()),
                        dict(passivePosition=k["workPosition"]),
                        dict(passiveNFTAccount=pda(CP, b"position_nft_account", k["passive"]))):
            with self.subTest(changed=changed), self.assertRaisesRegex(Refused, "differs from release"):
                Bank(self.release, k | changed, SLOT, self.rows).snapshot()
        with patch.object(self, "raw", json.dumps(cfg | {"lpKey": str(address())}).encode()):
            status, out, err = self.invoke("--prepare")
            self.assertEqual((status, out), (1, ""))
            self.assertIn("lpKey", err)
        self.assertFalse(any(r["method"] == "simulateTransaction" for r in self.requests))

    def test_sale_and_inherited_ata_required_before_all_actions(self):
        launch = self.rows["launch"]
        nft = self.rows["passiveNFTAccount"]
        raw_launch = base64.b64decode(launch["data"][0])
        raw_nft = base64.b64decode(nft["data"][0])
        for action in ("auto", "observe", "reprice", "buy", "sale"):
            for row, change, reason in (
                    (launch, dict(owner=str(CP)), "launch owner"),
                    (launch, dict(data=[base64.b64encode(raw_launch[:-1]).decode(), "base64"]), "launch size"),
                    (nft, dict(owner=str(TOKEN)), "passiveNFTAccount owner"),
                    (nft, dict(data=[base64.b64encode(raw_nft[:165]).decode(), "base64"]), "passiveNFTAccount size"),
                    (nft, dict(data=[base64.b64encode(raw_nft[:32]+bytes(self.k["lp"])+raw_nft[64:]).decode(),
                                     "base64"]), "passive NFT custody")):
                with self.subTest(action=action, reason=reason), patch.dict(row, change):
                    status, out, err = self.invoke("--prepare", "--action", action)
                    self.assertEqual((status, out), (1, ""))
                    self.assertIn(reason, err)
        self.assertFalse(any(r["method"] == "simulateTransaction" for r in self.requests))

    def test_optional_program_pins_and_permissionless_wire_compatibility(self):
        cfg = json.loads(self.raw)
        for bad in (None, 1, "", str(CP), str(address())):
            with self.subTest(program=bad), patch.object(self, "raw", json.dumps(cfg | {"leanProgram": bad}).encode()):
                self.assertEqual(self.invoke()[0], 2)
        self.assertFalse(self.requests)
        status, out, err = self.invoke("--prepare")
        self.assertEqual((status, err), (0, ""))
        baseline = json.loads(out)["candidates"]
        self.assertEqual(self.release.lean_program, LEAN)
        for program, elf in ((LEAN, b"lean"), (LEAN_INSTANT, b"instant")):
            self.raw = json.dumps(cfg | {"leanProgram": str(program)}).encode()
            with patch.object(Path, "read_bytes", return_value=self.raw):
                release = Release.load(Path("unused"), digest(self.raw))
            self.assertEqual(release.lean_program, program)
            k = release.addresses(self.k["payer"])
            self.assertEqual(k["lean"], program)
            self.assertEqual(k["lean_data"], pda(LOADER, program))
            self.assertEqual(k, damm.addresses(release.market, release.observer, release.x,
                                               k["payer"], release.launch, release.lp_key,
                                               lean_program=program))
            self.put("lean", LOADER, pack("<I", 2) + bytes(k["lean_data"]), executable=True)
            self.put("lean_data", LOADER, pack("<IQB32x", 3, SLOT-1, 0) + elf + bytes(127))
            raw = bytearray(sale_data(k, release.code["market"]))
            raw[600] = int(program == LEAN_INSTANT)
            self.put("launch", program, raw)
            self.put("pool", CP, pool_data(k, 2*Q))
            self.load()
            status, out, err = self.invoke("--prepare")
            self.assertEqual((status, err), (0, ""))
            report = json.loads(out)
            self.assertEqual(report["leanProgram"], str(program))
            self.assertEqual(report["candidates"], baseline)
            batch = next(r for r in reversed(self.requests) if r["method"] == "getMultipleAccounts")
            self.assertEqual(batch["params"][0], list(map(str, k.values())))
            self.assertEqual(Bank(release, k, SLOT, self.rows).snapshot(activation=True)[2],
                             ["observe", "buy", "reprice"])

            other = LEAN if program == LEAN_INSTANT else LEAN_INSTANT
            with patch.dict(self.rows["launch"], owner=str(other)), self.assertRaisesRegex(Refused, "launch owner"):
                Bank(release, k, SLOT, self.rows).snapshot()
            for code in (elf[:-1], elf + b"\0\1", b"lean" if program == LEAN_INSTANT else b"instant"):
                self.put("lean_data", LOADER, pack("<IQB32x", 3, SLOT-1, 0) + code)
                with self.subTest(code=code), self.assertRaisesRegex(Refused, "lean code changed"):
                    Bank(release, k, SLOT, self.rows).snapshot()

    def test_original_launch_creator_and_finalized_state_required(self):
        k = self.k
        raw = bytearray(base64.b64decode(self.rows["launch"]["data"][0]))
        for state in (0, 1, 3, 255):
            raw[11] = state
            self.put("launch", LEAN, raw)
            with self.subTest(state=state), self.assertRaisesRegex(Refused, "finalized"):
                Bank(self.release, k, SLOT, self.rows).snapshot("observe")
        # Even a matching finalized record with the correct bump for another sale
        # cannot be substituted for the actual creator of this pool.
        other = replace(self.release, launch=address())
        changed = other.addresses(k["payer"])
        self.put("launch", LEAN, sale_data(changed, other.code["market"]))
        with self.assertRaisesRegex(Refused, "creator"):
            Bank(other, changed, SLOT, self.rows).snapshot(activation=True)
        self.put("launch", LEAN, sale_data(k, self.release.code["market"]))
        self.put("pool", CP, pool_data(dict(k, lean=LEAN_INSTANT), 2*Q))
        with self.assertRaisesRegex(Refused, "creator"):
            Bank(self.release, k, SLOT, self.rows).snapshot("observe")

    def test_opaque_sale_policy_cannot_change_eligibility_reports_or_wires(self):
        status, out, err = self.invoke("--prepare")
        self.assertEqual((status, err), (0, ""))
        original = base64.b64decode(self.rows["launch"]["data"][0])
        for fill in (0, 1, 255):
            raw = bytearray(original)
            # Notice, caps, amounts, all times, claims, table, wallet limits,
            # pool shares, fill mode, and the launcher's packed fee copy.
            for start, end in ((176, 320), (352, 464), (600, 601), (602, 644)):
                raw[start:end] = bytes([fill]) * (end-start)
            self.put("launch", LEAN, raw)
            self.load()
            with self.subTest(fill=fill):
                self.assertEqual(self.invoke("--prepare"), (0, out, ""))
                self.assertEqual(Bank(self.release, self.k, SLOT, self.rows).snapshot(activation=True)[2],
                                 ["observe", "buy", "reprice"])

    def test_actual_positions_with_external_liquidity_and_independent_opening(self):
        # Working and passive liquidity have no required ratio to each other,
        # to the current total, or to reconstructed genesis deposits.
        for role, liquidity in (("passivePosition", INITIAL_L // 5), ("workPosition", INITIAL_L // 3)):
            raw = bytearray(base64.b64decode(self.rows[role]["data"][0]))
            raw[152:168] = wide(liquidity)
            self.put(role, CP, raw)
        pool = bytearray(pool_data(self.k, 2*Q, opening=Q, activation=NOW-500))
        pool[552:568] = wide(INITIAL_L // 10)
        self.put("pool", CP, pool)
        bank = Bank(self.release, self.k, SLOT, self.rows)
        self.assertIn("reprice", bank.snapshot()[2])
        self.assertEqual(bank.monitor["passiveLiquidity"], INITIAL_L // 5)
        self.assertEqual(bank.monitor["workingLiquidity"], INITIAL_L // 3)
        pool[552:568] = wide(INITIAL_L // 2)
        self.put("pool", CP, pool)
        with self.assertRaisesRegex(Refused, "liquidity"):
            Bank(self.release, self.k, SLOT, self.rows).snapshot("observe")

    def test_finalization_can_be_verified_before_adoption_without_authorizing_work(self):
        for role in ("tick", "workPosition", "workNFTAccount", "position", "farm", "book"):
            self.rows[role] = None
        raw = bytearray(base64.b64decode(self.rows["passivePosition"]["data"][0]))
        raw[152:168] = wide(INITIAL_L)
        self.put("passivePosition", CP, raw)
        bank = Bank(self.release, self.k, SLOT, self.rows)
        now, pool, passive, supply = bank.verify_launch()
        self.assertEqual((now, pool.liquidity, passive, supply), (NOW, INITIAL_L, INITIAL_L, START))
        self.assertNotIn("workingLiquidity", bank.monitor)
        for options in ({}, {"activation": True}):
            with self.assertRaisesRegex(Refused, "missing tick"):
                bank.snapshot(**options)
        raw[152:168] = wide(INITIAL_L + 1)
        self.put("passivePosition", CP, raw)
        with self.assertRaisesRegex(Refused, "liquidity"):
            bank.verify_launch()

    def test_both_positions_required_even_before_first_publication(self):
        self.put("price", self.k["observer"], bytes(520))
        self.put("observations", self.k["observer"], b"DAMMOBS1" +
                 pack("<QQQB", NOW-60, UNIT, NOW-60, 0) + bytes(270))
        for action in ("auto", "observe", "buy", "sale", "reprice"):
            for role in ("workPosition", "passivePosition"):
                raw = bytearray(base64.b64decode(self.rows[role]["data"][0]))
                raw[152:168] = bytes(16)
                with self.subTest(action=action, role=role), patch.dict(
                        self.rows[role], data=[base64.b64encode(raw).decode(), "base64"]):
                    with self.assertRaisesRegex(Refused, "position"):
                        Bank(self.release, self.k, SLOT, self.rows).snapshot(action)
            for role in ("workNFTAccount", "position", "passiveNFTAccount", "passive"):
                with self.subTest(action=action, role=role), patch.dict(self.rows, {role: None}):
                    with self.assertRaisesRegex(Refused, "missing " + role):
                        Bank(self.release, self.k, SLOT, self.rows).snapshot(action)

    def test_watch_rechecks_clock_and_observation_on_each_wake(self):
        # The same tick is early, then exactly due, then replaced by a newer tick.
        snapshots = []
        self.put("book", self.k["market"], bytes([2]) + bytes(64))
        for now, last, age in ((NOW-50, LAST, 30), (NOW, LAST, 30), (NOW+70, NOW, 10)):
            self.put("clock", SYSVAR, pack("<Q24xq", SLOT, now))
            self.put("tick", self.k["market"], tick(last=last))
            self.put("price", self.k["observer"], feed((now-age, 4*UNIT, 4*UNIT, 4*UNIT, 4*UNIT)))
            self.put("observations", self.k["observer"], history(now-age, 4*UNIT))
            snapshots.append(self.context(list(self.rows.values())))
        self.responses["getMultipleAccounts"] = snapshots
        with patch("keeper.__main__.random.randint", side_effect=[50, 70]) as draw, \
                patch("keeper.__main__.time.monotonic", side_effect=[0, 3.25, 50, 54, 120]):
            status, out, err = self.invoke("--watch", "--polls", "3")
        self.assertEqual((status, err), (0, ""))
        self.assertEqual(draw.call_args_list, [call(50, 70), call(50, 70)])
        self.assertEqual(self.sleep.call_args_list, [call(46.75), call(66)])
        reports = [json.loads(line) for line in out.splitlines()]
        self.assertEqual([r["eligibleAt"] for r in reports], [NOW, NOW, NOW+120])
        self.assertEqual([[c["action"] for c in r["candidates"]] for r in reports],
                         [["observe"], ["observe", "reprice"], []])
        self.assertEqual(reports[-1]["idle"], "waiting for settlement time")
        self.assertNotIn("unsignedTransactionBase64", out)
        self.assertEqual(sum(r["method"] == "getMultipleAccounts" for r in self.requests), 3)
        self.assertFalse(any(r["method"] == "sendTransaction" for r in self.requests))

    def test_watch_runs_until_interrupted(self):
        with patch("keeper.__main__.random.randint", side_effect=[60]*11 + [KeyboardInterrupt]), \
                self.assertRaises(KeyboardInterrupt):
            self.invoke("--watch")
        self.assertEqual(self.sleep.call_count, 11)
        self.assertEqual(sum(r["method"] == "getMultipleAccounts" for r in self.requests), 12)

    def test_watch_skips_missed_deadline_after_rpc_failure(self):
        self.responses["getMultipleAccounts"] = [None, self.responses["getMultipleAccounts"]]
        with patch("keeper.__main__.random.randint", return_value=60), \
                patch("keeper.__main__.time.monotonic", side_effect=[0, 80, 140]):
            status, out, err = self.invoke("--watch", "--polls", "2")
        self.assertEqual((status, json.loads(err)["poll"]), (1, 1))
        self.sleep.assert_called_once_with(60)
        self.assertEqual(json.loads(out)["candidates"][0]["action"], "observe")

    def test_auto_observes_during_warmup_and_after_gap(self):
        for publication in (bytes(520), feed((NOW-200, UNIT, UNIT, UNIT, UNIT))):
            self.put("price", self.k["observer"], publication)
            self.put("observations", self.k["observer"], b"DAMMOBS1" +
                     pack("<QQQB", NOW-60, UNIT, NOW-120, 1) + pack("<QB", UNIT, 60) + bytes(261))
            self.load()
            status, out, err = self.invoke("--watch", "--polls", "1")
            self.assertEqual((status, err), (0, ""))
            self.sleep.assert_not_called()
            self.assertEqual([c["action"] for c in json.loads(out)["candidates"]], ["observe"])

    def test_no_export_after_second_simulation_failure(self):
        self.args += ["--action", "reprice"]
        self.responses["simulateTransaction"] = [
            self.responses["simulateTransaction"], self.context(dict(err="BlockhashNotFound"), 3)]
        status, out, _ = self.invoke("--prepare")
        self.assertEqual(status, 1)
        self.assertNotIn("unsignedTransactionBase64", out)

    def test_snapshot_refusals_before_simulation(self):
        mutations = {
            "cp_data": (13, 45), "tick": (0, 17, 21, 29), "workPosition": (0, 8, 40, 168, 184, 392),
            "lean": (4,), "lean_data": (12, 45),
            "launch": (0, 8, 9, 10, 11, 12, 13, 14, 16, 48, 80, 320, 464, 465, 466, 467, 468,
                       472, 504, 536, 568, 599, 601, 644, 676, 712),
            "passivePosition": (0, 8, 40, 168, 184, 392), "workNFTAccount": (0, 32, 64, 72, 108, 129),
            "passiveNFTAccount": (0, 32, 64, 72, 108, 109, 121, 129, 165, 166, 168),
            "position": (4, 36, 50, 165), "passive": (36, 166, 202, 234, 238, 270, 306),
            "pool": (0, 15, 16, 54, 56, 168, 200, 232, 264, 424, 440, 464, 479, 480, 481, 484, 648, 696),
            "observations": (0, 8, 32, 41), "price": (32, 512), "ry": (32, 69, 109), "x": (4, 44),
            "farm": (0, 53), "book": (0, 14), "working-x": (32,), "proceeds": (72,),
        }
        for role, offsets in mutations.items():
            good = self.rows[role]["data"]
            for offset in offsets:
                raw = bytearray(base64.b64decode(good[0]))
                raw[offset] ^= 128
                with self.subTest(role=role, offset=offset), patch.dict(
                        self.rows[role], data=[base64.b64encode(raw).decode(), "base64"]):
                    status, out, err = self.invoke("--prepare")
                    self.assertEqual((status, out), (1, ""), err)
        self.assertFalse(any(r["method"] == "simulateTransaction" for r in self.requests))

    def test_watch_and_no_sale_from_donations(self):
        self.put("book", self.k["market"], bytes([2]) + bytes(64))
        self.put("pool", CP, pool_data(self.k))
        self.put("rx", TOKEN, bytes(self.k["x"]) + bytes(self.k["pool_authority"])
                 + pack("<Q", START) + bytes(36) + b"\1" + bytes(56))
        self.put("price", self.k["observer"], feed((NOW-30, UNIT, UNIT, UNIT, UNIT)))
        self.put("observations", self.k["observer"], history(NOW-30, UNIT))
        self.load()
        status, out, err = self.invoke("--watch", "--polls", "2")
        self.assertEqual((status, err), (0, ""))
        self.assertEqual(len(out.splitlines()), 2)
        for line in out.splitlines():
            report = json.loads(line)
            self.assertEqual((report["activeX"], report["activeY"]), (16_015_617_385, 16_015_617_385))
            self.assertEqual([c["action"] for c in report["candidates"]], ["observe", "reprice"])

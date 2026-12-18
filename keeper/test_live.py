"""Offline live-rate client checks using synthetic public accounts only."""

import base64
import json
import unittest
from fractions import Fraction
from struct import pack

from solders.account import Account
from solders.hash import Hash
from solders.pubkey import Pubkey
from solders.transaction import Transaction

from . import live
from .protocol import COMPUTE, SYSTEM, V4, Refused, Release, classic_pair, unsigned
from .test_keeper import NOW, SLOT, RpcFixture, address

LAST, AT = NOW - 400, NOW - 300
FEE = 2**34 + 7
PAID = dict(consent=True, max_fee_lamports=FEE)


def tick(key=SYSTEM, at=0, last=LAST, high=100, remainder=9):
    return pack("<BQQB32sQ", 4, last, high, remainder, bytes(key), at) + bytes(16)


def feed(*records):
    history = b"".join(pack("<5Q", *row) for row in records)
    return history[:32] + history.ljust(480, b"\0") + b"ATHREF02"


class LiveTests(unittest.TestCase):
    def setUp(self):
        x, excluded = address(), address()
        release = Release(address(), address(), x, classic_pair(x), excluded, {}, None, V4)
        k = self.k = dict(release.addresses(address()), fee_wallet=excluded)
        self.hash = Hash.new_unique()
        self.accounts = {}
        self.treasury = address()
        self.network = (bytes.fromhex("d4ed943861f533a9") + bytes(address()) + bytes(self.treasury)
                        + pack("<QI", FEE, 1) + bytes(address()) + bytes(356))
        self.put(live.NETWORK, self.network, live.ORAO)
        self.put(k["tick"], tick(), k["market"])
        self.request = live.request_address(k["market"], k["payer"], LAST)
        self.accounts[self.request] = None
        self.prefix = (bytes.fromhex("8befb8d7e356bfe2") + b"\x01" + bytes(k["payer"])
                       + live.request_force(k["market"], k["payer"], LAST))
        self.put(k["price"], feed(*[(NOW - 30 * i, 99, 100, 100, 98) for i in range(1, 13)]),
                 k["observer"])

    def put(self, key, data, owner, executable=False):
        self.accounts[key] = Account(10**9, data, owner, executable)

    def commit(self, word=180):
        self.put(self.k["tick"], tick(self.request, AT), self.k["market"])
        self.put(self.request, self.prefix + pack("<Q", word) + bytes(55) + b"\x01", live.ORAO)

    def test_force_pda_vector(self):
        market, payer = Pubkey.from_bytes(bytes(range(32))), Pubkey.from_bytes(bytes(range(32, 64)))
        args = market, payer, 0x0102030405060708
        self.assertEqual(live.request_force(*args).hex(),
                         "72fc2d4867f3e699d86e67a54ab29dea0829f670c0b5644878e1b858b1bae6d4")
        self.assertEqual(str(live.request_address(*args)), "5TLUYjSC4PA4oCDPj6EBEaTGTam1vej6CXK98XNCNGpr")
        self.assertEqual(str(live.NETWORK), "5ER1oENnV4srxYdAynUfRzWeQCPQaqMiAp4VqyMbSqnK")

    def test_tick_v4(self):
        k = self.k
        self.assertEqual(live.read_tick(k, self.accounts, NOW), live.Tick(LAST, 100, 9, None, 0))
        with self.assertRaisesRegex(Refused, "no committed request"):
            live.reprice_instruction(k, self.accounts, NOW)
        for bad in (tick()[:58], tick() + b"\0", b"\x03" + bytes(105), b"\x03" + tick()[1:],
                    tick(remainder=10), tick(last=0), tick(last=NOW+1), tick(self.request),
                    tick(at=AT), tick(self.request, LAST-1), tick(self.request, NOW+1),
                    tick()[:58] + pack("<QQ", 1, 0), tick()[:66] + pack("<Q", 1)):
            self.put(k["tick"], bad, k["market"])
            with self.subTest(raw=bad), self.assertRaises(Refused):
                live.read_tick(k, self.accounts, NOW)
        self.put(k["tick"], tick(), k["observer"])
        with self.assertRaises(Refused):
            live.read_tick(k, self.accounts, NOW)

    def test_sub_bin_carry_layout_and_bounds(self):
        self.commit()
        k = self.k
        def set_tail(carry, direction, bin_id, high=100, reserved=bytes(6)):
            raw = tick(self.request, AT, high=high)[:58] + pack("<QBB", carry, direction, bin_id) + reserved
            self.put(k["tick"], raw, k["market"])

        for amount, side, index in ((0, 0, 0), (1, 1, 0), (999_999_999, 2, 69)):
            set_tail(amount, side, index)
            self.assertEqual(live.read_tick(k, self.accounts, NOW),
                             live.Tick(LAST, 100, 9, self.request, AT, amount, side, index))
            self.assertEqual(live.reprice_instruction(k, self.accounts, NOW).data, b"\x02")
        for fields in ((0, 1, 0), (0, 0, 1), (1, 0, 0), (1, 3, 1), (1, 1, 70),
                       (1, 2, 0, 0), (10**9, 1, 0), (2**64-1, 2, 69)):
            set_tail(*fields)
            with self.subTest(fields=fields), self.assertRaises(Refused):
                live.unsigned(k, self.accounts, NOW, self.hash, action="reprice")
        for i in range(6):
            set_tail(1, 2, 35, reserved=bytes(i) + b"\x01" + bytes(5-i))
            with self.assertRaises(Refused):
                live.read_tick(k, self.accounts, NOW)

    def test_reprice_invalid_roles_and_inputs(self):
        self.commit()
        for role in ("lo", "hi", "rx", "ry", "event", "farm", "price", "pair"):
            with self.subTest(role=role), self.assertRaises(Refused):
                live.reprice_instruction(dict(self.k, **{role: address()}), self.accounts, NOW)
        with self.assertRaises(Refused):
            live.unsigned(self.k, self.accounts, NOW, Hash.default(), action="reprice")
        for bad in (None, [], "bad"):
            with self.assertRaises(Refused):
                live.reprice_instruction(self.k, bad, NOW)

    def check_wire(self, action, tag, expected, writable, **options):
        args = self.k, self.accounts, NOW, self.hash
        wire = live.unsigned(*args, action=action, **options)
        tx = live.verify_unsigned(wire, *args, action=action, **options)
        self.assertEqual([bytes(sig) for sig in tx.signatures], [bytes(64)])
        msg = tx.message
        self.assertEqual(msg.signer_keys(), [self.k["payer"]])
        self.assertNotIn(self.k["fee_wallet"], msg.account_keys)
        self.assertNotIn(self.k["treasury"], msg.account_keys)
        budget, ix = msg.instructions
        self.assertEqual(msg.account_keys[budget.program_id_index], COMPUTE)
        self.assertEqual(budget.data, pack("<BI", 2, 800_000 if tag == 2 else 600_000))
        self.assertEqual((msg.account_keys[ix.program_id_index], ix.data), (self.k["market"], bytes([tag])))
        self.assertEqual([msg.account_keys[i] for i in ix.accounts], expected)
        cutoff = len(msg.account_keys) - msg.header.num_readonly_unsigned_accounts
        self.assertEqual({j for j, i in enumerate(ix.accounts) if i < cutoff}, writable)
        for bad in (wire[:1] + b"\x01" + wire[2:], wire[:-1] + b"\x07", wire + b"\0"):
            with self.assertRaises(Refused):
                live.verify_unsigned(bad, *args, action=action, **options)
        with self.assertRaises(Refused):
            live.verify_unsigned(wire, *args[:-1], Hash.new_unique(), action=action, **options)

    def test_paid_wire_and_consent(self):
        k = self.k
        self.assertEqual(live.request_quote(k, self.accounts, NOW), live.Quote(self.request, self.treasury, FEE))
        for opts in ({}, dict(consent=True), dict(max_fee_lamports=FEE),
                     dict(PAID, consent=1), *(dict(PAID, max_fee_lamports=n)
                                            for n in (-1, True, 2**64, FEE-1, float(FEE)))):
            with self.subTest(opts=opts), self.assertRaises(Refused):
                live.unsigned(k, self.accounts, NOW, self.hash, action="request", **opts)
        self.check_wire("request", 4, [k["tick"], k["payer"], live.NETWORK, self.treasury,
                                       self.request, SYSTEM, live.ORAO], set(range(5)), **PAID)

    def test_compute_bounds(self):
        for action, ceiling, options in (("request", 600_000, PAID), ("reprice", 800_000, {})):
            if action == "reprice":
                self.commit()
            args = self.k, self.accounts, NOW, self.hash
            live.unsigned(*args, action=action, limit=ceiling, **options)
            for limit in (True, -1, 0, ceiling+1):
                with self.assertRaises(Refused):
                    live.unsigned(*args, action=action, limit=limit, **options)

    def test_request_spoofs_and_rerolls(self):
        k = self.k
        for name in ("orao", "orao_network", "orao_treasury", "request", "system", "tick"):
            with self.subTest(name=name), self.assertRaises(Refused):
                live.request_instruction(dict(k, **{name: address()}), self.accounts, NOW, **PAID)
        for bad in (self.network[:-1], bytes(8) + self.network[8:],
                    self.network[:40] + bytes(k["fee_wallet"]) + self.network[72:]):
            self.put(live.NETWORK, bad, live.ORAO)
            with self.assertRaises(Refused):
                live.request_instruction(k, self.accounts, NOW, **PAID)
        self.put(live.NETWORK, self.network, SYSTEM)
        with self.assertRaises(Refused):
            live.request_instruction(k, self.accounts, NOW, **PAID)
        self.put(live.NETWORK, self.network, live.ORAO)
        del self.accounts[self.request]
        with self.assertRaises(Refused):
            live.request_instruction(k, self.accounts, NOW, **PAID)
        self.put(self.request, b"", SYSTEM)
        live.request_instruction(k, self.accounts, NOW, **PAID)
        self.put(self.request, bytes(749), live.ORAO)
        with self.assertRaises(Refused):
            live.request_instruction(k, self.accounts, NOW, **PAID)
        self.commit()
        with self.assertRaisesRegex(Refused, "already committed"):
            live.request_instruction(dict(k, payer=address()), self.accounts, NOW, **PAID)

    def test_pending_and_delay_boundaries(self):
        self.commit()
        pending = self.prefix[:8] + b"\0" + self.prefix[9:] + bytes(676)
        self.put(self.request, pending, live.ORAO)
        self.assertIsNone(live.eligible_at(self.k, self.accounts, NOW))
        with self.assertRaises(Refused):
            live.reprice_instruction(self.k, self.accounts, NOW)
        for word in (0, 180, 181, 2**64 - 1):
            self.commit(word)
            due = AT + 120 + word % 181
            self.assertEqual(live.eligible_at(self.k, self.accounts, AT), due)
            self.put(self.k["price"], feed((due-30, 99, 100, 100, 100)), self.k["observer"])
            with self.assertRaisesRegex(Refused, "early"):
                live.reprice_instruction(self.k, self.accounts, due - 1)
            live.reprice_instruction(self.k, self.accounts, due)

    def test_fulfillment_authentication(self):
        self.commit()
        result = self.accounts[self.request].data
        for bad in (result[:-1], result + b"\0", result[:73] + bytes(64),
                    *(result[:i] + bytes([result[i] ^ 1]) + result[i+1:] for i in (0, 8, 9, 41))):
            self.put(self.request, bad, live.ORAO)
            with self.assertRaises(Refused):
                live.eligible_at(self.k, self.accounts, NOW)
        for owner, executable in ((SYSTEM, False), (live.ORAO, True)):
            self.put(self.request, result, owner, executable)
            with self.assertRaises(Refused):
                live.eligible_at(self.k, self.accounts, NOW)
        wrong = address()
        self.put(wrong, result, live.ORAO)
        self.put(self.k["tick"], tick(wrong, AT), self.k["market"])
        with self.assertRaises(Refused):
            live.eligible_at(self.k, self.accounts, NOW)

    def test_permissionless_reprice_and_clipped_intervals(self):
        self.commit()
        self.k["payer"] = address()
        roles = ("tick price lp working-x working-y pair rx ry lo event x y token dlmm hi "
                 "position mint asset book").split()
        self.check_wire("reprice", 2, [self.k[name] for name in roles] + [self.request, self.k["farm"]],
                        {0, 3, 4, 5, 6, 7, 8, 10, 14, 15, 17, 18, 20})
        intervals = live.settlement_intervals(self.k, self.accounts, NOW)
        self.assertEqual(intervals, tuple((t, t+30, 99, 100, 100, 98) for t in range(NOW-300, NOW, 30)))
        with self.assertRaises(Refused):
            live.reprice_instruction(dict(self.k, request=address()), self.accounts, NOW)

    def test_feed_v4(self):
        self.commit()
        k = self.k
        recent, older = (NOW-90, 102, 102, 100, 100), (NOW-180, 99, 100, 100, 100)
        self.put(k["price"], bytes(520), k["observer"])
        self.assertEqual(live.read_feed(k, self.accounts, NOW), ())
        with self.assertRaisesRegex(Refused, "unpublished"):
            live.reprice_instruction(k, self.accounts, NOW)
        raw = feed(recent, older)
        self.put(k["price"], raw, k["observer"])
        self.assertEqual(live.read_feed(k, self.accounts, NOW), (recent, older))
        self.assertEqual(live.settlement_intervals(k, self.accounts, NOW)[0][0], NOW-180)
        with self.assertRaisesRegex(Refused, "stale"):
            live.read_feed(k, self.accounts, NOW+1)
        for bad in (raw[:512], raw[:416], raw[:32], raw[:-1], raw + b"\0",
                    raw[:512] + b"ATHREF01", raw[:512] + bytes(8), bytes(512) + b"ATHREF02",
                    bytes(32) + raw[32:], feed(older), feed((NOW+1, *recent[1:])),
                    feed(recent, (0,)*5, older), feed(older, recent), feed(recent, recent),
                    feed(recent, (NOW-181, *older[1:])), feed(recent, (NOW-119, *older[1:])),
                    feed(recent, (NOW-180, 99, 101, 101, 100)), feed((NOW, 99, 99, 99, 99)),
                    feed(recent, (0, 0, 0, 0, 1)), feed((NOW, 101, 100, 100, 100))):
            self.put(k["price"], bad, k["observer"])
            with self.subTest(head=bad[:32], size=len(bad)), self.assertRaises(Refused):
                live.reprice_instruction(k, self.accounts, NOW)

    def test_reference_path_including_missed_reset(self):
        self.commit()
        # Chronological prices in cents. Only one settlement sees the whole path.
        samples = [(100, 100, 100, 100), (110, 110, 100, 100), (120, 120, 110, 100),
                   (120, 120, 120, 100), (114, 120, 120, 100), (109, 120, 120, 100),
                   (108, 120, 120, 100), (102, 120, 120, 120), (120, 120, 120, 120),
                   (126, 126, 120, 120)]
        rows = tuple((NOW-300+30*i, *sample) for i, sample in enumerate(samples))
        self.put(self.k["price"], feed(*reversed(rows)), self.k["observer"])
        self.assertEqual(live.read_feed(self.k, self.accounts, NOW), rows[::-1])
        intervals = live.settlement_intervals(self.k, self.accounts, NOW)
        # The final recovery discards both earlier mint and burn exposure.
        self.assertEqual(intervals, tuple((t, t+30, *row) for t, *row in rows[-2:]))
        rates = [live.sample_rate(p, h, r) for _, p, h, _, r in rows]
        self.assertEqual(rates[0] * 21600, Fraction(1, 1000))
        self.assertEqual(rates[2] * 10800, Fraction(2, 100))
        self.assertEqual(rates[3], rates[2])
        self.assertEqual(rates[4] * 10800, Fraction(14, 1000))
        self.assertEqual(rates[5] * 10800, Fraction(9, 1000))
        self.assertEqual(rates[6] * 21600, Fraction(-1, 100))
        self.assertEqual(rates[7] * 21600, Fraction(-15, 1000))
        self.assertEqual(rates[8] * 21600, Fraction(1, 1000))
        self.assertEqual(rates[9] * 10800, Fraction(5, 1000))

    def test_same_price_before_and_after_fifteen_percent_confirmation(self):
        self.commit()
        # All prices are in thousandths. Touching -10% burns but keeps the old ATH.
        path = [(1300, 1000), (1270, 1000), (1170, 1000), (1270, 1000), (1106, 1000),
                (1105, 1300), (1234, 1300), (1235, 1300), (1270, 1300), (1300, 1300)]
        rows = [(NOW - 300 + 30*i, p, 1300, 1300, r) for i, (p, r) in enumerate(path)]
        self.put(self.k["price"], feed(*reversed(rows)), self.k["observer"])
        self.assertEqual(live.read_feed(self.k, self.accounts, NOW), tuple(reversed(rows)))
        self.assertEqual(live.sample_rate(1270, 1300, 1000)*10800, Fraction(27, 1000))
        self.assertEqual(live.sample_rate(1170, 1300, 1000)*21600, Fraction(-1, 100))
        self.assertEqual(live.sample_rate(1105, 1300, 1300)*21600, Fraction(-15, 1000))
        self.assertEqual(live.sample_rate(1234, 1300, 1300), 0)
        for p in (1235, 1270, 1300):
            self.assertEqual(live.sample_rate(p, 1300, 1300)*21600, Fraction(1, 1000))
        self.assertEqual(live.settlement_intervals(self.k, self.accounts, NOW),
                         tuple((t, t+30, *row) for t, *row in rows[-3:]))

    def test_invalid_reference_in_any_row_blocks_export(self):
        self.commit()
        old = (NOW-60, 120, 120, 120, 100)
        reset = (NOW-60, 102, 120, 120, 120)
        for rows in (
            ((NOW-30, 120, 120, 120, 0),),
            ((NOW-30, 126, 126, 120, 121),),  # exceeds prior despite being below H
            ((NOW-30, 102, 120, 120, 102),),  # reset to the low
            ((NOW-30, 101, 120, 120, 100), old),
            ((NOW-30, 102, 120, 120, 100), old),
            ((NOW-30, 103, 120, 120, 120), old),  # premature reset
            ((NOW-30, 126, 126, 120, 120), old),  # ratchet on a new high
            ((NOW-30, 120, 120, 120, 100), reset),  # stale reference on recovery
            ((NOW-30, 120, 120, 120, 120), (NOW-60, 102, 120, 120, 100)),
            tuple((NOW-30*i, 120, 120, 120, 100 if i < 12 else 0) for i in range(1, 13)),
        ):
            self.put(self.k["price"], feed(*rows), self.k["observer"])
            with self.subTest(rows=rows), self.assertRaisesRegex(Refused, "reference"):
                live.unsigned(self.k, self.accounts, NOW, self.hash, action="reprice")

    def test_gap_retains_high_and_reference_without_backfill(self):
        self.commit()
        for price, reference in ((119, 100), (120, 120), (108, 120)):
            row = (NOW-37, price, 120, 120, reference)
            self.put(self.k["price"], feed(row), self.k["observer"])
            self.assertEqual(live.settlement_intervals(self.k, self.accounts, NOW),
                             ((NOW-37, NOW, *row[1:]),))

    def test_exact_thresholds_and_u64_arithmetic(self):
        self.assertEqual(live.sample_rate(95, 100, 100) * 21600, Fraction(1, 1000))
        self.assertEqual(live.sample_rate(94, 100, 100), 0)
        self.assertEqual(live.sample_rate(91, 100, 100), 0)
        self.assertEqual(live.sample_rate(90, 100, 100) * 21600, Fraction(-1, 100))
        self.assertEqual(live.sample_rate(80, 100, 100) * 21600, Fraction(-2, 100))
        self.assertEqual(live.sample_rate(127, 130, 100) * 10800, Fraction(27, 1000))
        self.assertEqual(live.sample_rate(96, 100, 80) * 10800, Fraction(2, 100))
        self.assertEqual(live.sample_rate(96, 100, 97)*21600, Fraction(1, 1000))
        self.assertEqual(live.sample_rate(97, 100, 97)*21600, Fraction(1, 1000))
        h = 2**64 - 1
        self.assertEqual(live.sample_rate(h, h, 1) * 10800, Fraction(h-1, 10))
        self.assertEqual(live.sample_rate(1, h, h) * 21600, Fraction(1-h, 10*h))
        self.assertEqual(live.sample_rate(h*95//100, h, h), 0)
        self.assertGreater(live.sample_rate(h*95//100+1, h, 1), 0)
        for p, reference in ((h*17//20, h), (h*17//20+1, 1)):
            old, new = (NOW-60, h, h, h, 1), (NOW-30, p, h, h, reference)
            self.put(self.k["price"], feed(new, old), self.k["observer"])
            self.assertEqual(live.read_feed(self.k, self.accounts, NOW), (new, old))
            wrong = (*new[:4], 1 if reference == h else h)
            self.put(self.k["price"], feed(wrong, old), self.k["observer"])
            with self.assertRaises(Refused):
                live.read_feed(self.k, self.accounts, NOW)
        for bad in ((0, 1, 1), (1, 1, 0), (2, 1, 1), (h+1, h+1, 1), (85, 100, 90)):
            with self.assertRaises(Refused):
                live.sample_rate(*bad)


class LiveRpcTests(RpcFixture):
    abi = V4

    @staticmethod
    def row(owner, raw):
        return dict(owner=str(owner), executable=False, lamports=10**9,
                    data=[base64.b64encode(raw).decode(), "base64"])

    def setUp(self):
        super().setUp()
        self.args[-1] = "reprice"
        self.k = self.bank.keys
        self.rows = self.bank.accounts
        self.rows["price"] = self.row(self.k["observer"], feed((NOW-30, 120, 120, 100, 100)))
        self.rows["tick"] = self.row(self.k["market"], tick(last=NOW-1800))
        self.load_rows()

    def load_rows(self, *extra):
        rows = list(self.rows.values())
        self.responses["getMultipleAccounts"] = ([self.context(rows), self.context(rows + list(extra))]
                                                if extra else self.context(rows))

    def commit(self, *, pending=False, requested_at=AT):
        client = address()  # different settler
        req = live.request_address(self.k["market"], client, LAST)
        self.rows["tick"] = self.row(self.k["market"], tick(req, requested_at)[:58] + pack("<QBB6x", 99, 2, 35))
        prefix = live.RESULT_TAG + bytes([int(not pending)]) + bytes(client)
        result = bytes(676) if pending else pack("<Q", 180) + bytes([1])*56
        self.load_rows(self.row(live.ORAO, prefix + live.request_force(self.k["market"], client, LAST) + result))
        return req

    def test_v4_cli_reprice_uses_committed_request_and_long_path_limit(self):
        req = self.commit()
        self.responses["simulateTransaction"]["value"]["unitsConsumed"] = 593_379
        status, output, errors = self.invoke("--version", "v4", "--prepare")
        self.assertEqual((status, errors), (0, ""))
        report = json.loads(output)
        self.assertEqual((report["abi"], report["mintReference"], report["eligibleAt"]), (V4, 100, NOW))
        batches = [r["params"] for r in self.requests if r["method"] == "getMultipleAccounts"]
        self.assertEqual(batches[1][0], batches[0][0] + [str(req)])
        self.assertEqual(batches[1][1]["minContextSlot"], SLOT)
        wires = [r["params"][0] for r in self.requests if r["method"] == "simulateTransaction"]
        self.assertEqual(report["candidates"][0]["unsignedTransactionBase64"], wires[-1])
        self.assertEqual(len(wires), 2)
        for wire, limit in zip(wires, (800_000, 712_055)):
            tx = Transaction.from_bytes(base64.b64decode(wire))
            budget, ix = tx.message.instructions
            self.assertEqual(budget.data, pack("<BI", 2, limit))
            self.assertEqual(ix.data, b"\x02")
            self.assertFalse(tx.is_signed())
            self.assertEqual([tx.message.account_keys[i] for i in ix.accounts[-2:]], [req, self.k["farm"]])
        with self.assertRaises(Refused):
            unsigned(self.k, "reprice", Hash.new_unique(), 600_000)

    def test_no_fixed_fallback_or_automatic_payment(self):
        for state in ("empty", "pending", "early"):
            if state == "pending":
                self.commit(pending=True)
            if state == "early":
                self.commit(requested_at=AT+1)
            status, output, errors = self.invoke("--prepare")
            self.assertEqual((status, errors), (0, ""))
            self.assertEqual(json.loads(output)["candidates"], [])
        self.assertFalse(any(r["method"] == "simulateTransaction" for r in self.requests))

    def test_v4_request_only_by_explicit_consent(self):
        paid = ("--consent", "--max-fee-lamports", "500000")
        self.assertEqual(self.invoke(*paid)[0], 2)
        self.assertEqual(self.invoke("--version", "v3")[0], 2)
        self.args[-1] = "request"
        for options in ((), ("--consent",), (*paid, "--watch"), ("--max-fee-lamports", "500000")):
            self.assertEqual(self.invoke(*options)[0], 2)
        self.assertEqual(self.requests, [])
        data = (live.NETWORK_TAG + bytes(address()) + bytes(address()) + pack("<QI", 500000, 1)
                + bytes(address()) + bytes(356))
        self.rows["orao_network"] = self.row(live.ORAO, data)
        self.load_rows(None)
        self.assertEqual(self.invoke("--prepare", "--consent", "--max-fee-lamports", "499999")[0], 1)
        self.assertFalse(any(r["method"] == "simulateTransaction" for r in self.requests))
        self.load_rows(None)
        status, output, errors = self.invoke("--prepare", *paid)
        self.assertEqual((status, errors), (0, ""))
        report = json.loads(output)
        self.assertEqual(report["oraoFeeLamports"], 500000)
        tx = Transaction.from_bytes(base64.b64decode(report["candidates"][0]["unsignedTransactionBase64"]))
        self.assertEqual(tx.message.instructions[1].data, b"\x04")
        self.assertEqual(tx.message.instructions[0].data, pack("<BI", 2, 72000))

    def test_v4_abi_and_snapshot_mismatches(self):
        self.commit()
        self.responses["getMultipleAccounts"][1]["value"][list(self.k).index("tick")] = self.row(
            self.k["market"], tick())
        status, out, errors = self.invoke("--prepare")
        self.assertEqual((status, out), (1, ""))
        self.assertIn("request changed", errors)
        for role, raw in (("tick", bytes(106)), ("price", bytes(32)), ("price", bytes(512)),
                          ("orao_data", bytes(50))):
            saved = self.rows[role]
            self.rows[role] = self.row(saved["owner"], raw)
            self.load_rows()
            self.assertEqual(self.invoke("--prepare")[0], 1)
            self.rows[role] = saved
        self.assertFalse(any(r["method"] == "simulateTransaction" for r in self.requests))

    def test_v4_observation_and_independent_swaps(self):
        self.args[-1] = "auto"
        self.rows["book"] = self.row(self.k["market"], pack("<BQQ48x", 2, 100, 2400))
        for raw, expected in ((bytes(520), ["observe"]),
                              (feed((NOW-91, 100, 100, 100, 100)), ["observe"]),
                              (feed((NOW-30, 100, 100, 100, 100)), ["observe", "sale"]),
                              (feed((NOW-30, 80, 100, 100, 100)), ["observe", "buy"])):
            self.rows["price"] = self.row(self.k["observer"], raw)
            self.load_rows()
            status, output, errors = self.invoke("--prepare")
            self.assertEqual((status, errors), (0, ""))
            self.assertEqual([c["action"] for c in json.loads(output)["candidates"]], expected)

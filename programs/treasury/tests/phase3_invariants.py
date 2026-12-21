"""Disposable LiteSVM checks. Run with -B, optionally --bound and/or --quote-first."""
import sys
from hashlib import sha256
from struct import pack

# --bound selects public addresses only. All state and test signers stay in the VM.
if not __debug__ or set(sys.argv[1:]) - {"--bound", "--quote-first", "--rehearse"}:
    raise SystemExit("Use assertions and the local LiteSVM fixture")

from solders.account import Account
from solders.instruction import AccountMeta, Instruction
from solders.system_program import TransferParams, transfer

import damm_vm as lab
import lean_sale

SOL, UNIT, DAY = 10**9, 10**6, 86_400
FEE_DENOMINATOR = 10**9
START, DAILY, SCALE = 100_000 * UNIT, 5_200 * UNIT, 10**18
LOW, HIGH = 4_295_048_016, 79_226_673_521_066_979_257_578_248_091
DEPOSIT = "user+ farm+ stake+ fee+ system"


def data(m, role):
    return m.vm.get_account(m.keys[role]).data


def balance(m, role):
    return m.vm.get_balance(m.keys[role]) or 0


def books(m, *other_x):
    physical = m.read("x", 36)
    debt = m.read("farm", 33) - m.read("farm", 65)
    assert debt >= 0 and m.read("farm", 49) == physical + debt
    assert physical == sum(m.bal(r) for r in ("ux", "rx", "asset", "working-x", *other_x))
    assert m.vm.get_account(m.keys["passivePosition"]) == m.passive
    for role in ("working-y", "ry", "proceeds", "uy"):
        assert balance(m, role) == m.read(role, 113) + m.bal(role)
    assert len(data(m, "tick")) == 34 and data(m, "tick")[0] == 5
    assert len(data(m, "farm")) == 73 and data(m, "farm")[0] == 2


def spl(m, amount, dest=None, source="ux"):
    # Classic SPL Burn or Transfer from the fixture user's own account.
    roles = (source, dest or "x", "user")
    metas = [AccountMeta(m.keys[r], i == 2, i != 2) for i, r in enumerate(roles)]
    m.submit(Instruction(lab.TOKEN, pack("<BQ", 3 if dest else 8, amount), metas), "SPL")


def farm():
    m = lab.Lab(quiet=True, claimed=True)
    # The shared fixture funds this account before deposits. Check cold start too.
    rent = m.vm.minimum_balance_for_rent_exemption
    m.vm.set_account(lab.FEE, Account(0, b"", lab.SYSTEM))
    small = pack("<QH", SOL // 100, 500)
    m.call(10, DEPOSIT, small, fail="InsufficientFundsForRent")
    assert balance(m, "stake") == m.read("farm", 1) == 0
    m.vm.set_account(lab.FEE, Account(rent(0), b"", lab.SYSTEM))
    m.call(10, DEPOSIT, small)
    a = 9_500_000
    assert balance(m, "fee") == rent(0) + 500_000
    assert balance(m, "stake") == rent(49) + a
    m.submit(transfer(TransferParams(from_pubkey=m.keys["user"],
                                    to_pubkey=m.keys["stake"], lamports=123)), "gift")

    # Second disposable participant is also the VM fee payer.
    payer = m.keys["payer"]
    m.keys["second"] = lab.pda(lab.MARKET, b"stake", payer)
    m.keys["second_x"] = lab.pda(lab.ATA, payer, lab.TOKEN, lab.X)
    m.submit(lean_sale._ata(payer, payer, lab.X), "second ATA")
    m.clock(37)
    gross = 2 * SOL + 19
    fee = gross * 499 // 10_000
    b = gross - fee
    m.call(10, "payer+ farm+ second+ fee+ system", pack("<QH", gross, 499))
    assert balance(m, "fee") == rent(0) + 500_000 + fee
    assert balance(m, "second") == rent(49) + b

    # Derive shares from elapsed seconds and known deposits, never from the index.
    def delta(t0, t1, total):
        return (t1 * DAILY // DAY - t0 * DAILY // DAY) * SCALE // total

    m.clock(173)
    m.call(10, DEPOSIT, pack("<QH", SOL, 0))
    first = delta(0, 37, a)
    shared = delta(37, 173, a + b)
    credit = a * (first + shared)
    assert m.read("stake", 25, 16) == credit
    a += SOL
    assert m.read("farm", 1) == a + b
    m.clock(300)
    # Exact inclusive 95% band on the reconciled supply, including unpaid rewards.
    m.publish(950_000, UNIT, UNIT)
    issued = 300 * DAILY // DAY
    minted = (START + issued) * 300 // 21_600_000
    m.call(2, lab.damm.REPRICE)
    assert m.read("x", 36) == START + minted
    assert m.read("farm", 33) == issued
    assert m.read("farm", 57) == START + issued + minted
    assert m.read("book", 1) == minted // 10
    assert m.read("tick", 17, 1) == minted % 10
    books(m, "second_x")

    # A holder burn is reconciled once. At exactly 90% of H the burn wins.
    spl(m, 33_333)
    m.clock(600)
    m.publish(900_000, UNIT, 800_000)
    supply = START + minted + 600 * DAILY // DAY - 33_333
    burn = supply * 300 // 2_160_000
    m.call(2, lab.damm.REPRICE)
    assert m.read("farm", 49) == supply - burn
    assert m.read("farm", 57) == supply + 33_333
    assert m.read("tick", 17, 1) == minted % 10
    books(m, "second_x")

    last = delta(173, 300, a + b) + delta(300, 600, a + b)
    credit += a * last
    user_before, tokens = balance(m, "user"), m.bal("ux")
    # A payout to the wrong owner's token account must roll back the entire exit.
    m.call(11, "user+ farm+ stake+ x+ second_x+ mint token", fail="InvalidAccountData")
    books(m, "second_x")
    m.exit()
    assert balance(m, "user") - user_before == a
    assert balance(m, "stake") == rent(49) + 123
    assert m.bal("ux") - tokens == credit // SCALE
    assert m.read("stake", 25, 16) == credit % SCALE
    assert m.read("farm", 1) == b and m.read("farm", 49) == supply - burn
    books(m, "second_x")

    # Cross the first halving with just B active. The crossing second ends the
    # old rate and its fractional excess is discarded. A later burn keeps the tier.
    remaining = 2 * START - (supply - burn)
    to_cross = (remaining * DAY - (600 * DAILY % DAY) + DAILY - 1) // DAILY
    m.clock(600 + to_cross + DAY)
    exit_b = "payer+ farm+ second+ x+ second_x+ mint token"
    m.call(11, exit_b)
    credit_b = b * (shared + last + (remaining + DAILY // 2) * SCALE // b)
    assert m.bal("second_x") == credit_b // SCALE
    assert balance(m, "second") == rent(49)
    peak = 2 * START + DAILY // 2
    assert m.read("farm", 49) == m.read("farm", 57) == peak
    assert m.read("farm", 1) == 0
    books(m, "second_x")
    paid = m.read("farm", 65)
    assert paid == credit // SCALE + credit_b // SCALE
    spl(m, DAILY)
    before = m.read("farm", 33)
    m.clock(600 + to_cross + 2 * DAY)
    m.call(10, DEPOSIT, pack("<QH", SOL, 0))
    assert m.read("farm", 33) == before
    m.exit()  # Reconcile while below the previous tier with zero new earnings.
    assert m.read("farm", 49) == peak - DAILY and m.read("farm", 57) == peak
    m.call(10, DEPOSIT, pack("<QH", SOL, 0))
    m.clock(600 + to_cross + 3 * DAY)
    m.exit()
    assert m.read("farm", 33) == before + DAILY // 2
    assert m.read("farm", 65) == paid + DAILY // 2
    assert m.read("farm", 57) == peak
    books(m, "second_x")
    print("PASS farm, fee rent, two weights, holder burn, LP changes, halving, idle and exits")


def inventory(m, liquidity):
    s = m.sp()
    a = liquidity * (HIGH - s) // (s * HIGH)
    b = liquidity * (s - LOW) >> 128
    return (b, a) if m.reverse else (a, b)


def treasury():
    m = lab.Lab(quiet=True, claimed=True, accepted=51_280_000_001)
    # Supply and transfers are real fixture movements. Published rates are synthetic.
    for target, gift, source in (("asset", 101, "ux"), ("working-x", 103, "ux"),
                                 ("proceeds", 107, "uy"), ("working-y", 109, "uy")):
        spl(m, gift, target, source)
    before_x = m.bal("rx") + m.bal("working-x")
    before_y = m.bal("ry") + m.bal("working-y")
    m.clock(300)
    m.publish(UNIT, UNIT, UNIT // 2)
    m.call(2, lab.damm.REPRICE)
    gross = START * 300 // 108_000
    pending, carry = divmod(gross, 10)
    assert m.read("x", 36) == START + gross
    assert m.bal("rx") + m.bal("working-x") == before_x + gross - pending
    assert m.bal("ry") + m.bal("working-y") == before_y
    assert m.bal("working-x") == m.read("tick", 18) + 103
    assert m.bal("working-y") == m.read("tick", 26) + 109
    assert m.read("tick", 17, 1) == carry
    assert m.bal("asset") == pending + 101 and m.read("book", 1) == pending
    assert m.bal("proceeds") == 107 and m.read("book", 9) == 0
    books(m)

    def sell(partial=False):
        # A 99 bp premium leaves too little post-fee tolerance for a full fill.
        multiple = m.price() * (10_099 if partial else 10_000) // 10_000 // 19
        p = multiple * 19
        m.publish(p, multiple * 20, multiple * 20)
        m.call(0, lab.damm.SWAP, fail="Custom(2)")
        m.publish(p + 1, multiple * 20, multiple * 20)
        x, y = m.bal("rx"), m.bal("ry")
        s, liquidity = m.sp(), m.liq("pool")
        cap = inventory(m, liquidity)[1] // 100
        keep = FEE_DENOMINATOR - m.pool().fee_numerator

        def minimum(n):
            return -(-(n * (p+1) * 99 * keep) // (UNIT * 100 * FEE_DENOMINATOR))

        def output(n):
            if m.reverse:
                end = s + (n << 128) // liquidity
                gross = liquidity * (end - s) // (s * end)
            else:
                end = -(-s * liquidity // (liquidity + n * s))
                gross = liquidity * (s - end) >> 128
            return gross * keep // FEE_DENOMINATOR

        prior = m.read("book", 9)
        pending = m.read("book", 1)
        assert (output(pending) < minimum(pending)) == partial
        m.call(0, lab.damm.SWAP)
        proceeds = y - m.bal("ry")
        sold = m.bal("rx") - x
        assert 0 < sold == pending - m.read("book", 1) <= pending
        assert (sold < pending) == partial
        if partial:  # Rounding permits gaps, so the search promises only a local boundary.
            assert output(sold + 1) < minimum(sold + 1)
        assert proceeds == output(sold)
        assert m.read("book", 49) == m.now
        assert minimum(sold) <= proceeds <= cap
        assert m.read("book", 9) == prior + proceeds == m.bal("proceeds") - 107
        assert m.bal("asset") == m.read("book", 1) + 101
        books(m)
        print("Sale", sold, "of", pending, "base units for", proceeds, "lamports")
        return proceeds

    budget = available = sell(partial=True)
    assert budget % 24  # Exercise the larger initial tranches.
    spent = 0
    buy = lab.damm.SWAP + " farm+"
    for turn in range(25):
        if turn in (3, 14):
            continue  # Missed turns cannot enlarge the next tranche.
        if turn == 1:
            m.clock(1199)
            m.publish(m.price(), m.price(), m.price())
            m.call(0, lab.damm.SWAP, fail="Custom(3)")
            m.clock(1200)
            available += sell()  # Remains outside this budget.
            m.publish(4 * UNIT, 5 * UNIT, 5 * UNIT)
            m.call(1, buy, fail="Custom(3)")
        m.clock(301 + turn * 900)
        if turn == 24:
            assert available > 0 and spent < budget
            budget, spent = available, 0
        slot = turn % 24
        tranche = budget // 24 + int(slot < budget % 24)
        p = m.price() // 4 * 4
        h = p // 4 * 5
        m.publish(p + 1, h, h)
        m.call(1, buy, fail="Custom(2)")
        m.publish(p, h, h)
        x, y, physical = m.bal("rx"), m.bal("ry"), m.read("x", 36)
        cap = inventory(m, m.liq("pool"))[0] // 100
        keep = FEE_DENOMINATOR - m.pool().fee_numerator
        m.call(1, buy)
        burned = x - m.bal("rx")
        spent += tranche
        available -= tranche
        assert 0 < burned == physical - m.read("x", 36) <= cap
        assert burned * p * 100 * FEE_DENOMINATOR >= tranche * UNIT * 99 * keep
        assert m.bal("ry") - y == tranche
        assert m.read("book", 9) == m.bal("proceeds") - 107 == available
        assert m.bal("asset") == m.read("book", 1) + 101
        assert m.read("book", 17) == m.now // 900 - slot
        assert m.read("book", 25) == budget and m.read("book", 41) == spent
        assert m.read("book", 33) == m.now // 900 + 1 and m.read("book", 57) == m.now
        books(m)
    print("PASS donations, 2 sales, 23 buy-and-burns, 2 missed turns and budget rollover")


def sale_depth():
    m = lab.Lab(quiet=True, claimed=True)
    m.clock(300)
    # With 90k in the launch pool a 50x test rally is needed to bind the sale depth.
    m.publish(UNIT, UNIT, UNIT // 50)
    m.call(2, lab.damm.REPRICE)
    pending = (START * 49 * 300 // 108_000) // 10
    assert m.read("book", 1) == pending
    # Use a generous filtered quote so the input limit binds, even after fees.
    price = m.price() * 98 // 100
    m.publish(price, price, price)
    cap = inventory(m, m.liq("pool"))[1] // 100
    raw = m.sp() ** 2 >> 64
    depth = cap * raw >> 64 if m.reverse else (cap << 64) // raw
    assert 0 < depth < pending
    x, y = m.bal("rx"), m.bal("ry")
    keep = FEE_DENOMINATOR - m.pool().fee_numerator
    m.call(0, lab.damm.SWAP)
    assert m.bal("rx") - x == depth
    assert m.read("book", 1) == m.bal("asset") == pending - depth
    got = y - m.bal("ry")
    assert got == m.read("book", 9) == m.bal("proceeds")
    assert got <= cap and got * UNIT * 100 * FEE_DENOMINATOR >= depth * price * 99 * keep
    books(m)
    print("PASS depth-limited sale", depth, "of", pending, "base units")


def skips():
    m = lab.Lab(quiet=True, claimed=True)
    m.clock(210)
    m.publish(UNIT, UNIT, UNIT)
    m.clock(300)  # At 90 seconds the feed remains eligible.
    m.call(2, lab.damm.REPRICE)
    first = START * 300 // 21_600_000
    assert m.read("tick", 17, 1) == first % 10 != 0
    m.trade(95_000 * SOL)
    supply = START + first
    assert inventory(m, m.liq("workPosition"))[0] * 1_000 < supply
    protected = ("pool", "workPosition", "rx", "ry", "x", "book", "working-x", "working-y")
    before = [data(m, r) for r in protected]
    dust = data(m, "tick")[18:]
    for t, p in ((600, 900_000), (720, 940_000)):
        m.clock(t)
        m.publish(p, UNIT, UNIT)
        result = m.call(2, lab.damm.REPRICE)
        assert any("inventory floor" in line for line in result.logs()) == (t == 600)
        assert [data(m, r) for r in protected] == before
        assert m.read("tick", 1) == m.now and data(m, "tick")[18:] == dust
        assert m.read("tick", 17, 1) == first % 10
        books(m)
    m.trade(170 * UNIT, sell=True)
    m.clock(840)
    m.publish(950_000, UNIT, UNIT)
    m.call(2, lab.damm.REPRICE)
    second = supply * 120 // 21_600_000
    assert first % 10 + second % 10 >= 10
    assert m.read("x", 36) == supply + second
    assert m.read("tick", 17, 1) == (first + second) % 10
    assert m.read("book", 1) == m.bal("asset") == (first + second) // 10
    books(m)
    print("PASS exact freshness, inventory skip, pause, fractional carry and no catch-up")


def observer():
    m = lab.Lab(quiet=True, claimed=True)
    m.observe(first=True)
    roles = ["payer", "price", "observations", "pool", "system"]
    ix = Instruction(lab.READER, bytes(1), [
        AccountMeta(m.keys[r], i == 0, i <= 2) for i, r in enumerate(roles)])

    def spot():
        ratio = (1 << 128, m.sp() ** 2)
        num, den = ratio if m.reverse else ratio[::-1]
        return num * UNIT // den

    initial = spot()
    last, prior = 0, initial
    intervals, rows = [], []
    peak = reference = publications = 0
    expected = bytes(520)

    def sample(t):
        nonlocal last, prior, peak, reference, publications, expected
        m.clock(t)
        before = data(m, "observations")
        m.submit(ix, "sample")
        dt = t - last
        if dt < 30:
            assert data(m, "observations") == before
        else:
            if dt > 90:
                intervals.clear()
                rows.clear()  # Keep the prior publication until the new window fills.
            else:
                intervals.append([prior] * dt)
            last, prior = t, spot()
            while sum(map(len, intervals[1:])) >= 900:
                intervals.pop(0)
            seconds = sorted(p for interval in intervals for p in interval)
            if len(seconds) >= 900:
                price = seconds[(len(seconds) - 1) // 2]
                old = peak or price
                peak = max(peak, price)
                if not reference or 20 * price <= 17 * peak:
                    reference = peak
                row = pack("<5Q", m.now, price, peak, old, reference)
                rows.insert(0, row)
                del rows[12:]
                expected = row[:32] + b"".join(rows).ljust(480, b"\0") + b"ATHREF02"
                publications += 1
        assert data(m, "price") == expected, t
        assert m.read("observations", 8) == lab.EPOCH + last
        assert m.read("observations", 16) == prior

    for t in range(90, 901, 90):
        if t == 450:
            m.clock(t)
            m.trade(10 * SOL)
        sample(t)
    high = spot()
    assert high > initial == m.read("price", 8)  # Lower median on a 450/450 tie.
    m.call(2, lab.damm.REPRICE)
    assert m.read("tick", 1) == m.now and m.read("x", 36) == START
    sample(929)
    sample(930)
    assert peak == high and reference == initial
    sample(1021)
    m.call(2, lab.damm.REPRICE, fail="Custom(1)")
    for t in range(1081, 1922, 60):
        sample(t)
    assert peak == high and reference == initial and len(rows) == 1
    m.call(2, lab.damm.REPRICE)
    assert m.read("x", 36) == START and m.read("tick", 1) == m.now

    m.clock(1951)
    m.trade(12_000 * UNIT, sell=True)
    low = spot()
    assert low * 20 < high * 17
    sample(1951)
    for dt in (61, 50, 87, 30, 75, 89, 40, 59, 81, 72, 86, 67, 84, 55, 30, 90):
        sample(last + dt)
    assert peak == reference == high and m.read("price", 8) == low
    assert len(rows) == 12 and m.read("price", 32 + 11 * 40) < m.now - 300
    burn = START * ((high - low) * 10**12 // high) * 300 // (216_000 * 10**12)
    m.call(2, lab.damm.REPRICE)
    assert m.read("x", 36) == START - burn
    books(m)
    assert publications == 20
    print("PASS observer, 45 feed comparisons, 20 publications, tie, gap, reset and capped burn")


if __name__ == "__main__":
    print("wSOL first" if lean_sale.QUOTE_FIRST else "X first")
    for name in (lab.router_file, lab.observer_file):
        print(name, sha256((lab.TEMP / name).read_bytes()).hexdigest())
    farm()
    treasury()
    sale_depth()
    skips()
    observer()

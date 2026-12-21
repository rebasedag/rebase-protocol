"""LiteSVM regression for the 3 SOL opening. Repeat with --quote-first."""
from struct import pack, unpack_from

from solders.account import Account

from damm_vm import Lab, SOL, UNIT
from phase3_invariants import books, data, spl
from keeper.damm_state import buy_amount, decode_pool, observation_due, swap_output
from keeper.protocol import Snapshot
from keeper.rates import decode_feed

BUDGET = 600_000_000
SLICE = BUDGET // 24
GIFT = 107


def publish(m, price):
    m.publish(price, 80_000, 80_000)
    rows = decode_feed(data(m, "price"), m.now)
    due = observation_due(data(m, "observations"), rows, m.now)
    return Snapshot(m.now, *rows[0][:4], due, *unpack_from("<2Q", data(m, "tick"), 1),
                    *unpack_from("<8Q", data(m, "book"), 1))


def buy(m, pool, state, amount):
    assert "buy" in state.eligible() and buy_amount(pool, state) == amount
    output = swap_output(pool, False, amount)
    assert amount * UNIT * 99 <= output * state.price * 100
    assert output <= pool.inventory()[0] // 100
    x, y, supply = m.bal("rx"), m.bal("ry"), m.read("x", 36)
    m.keeper("buy")
    assert m.bal("ry") - y == amount
    assert x - m.bal("rx") == supply - m.read("x", 36) == output
    assert m.bal("asset") == m.read("book", 1) == 0
    assert m.bal("proceeds") - GIFT == m.read("book", 9) == state.accounted - amount
    assert m.read("book", 25) == BUDGET and m.read("book", 41) == state.spent + amount
    assert m.read("book", 33) == m.now // 900 + 1 and m.read("book", 57) == m.now
    books(m)


def main():
    m = Lab(quiet=True, accepted=3 * SOL, claimed=True)
    # Back synthetic proceeds with a fixture SPL transfer so the opening pool
    # stays untouched. Only the recorded portion belongs to the buy budget.
    spl(m, BUDGET + GIFT, "proceeds", "uy")
    book = m.vm.get_account(m.k["book"])
    assert book.data == bytes([2]) + bytes(64)
    raw = book.data[:9] + pack("<Q", BUDGET) + book.data[17:]
    m.vm.set_account(m.k["book"], Account(book.lamports, raw, book.owner))
    m.clock(901)
    pool = decode_pool(m.k, data(m, "pool"), m.now)
    assert pool.quote_first == m.reverse and pool.spot == 31_666
    assert pool.depth(False) == (28_500_000, 899_999_999)
    # Lab checks rollback on failure. A miss must leave this slot available.
    miss = publish(m, 31_000)
    assert "buy" in miss.eligible() and buy_amount(pool, miss) == 0
    m.keeper("buy", fail="Custom(4)")

    state = publish(m, pool.spot)
    assert swap_output(pool, False, SLICE) == 780_260_867
    assert 780_260_867 * state.price * 100 < SLICE * UNIT * 99
    assert swap_output(pool, False, 20_000_000) == 625_296_165
    assert 625_296_165 * state.price * 100 >= 20_000_000 * UNIT * 99
    assert swap_output(pool, False, 20_091_083) == 628_123_924
    buy(m, pool, state, 20_091_083)
    origin = m.now // 900
    assert m.read("book", 17) == origin
    m.keeper("buy", fail="Custom(3)")

    # A new slot alone is insufficient. At 900 seconds the next slot still
    # gets the original share, with no catch-up from the partial purchase.
    m.clock(1800)
    assert "buy" not in publish(m, 32_500).eligible()
    m.keeper("buy", fail="Custom(3)")
    m.clock(1801)
    buy(m, decode_pool(m.k, data(m, "pool"), m.now), publish(m, 32_500), SLICE)
    assert m.read("book", 17) == origin
    print("PASS adaptive buy", "wSOL first" if m.reverse else "X first", m.compute["buy"], "CU")


if __name__ == "__main__":
    main()

"""Check real swaps between Lean finalization and adoption, before any price samples."""
import sys

if not __debug__ or "--bound" not in sys.argv or "--quote-first" in sys.argv:
    raise SystemExit("Use --bound with the local mainnet builds. SOL-only requires wSOL as token B.")

import damm_vm as lab
import lean_sale as lean
from price_continuity import due, releases


def run(split, buy, sell):
    def trade(m):
        if buy:
            m.trade(8 * lab.SOL)
        if sell:
            m.trade(1234 * lab.UNIT, sell=True)

    m = lab.Lab(quiet=True, accepted=40 * lab.SOL, contributors=split * lab.UNIT,
                claimed=True, pre_adopt=trade, fees=lean.LEAN_FEES)
    release = releases(m)
    m.observe(first=True)
    for minute in range(1, 16):
        m.clock(minute * 60)
        m.observe()
    assert "reprice" in due(m, release)
    root = m.sp()
    # The first publication establishes the reference. It cannot price
    # unobserved time retroactively. Settle the next eligible 120 seconds.
    m.keeper("reprice")
    assert m.sp() == root and m.read("x",36) == lab.START
    for minute in (16, 17):
        m.clock(minute * 60)
        m.observe()
    assert "reprice" in due(m, release)
    m.keeper("reprice")
    assert m.sp() < root and m.read("x", 36) > lab.START
    assert m.bal("asset") == (m.read("x", 36) - lab.START) // 10


if __name__ == "__main__":
    for split in (10000, 51280, 58000, 60000):
        for buy, sell in [(False, False), (True, False), (False, True), (True, True)]:
            run(split, buy, sell)
        print("PASS", split, "contributor tokens, no pre-adoption trade / buy / sell / both")

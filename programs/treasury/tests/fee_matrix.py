"""Local Lean -> DAMM -> keeper matrix. Use --bound, with optional --quote-first."""
from itertools import product
import sys

if not __debug__ or "--bound" not in sys.argv:
    raise SystemExit("Use --bound with assertions and local program binaries")

import damm_vm as lab
import lean_sale as lean
from programs.treasury.tests.lp_fees import instructions, check_claim
from price_continuity import due, releases


def run(terms):
    m = lab.Lab(quiet=True, claimed=True, accepted=40 * lab.SOL, fees=terms)
    release = releases(m)
    m.observe(first=True)
    for t in (0, 59, 60, 479, 480):
        m.clock(t)
        current = m.pool()
        assert current.fees == terms
        assert current.fee_numerator == terms.base_at(t) + current.variable_fee
        # trade() checks the keeper's predicted output and exact post-trade
        # root against the actual DAMM program, in both directions.
        m.trade(lab.SOL // 2)
        if terms.dynamic:
            assert m.pool().variable_fee > 0
        m.trade(100 * lab.UNIT, sell=True)
        if t == 60:
            # Restart the real observation window after these edge probes.
            m.observe()
    m.observe()
    for minute in range(9, 25):
        m.clock(minute * 60)
        m.observe()
    assert "reprice" in due(m, release)
    # An overnight schedule must still support a real settlement without
    # any synthetic publication or edits to the venue's pool account.
    before = m.read("x", 36)
    m.keeper("reprice")
    assert m.read("x", 36) > before
    m.trade(lab.SOL // 2)
    m.trade(100 * lab.UNIT, sell=True)
    paid = check_claim(m, instructions(m))
    assert (paid[0] == 0) == bool(terms.collect) and paid[1] > 0


def main():
    count = 0
    for only_sol, dynamic, scheduled in product((False, True), repeat=3):
        if only_sol and lean.QUOTE_FIRST:
            continue  # Lean requires SOL in B for this collection mode.
        # Nondivisible decrement, plus the minimum and maximum fixed rates.
        rate = 13_456_700 if scheduled else (100_000_000 if dynamic else 100_000)
        run(lean.form_fees(rate, start=491_000_000 if scheduled else None,
                           minutes=1440 if scheduled else 0, dynamic=dynamic,
                           sol_only=only_sol))
        count += 1
    print("PASS", count, "fee combinations, quote first", lean.QUOTE_FIRST)


if __name__ == "__main__":
    main()

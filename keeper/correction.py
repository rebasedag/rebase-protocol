"""Read-only tag 2 projection. A guard skip still requires the settlement instruction."""

from dataclasses import dataclass, replace

from .damm_state import FEE_DENOMINATOR, HIGH, LOW, Q, swap_quote, u64
from .protocol import require

SCALE = 10**12
MAX_L = (1 << 128) - 1


def amounts(intervals, supply, remainder):
    """Match RateState::integrate rounding within the last uninterrupted region."""
    exposure = 0
    burning = False
    for start, end, price, high, _, reference in intervals:
        burning = price * 10 <= high * 9
        if burning:
            rate = (high - price) * SCALE // high
        elif price > reference:
            rate = (price - reference) * SCALE // reference
        elif price * 100 >= reference * 95:
            rate = SCALE // 200
        else:
            rate = 0
        exposure += rate * (end - start)
    gross = exposure * supply // (SCALE * 10 * (6 if burning else 3) * 3600)
    require(gross < Q, "DAMM settlement overflow")
    if burning:
        return 0, 0, gross
    sale = (gross + remainder) // 10
    return gross - sale, sale, 0


@dataclass(frozen=True)
class Correction:
    amount: int
    output: int
    root: int
    add: int
    excess_a: bool


def solve(pool, x, y, sale):
    """Bisect using only passive and external L, then compare the two neighbours."""
    root, liquidity = pool.root, pool.liquidity
    input_a = pool.input_is_a(sale)
    available = (liquidity * (root - LOW) // (root * LOW) if input_a
                 else liquidity * (HIGH - root) >> 128)
    if pool.fees.collect == 1 and not input_a:
        # The distance to the upper endpoint is net B. Search gross debits.
        remaining = FEE_DENOMINATOR - pool.fee_numerator
        available = (available * FEE_DENOMINATOR + remaining - 1) // remaining

    def quote(amount):
        after, output = swap_quote(pool, sale, amount)
        # Debit the entire input even when DAMM takes its fee before the curve.
        a, b = pool.xy(x - amount, y + output) if sale else pool.xy(x + output, y - amount)
        require(LOW <= after <= HIGH and 0 <= a < Q and 0 <= b < Q,
                "invalid DAMM correction balances")
        la = (MAX_L if after == HIGH or a * after > MAX_L
              else min(MAX_L, a * after * HIGH // (HIGH - after)))
        lb = MAX_L if after == LOW else min(MAX_L, (b << 128) // (after - LOW))
        return Correction(amount, output, after, min(la, lb), la > lb)

    lo, hi = 0, min(available, x if sale else y)
    while hi - lo > 1:
        mid = (hi + lo) // 2
        if quote(mid).excess_a == input_a:
            lo = mid
        else:
            hi = mid
    plan = max((quote(lo), quote(hi)), key=lambda p: p.add)
    if not plan.output or plan.root in (LOW, HIGH):
        # At either endpoint a nonzero receipt leaves the opposite leg idle.
        plan = quote(0)
    require(0 < plan.add < MAX_L, "invalid DAMM correction deposit")
    return plan


def projection(pool, work, supply, tick, intervals, history, published, high):
    """Use verified history, position inventory and tracked dust only."""
    require(u64(history, 8) == published and 10 <= history[32] <= 30
            and 30 <= history[41] <= 90, "invalid DAMM price guard history")
    deposit, sale, burn = amounts(intervals, supply, tick.remainder)
    if not (deposit or sale or burn):
        return dict(status="no_change")
    if not burn and max(pool.spot, u64(history, 16), u64(history, 33)) * 10 <= high * 9:
        return dict(status="mint_price_guard")
    x, y = pool.inventory(work)
    floor = (supply + 999) // 1000
    if burn and x - burn < floor:
        return dict(status="burn_floor")
    y += tick.dust_y
    if not y and pool.root != (HIGH if pool.quote_first else LOW):
        return dict(status="no_sol")
    x += deposit - burn + tick.dust_x
    require(x < Q and y < Q, "DAMM working inventory overflow")
    market = replace(pool, liquidity=pool.liquidity - work)
    plan = solve(market, x, y, not burn)
    projected = replace(market, root=plan.root)
    if not 0 < projected.spot < Q:
        return dict(status="projected_price_guard")
    if burn and projected.inventory(plan.add)[0] < floor:
        return dict(status="post_deposit_floor")
    return dict(status="burn" if burn else "mint", depositX=deposit, treasuryX=sale, burnX=burn,
                correctionInput=plan.amount, correctionOutput=plan.output, projectedSpot=projected.spot)

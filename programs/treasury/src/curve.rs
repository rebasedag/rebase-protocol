//! Integer-only concentrated DAMM v2 math. L and sqrt(price) use Q64.64.
//! The native swap direction determines whether the venue charges input or output.
//! No price, swap size or LP share count is supplied by the transaction.
use super::*;
use venue_fees::{Fees, SCALE};
pub const LOW: u128 = 4_295_048_016;
pub const HIGH: u128 = 79226673521066979257578248091;
const MASK: u128 = u64::MAX as u128;

// Exact two-limb product. The intermediate sums fit because each limb is 64 bits.
pub(crate) fn wide(a: u128, b: u128) -> (u128, u128) {
    let (a0, a1) = (a & MASK, a >> 64);
    let (b0, b1) = (b & MASK, b >> 64);
    let p = a0 * b0;
    let m = a1 * b0 + (p >> 64);
    let n = a0 * b1 + (m & MASK);
    (a1 * b1 + (m >> 64) + (n >> 64), (n << 64) | (p & MASK))
}

// One base-2^64 quotient digit of (r*2^64 + limb)/d, where r < d and
// d has its high bit set. The estimate can overshoot by at most two.
// Once the subtraction is nonnegative its remainder fits exactly in 128 bits.
#[inline(always)]
fn digit(r: u128, limb: u128, d: u128) -> (u128, u128) {
    let head = d >> 64;
    let mut q = (r / head).min(MASK);
    let mut rest = r - q * head;
    for _ in 0..2 {
        if rest > MASK || q * (d & MASK) <= ((rest << 64) | limb) {
            break;
        }
        q -= 1;
        rest += head;
    }
    (q, ((rest << 64) | limb).wrapping_sub(q * (d & MASK)))
}

#[inline(never)]
pub(crate) fn divide((h, l): (u128, u128), d: u128) -> Result<(u128, u128), E> {
    require(h < d, MATH)?;
    if h == 0 {
        return Ok((l / d, l % d));
    }
    let n = d.leading_zeros();
    let upper = if n == 0 {
        h
    } else {
        (h << n) | (l >> (128 - n))
    };
    let lower = l << n;
    let divisor = d << n;
    let (a, r) = digit(upper, lower >> 64, divisor);
    let (b, r) = digit(r, lower & MASK, divisor);
    Ok(((a << 64) | b, r >> n))
}

// ceil(s * l / (l + n * s)), with s already bounded by Pool::solve.
#[inline(always)]
fn sell_price(l: u128, s: u128, n: u64) -> Result<u128, E> {
    if let Some(den) = (n as u128).checked_mul(s).and_then(|v| l.checked_add(v)) {
        let (p, r) = divide(wide(s, l), den)?;
        p.checked_add(u128::from(r != 0)).ok_or(MATH)
    } else {
        wide_sell_price(l, s, n)
    }
}

#[cold]
#[inline(never)]
fn wide_sell_price(l: u128, s: u128, n: u64) -> Result<u128, E> {
    // D = l + n*s is at least 2^128 here and below 2^160 even with carry.
    // Shift N = s*l and D by 32 bits to reuse the two-limb divider.
    const _: () = assert!(HIGH <= (u32::MAX as u128) << 64);
    const TAIL: u128 = u32::MAX as u128;
    let (dh, dl) = wide(n as u128, s);
    let (dl, carry) = dl.overflowing_add(l);
    let dh = dh + u128::from(carry);
    let (nh, nl) = wide(s, l);
    let (q, r) = divide((nh >> 32, (nh << 96) | (nl >> 32)), (dh << 96) | (dl >> 32))?;

    // N - q*D = (r << 32) + N_tail - q*D_tail. The truncated denominator
    // with its tail cleared still exceeds l, so q <= s < 2^96. Thus the
    // correction fits u128 and is smaller than D. The ceiling is q or q+1.
    let correction = q * (dl & TAIL);
    let round_up = (r, nl & TAIL) > (correction >> 32, correction & TAIL);
    Ok(q + u128::from(round_up))
}

fn narrow(v: u128) -> Result<u64, E> {
    u64::try_from(v).map_err(|_| MATH)
}
fn x_between(l: u128, s: u128, t: u128) -> Result<u64, E> {
    require(t >= s && s >= LOW, MATH)?;
    narrow(divide(wide(l, t - s), t)?.0 / s)
}
fn y_between(l: u128, s: u128, t: u128) -> Result<u64, E> {
    narrow(wide(l, t.checked_sub(s).ok_or(MATH)?).0)
}
pub fn inventory(l: u128, s: u128) -> Result<(u64, u64), E> {
    Ok((x_between(l, s, HIGH)?, y_between(l, LOW, s)?))
}
fn x_liq(x: u64, s: u128) -> u128 {
    // Saturating is only for comparing two candidate sides of the deposit.
    // The winning side must fit, otherwise settlement is rejected.
    if s >= HIGH {
        return u128::MAX;
    }
    (x as u128)
        .checked_mul(s)
        .and_then(|xs| divide(wide(xs, HIGH), HIGH - s).ok())
        .map_or(u128::MAX, |v| v.0)
}
fn y_liq(y: u64, s: u128) -> u128 {
    divide((y as u128, 0), s - LOW).map_or(u128::MAX, |v| v.0)
}

/// Largest same-price deposit supported by both rounded withdrawal amounts.
pub fn supported(x: u64, y: u64, s: u128) -> Result<u128, E> {
    require((LOW..=HIGH).contains(&s), MATH)?;
    let l = x_liq(x, s).min(y_liq(y, s));
    require(l > 0 && l < u128::MAX, E::Custom(23))?;
    Ok(l)
}

#[derive(Debug, Copy, Clone)]
pub struct Pool {
    pub l: u128,
    pub s: u128,
    pub fees: Fees,
}
impl Pool {
    pub fn depth(&self, sale: bool) -> Result<(u64, u64), E> {
        let (x, y) = inventory(self.l, self.s)?;
        let (h, l) = wide(self.s, self.s);
        require(h <= MASK, MATH)?;
        depth_limits(sale, if sale { y } else { x }, (h << 64) | (l >> 64))
    }
}

#[derive(Debug, Copy, Clone)]
pub struct Plan {
    pub amount: u64,
    pub price: u128,
    pub output: u64,
    pub x: u64,
    pub y: u64,
    pub add: u128,
    excess_x: bool,
}

impl Pool {
    // Native A/B order. The same exact-in math serves treasury trades and LP swaps.
    #[inline(never)]
    pub(crate) fn swap_output(self, sell: bool, n: u64) -> Result<(u128, u64), E> {
        let Self { l, s, fees } = self;
        // DAMM rounds the fee up. Keep the full input in the inventory
        // accounting, even when the curve only receives the net amount.
        let net = |raw: u64| {
            narrow(u128::from(raw) * u128::from(SCALE - fees.numerator) / u128::from(SCALE))
        };
        let on_input = fees.only_b && !sell;
        let n = if on_input { net(n)? } else { n };
        let (price, gross) = if sell {
            let p = sell_price(l, s, n)?;
            (p, y_between(l, p, s)?)
        } else {
            let p = s.checked_add(divide((n as u128, 0), l)?.0).ok_or(MATH)?;
            (p, x_between(l, s, p)?)
        };
        require((LOW..=HIGH).contains(&price), E::Custom(23))?;
        let output = if on_input { gross } else { net(gross)? };
        Ok((price, output))
    }
    #[inline(never)]
    fn quote(self, x: u64, y: u64, sell: bool, n: u64) -> Result<Plan, E> {
        let (price, output) = self.swap_output(sell, n)?;
        let (a, b) = if sell {
            (
                x.checked_sub(n).ok_or(MATH)?,
                y.checked_add(output).ok_or(MATH)?,
            )
        } else {
            (
                x.checked_add(output).ok_or(MATH)?,
                y.checked_sub(n).ok_or(MATH)?,
            )
        };
        let (lx, ly) = (x_liq(a, price), y_liq(b, price));
        Ok(Plan {
            amount: n,
            price,
            output,
            x: a,
            y: b,
            add: lx.min(ly),
            excess_x: lx > ly,
        })
    }

    // Removing the working LP leaves passive + third-party liquidity.
    // Rebalance until both legs support the same deposit. Compare neighbours
    // at the crossing, rounding toward the smaller swap on a tie.
    pub fn solve(self, x: u64, y: u64, sell: bool) -> Result<Plan, E> {
        let Self { l, s, .. } = self;
        require(l > 0 && (LOW..=HIGH).contains(&s), E::Custom(23))?;
        let available = if sell {
            // The full-range distance to the floor can exceed u64 even
            // for ordinary LPs. The trade itself is bounded by available X.
            x_between(l, LOW, s).unwrap_or(u64::MAX)
        } else {
            y_between(l, s, HIGH).unwrap_or(u64::MAX)
        };
        // A B-to-A quote in OnlyB mode pays the fee before entering the curve.
        let available = if self.fees.only_b && !sell {
            (u128::from(available) * u128::from(SCALE))
                .div_ceil(u128::from(SCALE - self.fees.numerator))
                .min(u128::from(u64::MAX)) as u64
        } else {
            available
        };
        let mut hi = available.min(if sell { x } else { y });
        let mut lo = 0;
        while hi - lo > 1 {
            let mid = lo + (hi - lo) / 2;
            if self.quote(x, y, sell, mid)?.excess_x == sell {
                lo = mid
            } else {
                hi = mid
            }
        }
        let left = self.quote(x, y, sell, lo)?;
        let right = self.quote(x, y, sell, hi)?;
        let mut plan = if left.add >= right.add { left } else { right };
        // No value can cross if the optimal swap is below the fee/output
        // quantum, or the opening pool still has no quote inventory.
        if plan.output == 0
            || (plan.price == LOW && plan.y != 0)
            || (plan.price == HIGH && plan.x != 0)
        {
            plan = self.quote(x, y, sell, 0)?;
        }
        require(plan.add > 0 && plan.add < u128::MAX, E::Custom(23))?;
        Ok(plan)
    }
}
#[cfg(test)]
mod tests {
    use super::*;
    #[test]
    fn limb_division_inverts_wide_products() {
        let mut n = 0x9274c587a91ae20f12249f17u128;
        for i in 1..=10000 {
            let mut next = || {
                n = n
                    .wrapping_mul(6364136223846793005)
                    .wrapping_add(1442695040888963407);
                n
            };
            let d = (next() >> (i % 128)).max(1);
            let q = next();
            let r = next() % d;
            let (h, l) = wide(d, q);
            let (l, c) = l.overflowing_add(r);
            assert_eq!(divide((h + u128::from(c), l), d), Ok((q, r)));
        }
        assert_eq!(divide((1, 0), 1), Err(MATH));
    }

    #[test]
    fn sell_price_rounds_across_denominator_carry() {
        // The middle denominator is exactly 2^128. Only the addition overflows.
        let s = 1u128 << 65;
        let n = 1u64 << 62;
        let l = 1u128 << 127;
        assert_eq!(sell_price(l - 1, s, n), Ok(s / 2));
        assert_eq!(sell_price(l, s, n), Ok(s / 2));
        assert_eq!(sell_price(l + 1, s, n), Ok(s / 2 + 1));

        // Nonzero discarded bits on both sides. At l = n*s the exact price
        // is s/2 even though division of the shifted values has a remainder.
        let (s, n) = (s + 2, n + 1);
        let l = n as u128 * s;
        assert_eq!(sell_price(l - 1, s, n), Ok(s / 2));
        assert_eq!(sell_price(l, s, n), Ok(s / 2));
        assert_eq!(sell_price(l + 1, s, n), Ok(s / 2 + 1));
    }

    #[test]
    fn sell_price_is_the_least_integer_covering_the_ratio() {
        fn check(l: u128, s: u128, n: u64) {
            let p = sell_price(l, s, n).unwrap();
            assert!((1..=s).contains(&p));
            // Rearrange k*(l + n*s) >= s*l without constructing the denominator.
            // If k*n exceeds u128 it already exceeds l.
            let covers =
                |k: u128| (k.checked_mul(n as u128)).is_none_or(|kn| wide(kn, s) >= wide(l, s - k));
            assert!(covers(p) && !covers(p - 1), "l={l} s={s} n={n} p={p}");
        }
        check(u128::MAX, HIGH, u64::MAX);
        check(1, HIGH, u64::MAX);
        check(u128::MAX, LOW, 0);
        let mut seed = 0xabce3f12471345d8u128;
        let mut next = || {
            seed = seed
                .wrapping_mul(6364136223846793005)
                .wrapping_add(1442695040888963407);
            seed
        };
        for i in 0..10_000 {
            let l = next().max(1);
            let s = (next() >> 32).clamp(LOW, HIGH);
            let n = (next() as u64) >> (i % 64);
            check(l, s, n);
        }
    }

    #[test]
    fn sell_search_survives_a_wide_midpoint() {
        let pool = Pool {
            l: 112_000_000 << 64,
            s: 2048 << 64,
            fees: Fees {
                numerator: 3_000_000,
                only_b: false,
            },
        };
        let x = 20_000_000_000_000_000u64;
        assert!(u128::from(x / 2).checked_mul(pool.s).is_none());
        let p = pool.solve(x, 22_708_224_000_000, true).unwrap();
        // Reference from unbounded integer division at the two crossing inputs.
        assert_eq!(p.amount, 3_307_184_048);
        assert_eq!(p.price, 624_700_997_263_543_263);
        assert_eq!(p.output, 228_684_090_485);
        assert_eq!(p.add, 12_494_017_878_521_092_295_113_884_387_133_991);
    }

    #[test]
    fn no_swap_at_launch() {
        let p = Pool {
            l: LOW * 1_000_000,
            s: LOW,
            fees: Fees {
                numerator: 3_000_000,
                only_b: false,
            },
        }
        .solve(50_000, 0, true)
        .unwrap();
        assert_eq!((p.amount, p.output, p.price), (0, 0, LOW));
        assert_eq!(inventory(p.add, LOW).unwrap(), (49_999, 0));
    }
}

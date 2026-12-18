//! The observer publishes filtered prices. DAMM settlements use the chain
//! clock and the last committed tick. Keepers cannot specify rates or amounts.
use super::*;

const MINT_WINDOW: u64 = 3 * 3600;
const BURN_WINDOW: u64 = 6 * 3600;
#[cfg(feature = "damm-v2")]
const MIN_INTERVAL: u64 = 120;
const MAX_ELAPSED: u64 = 300;
const SCALE: u128 = 1_000_000_000_000;
const MINT_DIVISOR: u128 = 10 * MINT_WINDOW as u128 * SCALE;
const BURN_DIVISOR: u128 = 10 * BURN_WINDOW as u128 * SCALE;
const INVALID: E = E::InvalidAccountData;
#[cfg(any(test, not(feature = "damm-v2")))]
const BIN_STEP: u128 = SCALE * GRID_BPS as u128 / 10_000;
#[cfg(any(test, not(feature = "damm-v2")))]
const PARTS_PER_BIN: u128 = 1_000_000_000;
#[cfg(any(test, not(feature = "damm-v2")))]
const PART: u128 = BIN_STEP / PARTS_PER_BIN;
const PAUSE: u8 = 0;
const EXPAND: u8 = 1;
const CONTRACT: u8 = 2;

// Only the fractional price change left after stepping whole bins. The
// supply change has already settled and can never be applied twice.
#[derive(Clone, Copy, Default, Debug, PartialEq)]
pub struct Fraction {
    excess: u64,
    side: u8,
    bin: u8,
}

#[cfg(any(test, not(feature = "damm-v2")))]
impl Fraction {
    fn valid(self) -> bool {
        self == Self::default()
            || (self.excess > 0
                && u128::from(self.excess) < PARTS_PER_BIN
                && matches!(self.side, EXPAND | CONTRACT)
                && usize::from(self.bin) < BIN_COUNT)
    }
}

#[derive(Clone, Default, Debug, PartialEq)]
pub struct RateState {
    last: u64,
    pub high: u64,
    pub(super) sale_remainder: u8,
    #[cfg(not(feature = "damm-v2"))]
    request: Key,
    #[cfg(not(feature = "damm-v2"))]
    requested: u64,
    pub fraction: Fraction,
}

#[cfg(not(feature = "damm-v2"))]
pub fn request_interval(pid: &Key, accounts: &[AccountInfo], now: u64) -> ProgramResult {
    let [state, rest @ ..] = accounts else {
        return Err(E::NotEnoughAccountKeys);
    };
    require(*state.key == derived(pid, b"tick"), E::InvalidSeeds)?;
    record(pid, state, TICK_LEN)?;
    require(
        !rest.iter().any(|acc| acc.key == state.key),
        E::InvalidArgument,
    )?;
    let mut plan = RateState::load(state)?;
    require(
        plan.last != 0 && plan.last <= now && plan.requested == 0,
        E::Custom(3),
    )?;
    plan.request = randomness::request(pid, rest, plan.last)?;
    plan.requested = now;
    plan.commit(state, plan.last)
}

fn number(bytes: &[u8], i: usize) -> Result<u64, E> {
    Ok(u64::from_le_bytes(
        bytes
            .get(i..i + 8)
            .ok_or(INVALID)?
            .try_into()
            .map_err(|_| INVALID)?,
    ))
}

impl RateState {
    pub fn load(state: &AccountInfo) -> Result<Self, E> {
        let b = state.try_borrow_data()?;
        require(
            b.len() == TICK_LEN && b[0] == if cfg!(feature = "damm-v2") { 5 } else { 4 },
            INVALID,
        )?;
        let r = Self {
            last: number(&b, 1)?,
            high: number(&b, 9)?,
            sale_remainder: b[17],
            #[cfg(not(feature = "damm-v2"))]
            request: Key::new_from_array(b[18..50].try_into().map_err(|_| INVALID)?),
            #[cfg(not(feature = "damm-v2"))]
            requested: number(&b, 50)?,
            #[cfg(not(feature = "damm-v2"))]
            fraction: Fraction {
                excess: number(&b, 58)?,
                side: b[66],
                bin: b[67],
            },
            #[cfg(feature = "damm-v2")]
            fraction: Fraction::default(),
        };
        require(
            r.sale_remainder < 10 && (r.last != 0 || b[1..].iter().all(|v| *v == 0)),
            INVALID,
        )?;
        #[cfg(not(feature = "damm-v2"))]
        require(
            (r.requested == 0) == (r.request == Key::default())
                && (r.requested == 0 || r.requested >= r.last)
                && r.fraction.valid()
                && (r.high != 0 || r.fraction == Fraction::default())
                && {
                    #[cfg(feature = "range-lab")]
                    {
                        b[68] <= POSITIONS && b[69] < b[68].max(1) && b[70..74] == [0; 4]
                    }
                    #[cfg(not(feature = "range-lab"))]
                    {
                        b[68..74] == [0; 6]
                    }
                },
            INVALID,
        )?;
        Ok(r)
    }

    pub fn commit(&self, state: &AccountInfo, now: u64) -> ProgramResult {
        let mut b = state.try_borrow_mut_data()?;
        b[1..9].copy_from_slice(&now.to_le_bytes());
        b[9..17].copy_from_slice(&self.high.to_le_bytes());
        b[17] = self.sale_remainder;
        #[cfg(not(feature = "damm-v2"))]
        {
            b[18..50].copy_from_slice(self.request.as_ref());
            b[50..58].copy_from_slice(&self.requested.to_le_bytes());
            b[58..66].copy_from_slice(&self.fraction.excess.to_le_bytes());
            b[66] = self.fraction.side;
            b[67] = self.fraction.bin;
        }

        Ok(())
    }

    #[cfg(any(test, not(feature = "damm-v2")))]
    pub fn target(&mut self, old: i32, before: u64, after: u64) -> Result<Option<i32>, E> {
        require(
            (0..BIN_COUNT as i32).contains(&old) && after > 0,
            E::Custom(20),
        )?;
        let carried = core::mem::take(&mut self.fraction);
        // Minting into an exhausted X side can replenish inventory but
        // there's no positive pre-mint ratio from which to derive a move.
        if before == 0 || before == after {
            return Ok(Some(old));
        }
        let (side, step) = if before < after {
            (EXPAND, -1)
        } else {
            (CONTRACT, 1)
        };
        let extra = if carried.side == side && i32::from(carried.bin) == old {
            u128::from(carried.excess) * PART
        } else {
            0
        };
        // Represent both directions by a factor >= 1. Bounded by u64::MAX
        // times 1.005e12. The loop exits within the 70-bin position.
        let mut factor =
            u128::from(before.max(after)) * (SCALE + extra) / u128::from(before.min(after));
        let mut target = old;
        while factor >= SCALE + BIN_STEP {
            target += step;
            if !(0..BIN_COUNT as i32).contains(&target) {
                return Ok(None);
            }
            factor = factor * 10_000 / (10_000 + u128::from(GRID_BPS));
        }
        if factor >= SCALE + PART {
            self.fraction = Fraction {
                excess: ((factor - SCALE) / PART) as u64,
                side,
                bin: target as u8,
            };
        }
        Ok(Some(target))
    }

    #[cfg(feature = "damm-v2")]
    fn check_interval(&self, now: u64) -> ProgramResult {
        require(
            self.last != 0 && now.saturating_sub(self.last) >= MIN_INTERVAL,
            E::Custom(3),
        )
    }

    #[cfg(feature = "damm-v2")]
    pub fn settle(
        &mut self,
        supply: u64,
        obs: &Observation,
        feed: &AccountInfo,
        now: u64,
    ) -> Result<(u64, u64, u64), E> {
        self.check_interval(now)?;
        require(obs.high >= self.high, E::Custom(1))?;
        self.integrate(supply, &feed.try_borrow_data()?, now)
    }

    #[cfg(not(feature = "damm-v2"))]
    pub fn settle(
        &mut self,
        supply: u64,
        obs: &Observation,
        feed: &AccountInfo,
        request: &AccountInfo,
        now: u64,
    ) -> Result<(u64, u64, u64), E> {
        require(self.requested != 0 && obs.high >= self.high, E::Custom(1))?;
        let wait = randomness::delay(request, &self.request)?;
        require(
            now >= self.requested.checked_add(wait).ok_or(MATH)?,
            E::Custom(3),
        )?;
        let result = self.integrate(supply, &feed.try_borrow_data()?, now)?;
        self.requested = 0;
        self.request = Key::default();
        Ok(result)
    }

    // Each sample's rate takes effect at its own timestamp, never backwards.
    // Accumulate fractional exposure first; round only on the final SPL mint/burn.
    fn integrate(&mut self, supply: u64, feed: &[u8], now: u64) -> Result<(u64, u64, u64), E> {
        require(
            feed.len() == PRICE_LEN && &feed[512..] == LIVE_TAG && feed[..32] == feed[32..64],
            INVALID,
        )?;
        let start = self.last.max(now.saturating_sub(MAX_ELAPSED));
        if start != self.last {
            self.fraction = Fraction::default();
        }
        let mut previous = 0;
        let mut previous_high = 0;
        let mut previous_reference = 0;
        let mut exposure = 0u128;
        let mut side = PAUSE;
        let mut seen = false;
        for i in (1..=12).rev() {
            let offset = 32 + (i - 1) * 40;
            let row = &feed[offset..offset + 40];
            let at = number(row, 0)?;
            if at == 0 {
                require(previous == 0 && row == [0; 40], INVALID)?;
                continue;
            }
            let p = number(row, 8)?;
            let h = number(row, 16)?;
            let prior = number(row, 24)?;
            // The oldest retained sample can be mid-rally. Later samples must
            // carry its reference until a filtered drawdown reaches 15%.
            let reference = number(row, 32)?;
            let (price, high) = (u128::from(p), u128::from(h));
            let reset = price * 100 <= high * 85;
            let valid_reference = if reset {
                reference == h
            } else {
                previous == 0 || reference == previous_reference
            };
            require(
                at <= now
                    && p != 0
                    && prior != 0
                    && h == prior.max(p)
                    && reference != 0
                    && reference <= prior
                    && valid_reference
                    && (previous == 0
                        || (at > previous
                            && (30..=90).contains(&(at - previous))
                            && prior == previous_high)),
                INVALID,
            )?;
            previous = at;
            previous_high = h;
            previous_reference = reference;
            let end = if i == 1 {
                now
            } else {
                number(feed, offset - 40)?
            };
            require(end >= at && end - at <= 90, INVALID)?;
            if end <= start {
                continue;
            }
            let from = at.max(start);
            let next = if price * 100 <= high * 90 {
                CONTRACT
            } else if price * 100 >= u128::from(reference) * 95 {
                EXPAND
            } else {
                PAUSE
            };
            if (!seen && from > start) || self.fraction.side != next {
                self.fraction = Fraction::default();
            }
            // Even a short pause cancels any unsettled movement.
            seen = true;
            if next != side {
                exposure = 0;
                side = next;
            }
            if side == CONTRACT {
                exposure += (high - price) * SCALE / high * u128::from(end - from);
            } else if side == EXPAND && p > reference {
                // Bound exposure by u64::MAX * SCALE * MAX_ELAPSED (< 2^113).
                let base = u128::from(reference);
                exposure += (price - base) * SCALE / base * u128::from(end - from);
            } else if side == EXPAND {
                // 0.1% per 6h equals a 0.5% gain at the 1/10, 3h divisor.
                // Keep the same exposure units across both mint rates.
                exposure += (SCALE / 200) * u128::from(end - from);
            }
        }
        require(seen && previous_high >= self.high && previous > 0, INVALID)?;
        self.high = previous_high;
        let burning = side == CONTRACT;
        let divisor = if burning { BURN_DIVISOR } else { MINT_DIVISOR };
        let s = u128::from(supply);
        let units = (exposure / divisor)
            .checked_mul(s)
            .ok_or(MATH)?
            .checked_add((exposure % divisor) * s / divisor)
            .ok_or(MATH)?;
        let amount = u64::try_from(units).map_err(|_| MATH)?;
        if burning {
            return Ok((0, 0, amount));
        }
        let split = amount % 10 + u64::from(self.sale_remainder);
        let sale = amount / 10 + split / 10;
        self.sale_remainder = (split % 10) as u8;
        Ok((amount - sale, sale, 0))
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[cfg(feature = "damm-v2")]
    #[test]
    fn permissionless_interval_uses_only_committed_time() {
        let mut state = RateState::default();
        assert!(state.check_interval(500).is_err());
        state.last = 400;
        for now in [0, 399, 400, 519] {
            assert_eq!(state.check_interval(now), Err(E::Custom(3)));
        }
        for now in [520, 521, 10000] {
            assert_eq!(state.check_interval(now), Ok(()));
        }
        state.last = u64::MAX - 1;
        assert!(state.check_interval(u64::MAX).is_err());
    }

    // Chronological (timestamp, price, high, prior high, mint reference).
    fn quote(rows: &[(u64, u64, u64, u64, u64)]) -> [u8; PRICE_LEN] {
        let mut data = [0; PRICE_LEN];
        for (pos, &(at, p, h, prior, reference)) in rows.iter().rev().enumerate() {
            let start = 32 + 40 * pos;
            for (i, w) in [at, p, h, prior, reference].iter().enumerate() {
                data[start + 8 * i..start + 8 * i + 8].copy_from_slice(&w.to_le_bytes());
            }
        }
        data.copy_within(32..64, 0);
        data[512..].copy_from_slice(LIVE_TAG);
        data
    }

    #[test]
    fn rates_follow_real_seconds_and_stop_at_direction_change() {
        // 7.5% per 6h for 120s, then 6% per 6h for 180s.
        let mut state = RateState {
            last: 100,
            ..Default::default()
        };
        let feed = quote(&[
            (100, 25, 100, 100, 100),
            (160, 25, 100, 100, 100),
            (220, 40, 100, 100, 100),
            (280, 40, 100, 100, 100),
            (340, 40, 100, 100, 100),
        ]);
        assert_eq!(
            state.integrate(600_000_000, &feed, 400),
            Ok((0, 0, 550_000))
        );
        let flip = quote(&[
            (100, 104, 104, 100, 100),
            (160, 104, 104, 104, 100),
            (220, 94, 104, 104, 100),
        ]);
        assert_eq!(state.integrate(360_000_000, &flip, 280), Ok((0, 0, 0)));
    }

    #[test]
    fn sub_bin_changes_accumulate_without_reissuing_supply() {
        let mut plan = RateState::default();
        let step = u64::from(GRID_BPS);
        let (x, y) = (100_000, 100_000 + 6 * step);
        assert_eq!(plan.target(35, x, y), Ok(Some(35)));
        assert_eq!(
            plan.fraction,
            Fraction {
                excess: 600_000_000,
                side: EXPAND,
                bin: 35
            }
        );
        let prior = plan.clone();
        assert_eq!(plan.target(35, x, y), Ok(Some(34)));
        assert!(plan.fraction.valid() && plan.fraction.bin == 34);
        // No carry through an intervening trade, a reversal, an empty
        // side or a target beyond the program's position.
        plan = prior.clone();
        assert_eq!(plan.target(34, x, y), Ok(Some(34)));
        assert_eq!(plan.fraction.excess, 600_000_000);
        assert_eq!(plan.target(34, y, x), Ok(Some(34)));
        assert_eq!(plan.target(34, y, x), Ok(Some(35)));
        assert_eq!(plan.target(35, 0, x), Ok(Some(35)));
        assert_eq!(plan.fraction, Fraction::default());
        assert_eq!(plan.target(69, y + step * 10, x), Ok(None));
        assert_eq!(plan.target(0, 1, u64::MAX), Ok(None));
        assert_eq!(plan.fraction, Fraction::default());
        assert!(plan.target(0, 1, 0).is_err());
        plan = prior;
        plan.last = 100;
        let feed = quote(&[(110, 120, 120, 120, 100)]);
        plan.integrate(1_000_000, &feed, 170).unwrap();
        assert_eq!(plan.fraction, Fraction::default());
    }

    #[test]
    fn exact_steps_and_fraction_limits() {
        let mut plan = RateState::default();
        let input = 10_000;
        let output = input + u64::from(GRID_BPS);
        assert_eq!(plan.target(35, input, output), Ok(Some(34)));
        assert_eq!(plan.fraction, Fraction::default());
        assert_eq!(plan.target(34, output, input), Ok(Some(35)));
        assert_eq!(plan.fraction, Fraction::default());
        for (excess, side, bin) in [
            (0, 1, 0),
            (1, 0, 0),
            (1, 3, 4),
            (1, 2, 70),
            (1_000_000_000, 1, 1),
        ] {
            assert!(!Fraction { excess, side, bin }.valid());
        }
    }

    #[test]
    fn consecutive_highs_keep_the_original_gain() {
        let mut r = RateState {
            last: 100,
            ..Default::default()
        };
        // Two successive 3% highs yield +3%, then +6.09% against one reference.
        let path = quote(&[
            (100, 10300, 10300, 10000, 10000),
            (160, 10609, 10609, 10300, 10000),
        ]);
        assert_eq!(
            r.integrate(1_800_000_000, &path, 220),
            Ok((81_810, 9_090, 0))
        );
        // A flat high continues at 2% per 3 hours beyond the original hour.
        let flat = quote(&[(4000, 120, 120, 120, 100), (4060, 120, 120, 120, 100)]);
        let mut state = RateState {
            last: 4000,
            ..Default::default()
        };
        assert_eq!(
            state.integrate(900_000_000, &flat, 4120),
            Ok((180_000, 20_000, 0))
        );
    }

    #[test]
    fn pause_then_reset_and_burn_on_the_full_drop() {
        let mut r = RateState {
            last: 100,
            ..Default::default()
        };
        // A pullback from the running high still uses the previous confirmed high.
        let down = quote(&[(100, 114, 120, 120, 100), (160, 114, 120, 120, 100)]);
        assert_eq!(
            r.integrate(900_000_000, &down, 220),
            Ok((126_000, 14_000, 0))
        );
        // A dip just short of 10% does not reset. Recovering to the high resumes mints.
        let rebound = quote(&[(100, 109, 120, 120, 100), (160, 120, 120, 120, 100)]);
        assert_eq!(
            r.integrate(900_000_000, &rebound, 220),
            Ok((130_500, 14_500, 0))
        );
        // At exactly -10% burn, but do not reset until -15%.
        let reset = quote(&[(100, 120, 120, 120, 100), (160, 108, 120, 120, 100)]);
        assert_eq!(r.integrate(900_000_000, &reset, 220), Ok((0, 0, 25_000)));
        let deeper = quote(&[(100, 96, 120, 120, 120)]);
        assert_eq!(r.integrate(900_000_000, &deeper, 160), Ok((0, 0, 50_000)));
        let recovered = quote(&[
            (100, 102, 120, 120, 120),
            (160, 119, 120, 120, 120),
            (220, 120, 120, 120, 120),
        ]);
        assert_eq!(
            r.integrate(900_000_000, &recovered, 280),
            Ok((4_500, 500, 0))
        );
        let breakout = quote(&[(100, 126, 126, 120, 120), (160, 126, 126, 126, 120)]);
        assert_eq!(
            r.integrate(900_000_000, &breakout, 220),
            Ok((45_000, 5_000, 0))
        );
    }

    #[test]
    fn one_rally_keeps_one_denominator_until_fifteen_percent_down() {
        let mut r = RateState {
            last: 100,
            ..Default::default()
        };
        let path = quote(&[
            (100, 110, 110, 100, 100),
            (160, 103, 110, 110, 100),
            (220, 113, 113, 110, 100),
            (280, 120, 120, 113, 100),
            (340, 112, 120, 120, 100),
        ]);
        // 60 seconds each at 1%, 0.3%, 1.3%, 2%, 1.2% of supply per 3h.
        assert_eq!(r.integrate(180_000_000, &path, 400), Ok((52_200, 5_800, 0)));
        r.last = 400;
        let peak = quote(&[(400, 130, 130, 120, 100), (460, 127, 130, 130, 100)]);
        assert_eq!(r.integrate(180_000_000, &peak, 520), Ok((51_300, 5_700, 0)));
        r.last = 520;
        let correction = quote(&[(520, 118, 130, 130, 100), (580, 117, 130, 130, 100)]);
        assert_eq!(
            r.integrate(180_000_000, &correction, 640),
            Ok((0, 0, 5_000))
        );
        r.last = 640;
        let reset = quote(&[(640, 1106, 1300, 1300, 1000), (700, 1105, 1300, 1300, 1300)]);
        assert_eq!(r.integrate(180_000_000, &reset, 760), Ok((0, 0, 14_961)));
    }

    #[test]
    fn band_includes_both_endpoints_and_combines_with_breakout_time() {
        let mut r = RateState {
            last: 100,
            ..Default::default()
        };
        let path = quote(&[
            (100, 95, 100, 100, 100),
            (160, 100, 100, 100, 100),
            (220, 101, 101, 100, 100),
        ]);
        assert_eq!(r.integrate(180_000_000, &path, 280), Ok((1_800, 200, 0)));
    }

    #[test]
    fn pause_clears_elapsed_time_and_bin_dust_even_on_a_round_trip() {
        for (active, high, side, expected) in [
            (104, 104, EXPAND, (18_000, 2_000, 0)),
            (90, 100, CONTRACT, (0, 0, 25_000)),
        ] {
            let mut r = RateState {
                last: 100,
                fraction: Fraction {
                    excess: 123,
                    side,
                    bin: 35,
                },
                sale_remainder: 3,
                ..Default::default()
            };
            let feed = quote(&[
                (100, active, high, high, 100),
                (160, 94, high, high, 100),
                (220, active, high, high, 100),
            ]);
            assert_eq!(r.integrate(900_000_000, &feed, 280), Ok(expected));
            assert_eq!(r.fraction, Fraction::default());
            assert_eq!(r.sale_remainder, 3);
        }
    }

    #[test]
    fn reject_bad_reference_or_old_format() {
        let mut r = RateState {
            last: 100,
            ..Default::default()
        };
        for (p, reference) in [
            (120, 0),
            (120, 99),
            (120, 119),
            (120, 121),
            (109, 120),
            (108, 120),
            (102, 100),
            (90, 90),
        ] {
            let feed = quote(&[(100, 120, 120, 120, 100), (160, p, 120, 120, reference)]);
            assert!(r.integrate(1_000_000, &feed, 220).is_err());
        }
        let mut feed = quote(&[(100, 120, 120, 120, 100)]);
        assert!(r.integrate(1_000_000, &feed[..512], 160).is_err());
        feed[519] ^= 1;
        assert!(r.integrate(1_000_000, &feed, 160).is_err());
    }

    #[test]
    fn bounded_elapsed_and_bad_history() {
        let mut state = RateState {
            last: 10,
            ..Default::default()
        };
        let mut feed = quote(&[
            (100, 90, 100, 100, 100),
            (160, 90, 100, 100, 100),
            (220, 90, 100, 100, 100),
            (280, 90, 100, 100, 100),
            (340, 90, 100, 100, 100),
            (400, 90, 100, 100, 100),
        ]);
        assert_eq!(state.integrate(360_000_000, &feed, 460), Ok((0, 0, 50_000)));
        assert!(state.integrate(360_000_000, &feed, 491).is_err());
        feed[0] ^= 1;
        assert!(state.integrate(360_000_000, &feed, 460).is_err());
    }
}

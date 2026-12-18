//! Farm and router share this ledger. Amounts use 6 token decimals.
use solana_program_error::ProgramError;
pub type Result<T> = core::result::Result<T, ProgramError>;
pub const SCALE: u128 = 1_000_000_000_000_000_000;
pub const START: u64 = 100_000_000_000;
const DAY: u128 = 86_400;
const REWARD: u64 = 5_200_000_000;
pub const MATH: ProgramError = ProgramError::ArithmeticOverflow;

pub fn split(gross: u64, bps: u16) -> Result<(u64, u64)> {
    if bps > 500 || gross == 0 {
        return Err(ProgramError::InvalidArgument);
    }
    let fee = (u128::from(gross) * u128::from(bps) / 10_000) as u64;
    Ok((gross - fee, fee))
}

#[derive(Debug, PartialEq, Clone)]
pub struct Stream {
    pub total: u64,
    pub last: u64,
    pub index: u128,
    pub issued: u64,
    pub remainder: u64,
    pub supply: u64,
    pub peak: u64,
    #[cfg(feature = "integrated")]
    pub claimed: u64,
}
impl Default for Stream {
    fn default() -> Self {
        Self {
            total: 0,
            last: 0,
            index: 0,
            issued: 0,
            remainder: 0,
            supply: START,
            peak: START,
            #[cfg(feature = "integrated")]
            claimed: 0,
        }
    }
}
impl Stream {
    #[cfg(feature = "integrated")]
    fn debt(&self) -> Result<u64> {
        self.issued
            .checked_sub(self.claimed)
            .ok_or(ProgramError::InvalidAccountData)
    }

    #[cfg(feature = "integrated")]
    pub fn circulating(&self) -> Result<u64> {
        self.supply
            .checked_sub(self.debt()?)
            .ok_or(ProgramError::InvalidAccountData)
    }

    /// Only the shortfall against *circulating* units is a new burn.
    /// Unpaid emissions, including index dust, are already in economic supply.
    #[cfg(feature = "integrated")]
    pub fn observe_mint(&mut self, physical: u64) -> Result<()> {
        let burned = self
            .circulating()?
            .checked_sub(physical)
            .ok_or(ProgramError::InvalidAccountData)?;
        self.supply = self.supply.checked_sub(burned).ok_or(MATH)?;
        Ok(())
    }

    pub fn validate(&self) -> Result<()> {
        #[cfg(feature = "integrated")]
        self.circulating()?;
        if self.peak < START
            || self.supply > self.peak
            || u128::from(self.remainder) >= DAY
            || (self.total == 0 && self.remainder != 0)
            || self.index > u128::from(self.issued) * SCALE
        {
            return Err(ProgramError::InvalidAccountData);
        }
        Ok(())
    }

    // Apply in execution order. A subsequent burn cannot undo a tier crossing.
    pub fn market(&mut self, minted: u64, burned: u64) -> Result<()> {
        let after_mint = self.supply.checked_add(minted).ok_or(MATH)?;
        let after_burn = after_mint.checked_sub(burned).ok_or(MATH)?;
        #[cfg(feature = "integrated")]
        if after_burn < self.debt()? {
            return Err(ProgramError::InvalidAccountData);
        }
        self.supply = after_burn;
        self.peak = self.peak.max(after_mint);
        Ok(())
    }

    fn check_credit(&self, position: &Position) -> Result<()> {
        #[cfg(feature = "integrated")]
        let available = self.debt()?;
        // The isolated layout has no cumulative payout counter.
        #[cfg(not(feature = "integrated"))]
        let available = self.issued;
        if position.unpaid > u128::from(available) * SCALE {
            return Err(ProgramError::InvalidAccountData);
        }
        Ok(())
    }

    /// Validate against the saved ledger before new accrual can hide a future
    /// checkpoint or a claim on units already paid to another position.
    #[cfg(feature = "accounts")]
    pub(crate) fn advance_position(&mut self, p: &mut Position, now: u64) -> Result<()> {
        if p.balance > self.total || p.checkpoint > self.index {
            return Err(ProgramError::InvalidAccountData);
        }
        p.settle(self.index)?;
        self.check_credit(p)?;
        self.advance(now)?;
        p.settle(self.index)
    }

    /// After advancing the farm and settling this position at the same index,
    /// return (net lamports, whole reward units) and keep fractional credit.
    pub fn exit(&mut self, position: &mut Position, physical: u64) -> Result<(u64, u64)> {
        let principal = position.balance;
        if principal == 0 {
            return Err(ProgramError::InsufficientFunds);
        }
        if position.checkpoint != self.index {
            return Err(ProgramError::InvalidAccountData);
        }
        self.check_credit(position)?;
        let remaining = self.total.checked_sub(principal).ok_or(MATH)?;
        let due = position.claimable()?;
        let expected = physical.checked_add(due).ok_or(MATH)?;
        #[cfg(feature = "integrated")]
        {
            self.observe_mint(physical)?;
            self.claimed = self.claimed.checked_add(due).ok_or(MATH)?;
            if self.circulating()? != expected {
                return Err(ProgramError::InvalidAccountData);
            }
        }
        if expected > self.supply {
            return Err(ProgramError::InvalidAccountData);
        }
        self.total = remaining;
        if remaining == 0 {
            self.remainder = 0;
        }
        position.balance = 0;
        position.unpaid %= SCALE;
        Ok((principal, due))
    }

    pub fn advance(&mut self, now: u64) -> Result<()> {
        self.validate()?;
        let mut elapsed = u128::from(
            now.checked_sub(self.last)
                .ok_or(ProgramError::InvalidArgument)?,
        );
        if elapsed == 0 {
            return Ok(());
        }
        self.last = now;
        if self.total == 0 {
            self.remainder = 0;
            return Ok(());
        }
        let before = self.issued;
        // At most 28 tiers fit in u64. Burned supply has to regain the peak
        // and reach the NEXT doubling before another rate change.
        while elapsed > 0 {
            let tier = (self.peak / START).ilog2();
            let daily = u128::from(REWARD >> tier);
            let threshold = (u128::from(START) << (tier + 1)).min(u128::from(u64::MAX));
            let remaining =
                (threshold - u128::from(self.supply)).min(u128::from(u64::MAX - self.issued));
            if remaining == 0 {
                // No representable headroom. Consume time without creating
                // unpayable debt or preventing an exit at the integer limit.
                self.remainder = 0;
                break;
            }
            let numerator = elapsed * daily + u128::from(self.remainder);
            let delta = if numerator >= remaining * DAY {
                // Bound the rounding error at a crossing to < 1 second.
                elapsed -= (remaining * DAY - u128::from(self.remainder)).div_ceil(daily);
                self.remainder = 0;
                remaining
            } else {
                elapsed = 0;
                self.remainder = (numerator % DAY) as u64;
                numerator / DAY
            };
            let delta = u64::try_from(delta).map_err(|_| MATH)?;
            self.issued = self.issued.checked_add(delta).ok_or(MATH)?;
            self.supply = self.supply.checked_add(delta).ok_or(MATH)?;
            self.peak = self.peak.max(self.supply);
        }
        let emitted = u128::from(self.issued - before);
        self.index = self
            .index
            .checked_add(emitted * SCALE / u128::from(self.total))
            .ok_or(MATH)?;
        Ok(())
    }
}
#[derive(Default)]
pub struct Position {
    pub balance: u64,
    pub checkpoint: u128,
    pub unpaid: u128,
}
impl Position {
    pub fn claimable(&self) -> Result<u64> {
        u64::try_from(self.unpaid / SCALE).map_err(|_| MATH)
    }

    pub fn settle(&mut self, index: u128) -> Result<()> {
        let diff = index.checked_sub(self.checkpoint).ok_or(MATH)?;
        let earned = diff.checked_mul(u128::from(self.balance)).ok_or(MATH)?;
        self.unpaid = self.unpaid.checked_add(earned).ok_or(MATH)?;
        self.checkpoint = index;
        Ok(())
    }
}
#[cfg(test)]
mod tests {
    use super::*;
    #[test]
    fn fee_bounds() {
        assert_eq!(
            split(10_000_000_000, 500).unwrap(),
            (9_500_000_000, 500_000_000)
        );
        assert!(split(9, 501).is_err());
        assert_eq!(split(u64::MAX, 0).unwrap().0, u64::MAX);
    }
    #[test]
    fn no_backpay() {
        let mut f = Stream::default();
        f.advance(86400).unwrap();
        f.total = 10;
        f.advance(172800).unwrap();
        assert_eq!(f.issued, REWARD);
    }
    #[test]
    fn delayed_settlement_crosses_tiers() {
        let mut f = Stream {
            total: 1,
            ..Default::default()
        };
        let mut g = f.clone();
        for t in 1..=365 * 24 {
            g.advance(3600 * t).unwrap()
        }
        f.advance(86400 * 365).unwrap();
        assert_eq!(f, g);
        assert_eq!(f.issued, 649499989583);
    }
    #[test]
    fn at_doubling() {
        let mut f = Stream {
            total: 1,
            issued: START,
            supply: START * 2,
            peak: START * 2,
            ..Default::default()
        };
        f.advance(86400).unwrap();
        assert_eq!(f.issued, START + REWARD / 2);
    }

    #[test]
    fn peak_does_not_rewind_at_the_integer_limit() {
        let mut f = Stream {
            total: 1,
            supply: u64::MAX - 1,
            peak: u64::MAX - 1,
            ..Default::default()
        };
        f.advance(86_400).unwrap();
        assert_eq!((f.supply, f.issued, f.index), (u64::MAX, 1, SCALE));
        f.advance(172_800).unwrap();
        assert_eq!((f.issued, f.remainder), (1, 0));
        f.market(0, u64::MAX - 1).unwrap();
        f.advance(259_200).unwrap();
        assert_eq!((f.supply, f.peak, f.issued), (39, u64::MAX, 39));
    }

    #[test]
    fn full_clock_range_and_one_lamport_fit_scaled_accounting() {
        let mut f = Stream {
            total: 1,
            ..Default::default()
        };
        f.advance(u64::MAX).unwrap();
        assert!(f.peak > START * 1024);
        let mut p = Position {
            balance: 1,
            ..Default::default()
        };
        p.settle(f.index).unwrap();
        assert_eq!(p.claimable().unwrap(), f.issued);
        assert_eq!(p.unpaid, u128::from(f.issued) * SCALE);
        assert_eq!(f.supply, START + f.issued);
        assert_eq!(f.supply, f.peak);
    }

    #[test]
    fn batched_checkpoints_match_a_second_by_second_model() {
        // Keep a separate integer model. Count a crossing second at the old
        // rate, discard any overshoot, and reset the fraction at the threshold.
        let mut rng = 0xdec1_2026_u64;
        let mut sample = || {
            rng ^= rng << 13;
            rng ^= rng >> 7;
            rng ^= rng << 17;
            rng
        };
        let mut f = Stream {
            total: 1,
            ..Default::default()
        };
        let (mut now, mut issued, mut fraction) = (0, 0, 0);
        let (mut current, mut peak) = (100_000_000_000u64, 100_000_000_000u64);
        let (mut next, mut rate) = (200_000_000_000u64, 5_200_000_000u64);
        let (mut farm_crossings, mut market_crossings, mut burns) = (0, 0, 0);
        for i in 0..4096 {
            let seconds = sample() % 1024;
            for _ in 0..seconds {
                fraction += rate;
                let units = (fraction / 86_400).min(next - current);
                current += units;
                peak = peak.max(current);
                issued += units;
                fraction %= 86_400;
                if current == next {
                    fraction = 0;
                    next *= 2;
                    rate /= 2;
                    farm_crossings += 1;
                }
            }
            now += seconds;
            f.advance(now).unwrap();
            assert_eq!(
                (f.supply, f.peak, f.issued, f.remainder),
                (current, peak, issued, fraction)
            );
            assert_eq!(f.index, u128::from(issued) * SCALE);
            // Force near misses, exact market crossings and large drawdowns.
            let (minted, burned) = match i % 512 {
                0 => (next - current - 1, 0),
                256 => (next - current, 0),
                257 => (0, (current - issued) / 2),
                _ => (sample() % 1_000_000, sample() % 1_000_000),
            };
            f.market(minted, burned).unwrap();
            peak = peak.max(current + minted);
            current = current + minted - burned;
            if burned > 0 {
                burns += 1;
            }
            if peak >= next {
                next *= 2;
                rate /= 2;
                market_crossings += 1;
            }
            assert_eq!((f.supply, f.peak), (current, peak));
        }
        assert!(farm_crossings > 0 && market_crossings >= 8 && burns > 4000);
    }
}

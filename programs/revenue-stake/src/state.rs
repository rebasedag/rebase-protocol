use super::{check, ProgramResult, BAD, E};

pub const DAY: u64 = 86_400;
pub const POOL_LEN: usize = 88;
pub const STAKE_LEN: usize = 48;
const POOL_TAG: &[u8; 8] = b"RBSTAKE1";
const STAKE_TAG: &[u8; 8] = b"RBSTPOS1";
const OVERFLOW: E = E::ArithmeticOverflow;

// The account lengths are checked before decoding. Offsets below are bytes.
fn read<const N: usize>(data: &[u8], at: usize) -> [u8; N] {
    let mut word = [0; N];
    word.copy_from_slice(&data[at..at + N]);
    word
}

#[derive(Default, Clone, Copy, Debug, PartialEq, Eq)]
pub struct Pool {
    pub total: u64,
    pub accounted: u64, // accepted funding minus successful claims, excluding rent and gifts
    pub index: u128,    // cumulative Q64 lamports per raw unit of stake
    pub lifetime: u64,
    pub last: u64,
    pub window: u64,  // original amount of the running tranche
    pub elapsed: u64, // active seconds, strictly below DAY
    pub queued: u64,
    pub paid: u64,
}

#[derive(Default, Clone, Copy, Debug, PartialEq, Eq)]
pub struct Stake {
    pub units: u64,
    pub checkpoint: u128,
    pub pending: u64,
    pub fraction: u64, // low 64 bits of earned Q64 lamports, retained across claims
}

fn vested(amount: u64, seconds: u64) -> u64 {
    // seconds <= DAY, so the quotient never exceeds amount.
    (u128::from(amount) * u128::from(seconds) / u128::from(DAY)) as u64
}

impl Pool {
    pub fn load(d: &[u8]) -> Result<Self, E> {
        check(d.len() == POOL_LEN && &d[..8] == POOL_TAG, BAD)?;
        let pool = Self {
            total: u64::from_le_bytes(read(d, 8)),
            accounted: u64::from_le_bytes(read(d, 16)),
            index: u128::from_le_bytes(read(d, 24)),
            lifetime: u64::from_le_bytes(read(d, 40)),
            last: u64::from_le_bytes(read(d, 48)),
            window: u64::from_le_bytes(read(d, 56)),
            elapsed: u64::from_le_bytes(read(d, 64)),
            queued: u64::from_le_bytes(read(d, 72)),
            paid: u64::from_le_bytes(read(d, 80)),
        };
        check(
            pool.elapsed < DAY
                && (pool.window != 0 || (pool.elapsed == 0 && pool.queued == 0))
                && pool.lifetime.checked_sub(pool.paid) == Some(pool.accounted)
                && pool.window <= pool.lifetime
                && pool.queued <= pool.lifetime - pool.window,
            BAD,
        )?;
        let unreleased = pool.window - vested(pool.window, pool.elapsed) + pool.queued;
        check(
            unreleased <= pool.accounted
                && pool.index <= u128::from(pool.lifetime - unreleased) << 64,
            BAD,
        )?;
        Ok(pool)
    }

    pub fn store(&self, d: &mut [u8]) -> ProgramResult {
        check(d.len() == POOL_LEN, BAD)?;
        d[..8].copy_from_slice(POOL_TAG);
        d[8..16].copy_from_slice(&self.total.to_le_bytes());
        d[16..24].copy_from_slice(&self.accounted.to_le_bytes());
        d[24..40].copy_from_slice(&self.index.to_le_bytes());
        d[40..48].copy_from_slice(&self.lifetime.to_le_bytes());
        d[48..56].copy_from_slice(&self.last.to_le_bytes());
        d[56..64].copy_from_slice(&self.window.to_le_bytes());
        d[64..72].copy_from_slice(&self.elapsed.to_le_bytes());
        d[72..80].copy_from_slice(&self.queued.to_le_bytes());
        d[80..88].copy_from_slice(&self.paid.to_le_bytes());
        Ok(())
    }

    /// Always advance before a funding or stake change. A backwards clock
    /// cannot release an interval twice. Idle time never vests rewards.
    pub fn advance(&mut self, now: u64) -> ProgramResult {
        let mut seconds = now.saturating_sub(self.last);
        self.last = self.last.max(now);
        if self.total == 0 {
            return Ok(());
        }
        let mut released = 0u64;
        for _ in 0..2 {
            if seconds == 0 || self.window == 0 {
                break;
            }
            let step = seconds.min(DAY - self.elapsed);
            let before = vested(self.window, self.elapsed);
            self.elapsed += step;
            seconds -= step;
            let delta = vested(self.window, self.elapsed) - before;
            released = released.checked_add(delta).ok_or(OVERFLOW)?;
            if self.elapsed == DAY {
                self.window = core::mem::take(&mut self.queued);
                self.elapsed = 0;
            }
        }
        // One division across both windows. The remainder stays unallocated
        // in accounted SOL. Lifetime funding bounds the index by u64::MAX * 2^64.
        let increment = (u128::from(released) << 64) / u128::from(self.total);
        self.index = self.index.checked_add(increment).ok_or(OVERFLOW)?;
        Ok(())
    }

    pub fn fund(&mut self, amount: u64) -> ProgramResult {
        check(amount != 0, E::InvalidInstructionData)?;
        self.lifetime = self.lifetime.checked_add(amount).ok_or(E::Custom(3))?;
        self.accounted = self.accounted.checked_add(amount).ok_or(OVERFLOW)?;
        // An unstarted tranche can grow. Once started, its end never moves.
        let dest = if self.elapsed == 0 {
            &mut self.window
        } else {
            &mut self.queued
        };
        *dest = dest.checked_add(amount).ok_or(OVERFLOW)?;
        Ok(())
    }
}

impl Stake {
    pub fn load(d: &[u8]) -> Result<Self, E> {
        check(d.len() == STAKE_LEN && &d[..8] == STAKE_TAG, BAD)?;
        Ok(Self {
            units: u64::from_le_bytes(read(d, 8)),
            checkpoint: u128::from_le_bytes(read(d, 16)),
            pending: u64::from_le_bytes(read(d, 32)),
            fraction: u64::from_le_bytes(read(d, 40)),
        })
    }

    pub fn store(&self, d: &mut [u8]) -> ProgramResult {
        check(d.len() == STAKE_LEN, BAD)?;
        d[..8].copy_from_slice(STAKE_TAG);
        d[8..16].copy_from_slice(&self.units.to_le_bytes());
        d[16..32].copy_from_slice(&self.checkpoint.to_le_bytes());
        d[32..40].copy_from_slice(&self.pending.to_le_bytes());
        d[40..48].copy_from_slice(&self.fraction.to_le_bytes());
        Ok(())
    }

    /// Checkpoint *old* units. Throughout this interval units <= total at
    /// every release, so the product plus carried credit fits in Q64 u128.
    pub fn settle(&mut self, pool: &Pool) -> ProgramResult {
        check(self.units <= pool.total, BAD)?;
        let delta = pool.index.checked_sub(self.checkpoint).ok_or(BAD)?;
        let credit = u128::from(self.units)
            .checked_mul(delta)
            .and_then(|n| n.checked_add(u128::from(self.fraction)))
            .ok_or(OVERFLOW)?;
        self.pending = self
            .pending
            .checked_add((credit >> 64) as u64)
            .ok_or(OVERFLOW)?;
        self.fraction = credit as u64;
        self.checkpoint = pool.index;
        Ok(())
    }

    pub fn resize(&mut self, pool: &mut Pool, amount: u64, adding: bool) -> ProgramResult {
        check(amount != 0, E::InvalidInstructionData)?;
        self.settle(pool)?;
        if adding {
            pool.total = pool.total.checked_add(amount).ok_or(OVERFLOW)?;
            self.units = self.units.checked_add(amount).ok_or(OVERFLOW)?;
        } else {
            self.units = self.units.checked_sub(amount).ok_or(E::Custom(1))?;
            pool.total = pool.total.checked_sub(amount).ok_or(BAD)?;
        }
        Ok(())
    }

    pub fn claim(&mut self, pool: &mut Pool) -> Result<u64, E> {
        self.settle(pool)?;
        check(self.pending != 0, E::Custom(2))?;
        pool.accounted = pool.accounted.checked_sub(self.pending).ok_or(BAD)?;
        pool.paid = pool.paid.checked_add(self.pending).ok_or(OVERFLOW)?;
        Ok(core::mem::take(&mut self.pending))
    }
}

//! Historical oracle and bin math, excluded from DAMM builds.
use super::*;

pub type Sample = i32;
pub const START_OFFSET: usize = 40;
pub const VERSION: &[u8; 8] = b"OBSERV01";
pub const MAX_SOURCE_AGE: u64 = 30;
pub const LIMIT: i32 = if BIN_STEP == 50 { 7_032 } else { 35_163 };
pub const BIN_STEP: u8 = if cfg!(feature = "wide-grid") { 50 } else { 10 };

pub fn valid_sample(bin: Sample) -> bool {
    bin.unsigned_abs() <= LIMIT as u32
}

#[derive(Clone, Copy, Debug, PartialEq)]
pub struct Head {
    pub at: u64,
    pub cumulative: i128,
}

impl Head {
    fn read(data: &[u8], i: usize) -> Result<Self> {
        let offset = 32 + 32 * i;
        let created = number(data, offset + 16)?;
        let at = number(data, offset + 24)?;
        let cumulative = i128::from_le_bytes(word(data, offset)?);
        check(
            created > 0
                && created <= at
                && at <= i64::MAX as u64
                && cumulative.unsigned_abs() <= u128::from(at) * LIMIT as u128,
            ORACLE,
        )?;
        Ok(Self { at, cumulative })
    }

    // Only consume the live head. active_size can stay at 1 across many swaps.
    pub fn live(data: &[u8], now: u64) -> Result<Self> {
        check(
            data.len() >= 64
                && data.len() % 32 == 0
                && data[..8] == [139, 194, 131, 179, 140, 179, 229, 244],
            ORACLE,
        )?;
        let idx = number(data, 8)?;
        let active = number(data, 16)?;
        let capacity = number(data, 24)?;
        check(
            capacity == (data.len() / 32 - 1) as u64 && idx < active && active <= capacity,
            ORACLE,
        )?;
        let head = Self::read(data, idx as usize)?;
        check(head.at <= now && now - head.at <= MAX_SOURCE_AGE, STALE)?;
        if active > 1 {
            let prev = Self::read(data, if idx == 0 { active - 1 } else { idx - 1 } as usize)?;
            check(prev.at < number(data, 48 + 32 * idx as usize)?, ORACLE)?;
            head.mean(prev)?;
        }
        Ok(head)
    }

    pub fn mean(self, prior: Self) -> Result<i32> {
        let dt = self
            .at
            .checked_sub(prior.at)
            .filter(|t| *t != 0)
            .ok_or(TIME)?;
        let delta = self
            .cumulative
            .checked_sub(prior.cumulative)
            .ok_or(ORACLE)?;
        check(
            delta.unsigned_abs() <= u128::from(dt) * LIMIT as u128,
            ORACLE,
        )?;
        // Round toward the cheaper bin, including for negative IDs.
        Ok(delta.div_euclid(i128::from(dt)) as i32)
    }
}

// Integer exponentiation on the compiled grid. Split whole and
// fractional parts so products of two scaled prices need no 256-bit type.
const ONE: u128 = 1_000_000_000_000_000_000;
fn mul(a: u128, b: u128) -> Result<u128> {
    let frac = a % ONE;
    let tail = frac * (b / ONE) + frac * (b % ONE) / ONE;
    (a / ONE)
        .checked_mul(b)
        .and_then(|n| n.checked_add(tail))
        .ok_or(PRICE)
}
pub fn lamports(bin: i32) -> Result<u64> {
    check(bin.unsigned_abs() <= LIMIT as u32, PRICE)?;
    let mut n = bin.unsigned_abs();
    let mut result = ONE;
    let mut base = ONE + ONE / 10_000 * u128::from(BIN_STEP);
    while n != 0 {
        if n & 1 != 0 {
            result = mul(result, base)?;
        }
        n >>= 1;
        if n != 0 {
            base = mul(base, base)?;
        }
    }
    let value = if bin < 0 {
        1_000_000 * ONE / result
    } else {
        result / (ONE / 1_000_000)
    };
    check(value > 0, PRICE)?;
    u64::try_from(value).map_err(|_| PRICE)
}

pub fn load(history: &[u8]) -> Result<(Head, u64)> {
    let prior = Head {
        at: number(history, 8)?,
        cumulative: i128::from_le_bytes(word(history, 16)?),
    };
    check(
        prior.cumulative.unsigned_abs() <= u128::from(prior.at) * LIMIT as u128,
        STATE,
    )?;
    Ok((prior, number(history, 32)?))
}

pub fn save(history: &mut [u8], head: Head, now: u64) {
    history[8..16].copy_from_slice(&head.at.to_le_bytes());
    history[16..32].copy_from_slice(&head.cumulative.to_le_bytes());
    history[32..40].copy_from_slice(&now.to_le_bytes());
}

#[cfg(feature = "local-fixture")]
use solana_account_info::AccountInfo;
#[cfg(feature = "local-fixture")]
use solana_pubkey::Pubkey as Key;
#[cfg(feature = "local-fixture")]
use solana_sysvar::clock::Clock;

#[cfg(feature = "local-fixture")]
pub fn market(accounts: &[AccountInfo], clock: &Clock, now: u64) -> Result<Head> {
    let [pair, oracle] = accounts else {
        return Err(E::NotEnoughAccountKeys);
    };
    use crate::instruction::{WSOL, X};
    const DL: Key = Key::from_str_const("LBUZKhRxPF3XUpBCjp4YzTKgLccjZhTSDM9YuVaPwxo");
    const PAIR: Key = Key::from_str_const("6u8DApoDU1vHG18rkwZWSV329oGEn8QEo1Y4fu6Qpdnd");
    const VAULT_X: Key = Key::from_str_const("EErpABwCgCT6sF6hFti6YKXMNRFc2PCXPK6p4gZr2yMb");
    const VAULT_Y: Key = Key::from_str_const("9HZvuEggKSjo6nPYqbzyHPgU86L1XLPtxQVn9eSnJYQp");

    check(pair.owner == &DL && oracle.owner == &DL, E::IllegalOwner)?;
    check(
        pair.key == &PAIR
            && *oracle.key == Key::find_program_address(&[b"oracle", PAIR.as_ref()], &DL).0,
        MARKET,
    )?;
    let d = pair.try_borrow_data()?;
    check(
        d.len() == 904 && d[..8] == [33, 11, 49, 98, 181, 101, 177, 13] && d[880..883] == [0, 0, 1],
        MARKET,
    )?;
    let active = i32::from_le_bytes(word(&d, 76)?);
    check(
        i32::from_le_bytes(word(&d, 24)?) == -LIMIT
            && i32::from_le_bytes(word(&d, 28)?) == LIMIT
            && d[73..76] == [BIN_STEP, 0, 2]
            && d[80..83] == [BIN_STEP, 0, 0]
            && d[86..88] == [0, 0]
            && number(&d, 816)? <= clock.slot
            && &d[88..120] == X.as_ref()
            && &d[120..152] == WSOL.as_ref()
            && &d[152..184] == VAULT_X.as_ref()
            && &d[184..216] == VAULT_Y.as_ref()
            && &d[552..584] == oracle.key.as_ref(),
        MARKET,
    )?;
    // Check supported range and representability. Spot never sets the high.
    lamports(active)?;
    // This grid fits the internal bitmap. Its bit only signals interest
    // somewhere in the active 70-bin array, not executable two-sided depth.
    let bit = (512 + active.div_euclid(70)) as usize;
    check(d[584 + bit / 8] & (1 << (bit % 8)) != 0, MARKET)?;
    Head::live(&oracle.try_borrow_data()?, now)
}

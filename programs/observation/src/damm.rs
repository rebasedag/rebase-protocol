//! Sample the pinned DAMM v2 pool. The venue has no cumulative price field.
use super::*;
#[cfg(any(feature = "local-fixture", feature = "mainnet"))]
use crate::instruction::{WSOL, X};
#[cfg(any(feature = "local-fixture", feature = "mainnet"))]
use solana_account_info::AccountInfo;
#[cfg(any(feature = "local-fixture", feature = "mainnet"))]
use solana_pubkey::Pubkey as Key;
#[cfg(any(feature = "local-fixture", feature = "mainnet"))]
use solana_sysvar::clock::Clock;

pub type Sample = u64;
pub const START_OFFSET: usize = 24;
pub const VERSION: &[u8; 8] = b"DAMMOBS1";
pub const MAX_SOURCE_AGE: u64 = 0;
pub const LOW: u128 = 4_295_048_016;
pub const HIGH: u128 = 79_226_673_521_066_979_257_578_248_091;

// floor(sqrt_price^2 * 10^6 / 2^128). Scale the root first, then take
// the high 128 bits of its square, including the carry from the low limb.
// HIGH * 1000 < 2^106, so hi < 2^42 and the cross term fits in 107 bits.
pub fn spot(root: u128) -> Result<u64> {
    check((LOW..=HIGH).contains(&root), MARKET)?;
    let n = root * 1_000;
    let hi = n >> 64;
    let lo = n & u128::from(u64::MAX);
    let carry = (2 * hi * lo + ((lo * lo) >> 64)) >> 64;
    checked_price(hi * hi + carry)
}

// wSOL is token A. floor(floor(N / root) / root) = floor(N / root²)
// for N = 10^6 * 2^128. Divide N in two parts, retaining the remainder
// before bringing down the final 32 zero bits. LOW > 2^32, HIGH < 2^96,
// so the first quotient and the shifted remainder both fit in u128.
pub fn reciprocal_spot(root: u128) -> Result<u64> {
    check((LOW..=HIGH).contains(&root), MARKET)?;
    const TOP: u128 = 1_000_000u128 << 96;
    let q = TOP / root;
    let rem = TOP - q * root;
    let first = (q << 32) | ((rem << 32) / root);
    checked_price(first / root)
}

fn checked_price(value: u128) -> Result<u64> {
    let price = u64::try_from(value).map_err(|_| PRICE)?;
    check(valid_sample(price), PRICE)?;
    Ok(price)
}

#[cfg(any(feature = "local-fixture", feature = "mainnet"))]
pub const CP: Key = Key::from_str_const("cpamdpZCGKUy5JxQXB4dcpGPiikHawvSWAd6mEn1sGG");
#[cfg(any(feature = "local-fixture", feature = "mainnet"))]
#[cfg(not(feature = "mainnet"))]
pub const POOL: Key = Key::from_str_const("EMDSPx3WALfgErBSBHTM3jvX6kGRgcvHx2whrC79zWUp");
#[cfg(feature = "mainnet")]
pub const POOL: Key = Key::from_str_const(env!("REBASE_POOL"));
#[cfg(any(feature = "local-fixture", feature = "mainnet"))]
#[cfg(not(feature = "mainnet"))]
pub const VAULT_X: Key = Key::from_str_const("AuuJH9ffVVd33DnTVq57vnfSVPtErsw1gwaQwCoaLQGq");
#[cfg(feature = "mainnet")]
pub const VAULT_X: Key = Key::from_str_const(env!("REBASE_VAULT_X"));
#[cfg(any(feature = "local-fixture", feature = "mainnet"))]
#[cfg(not(feature = "mainnet"))]
pub const VAULT_Y: Key = Key::from_str_const("BJwHb4pb5N1RbNv29cbZB9bxaGANmW7cKym7Es8942Nu");
#[cfg(feature = "mainnet")]
pub const VAULT_Y: Key = Key::from_str_const(env!("REBASE_VAULT_Y"));

#[cfg(any(feature = "local-fixture", feature = "mainnet"))]
pub fn market(accounts: &[AccountInfo], _clock: &Clock, now: u64) -> Result<Head> {
    let [pool] = accounts else {
        return Err(E::NotEnoughAccountKeys);
    };
    check(pool.owner == &CP, E::IllegalOwner)?;
    check(pool.key == &POOL, MARKET)?;
    let d = pool.try_borrow_data()?;
    // cp_amm IDL 0.2.5, Pool layout V1. Offsets include the Anchor tag.
    check(
        d.len() == 1112 && d[..8] == [241, 154, 109, 4, 17, 177, 109, 188] && d[696] == 1,
        MARKET,
    )?;
    // Lean activates by timestamp. The entrypoint derives now from Clock.unix_timestamp.
    check(now > 0, TIME)?;
    // The pool PDA sorts the mints. Lean can initialize the accounts in either order.
    let quote_first = &d[168..200] == WSOL.as_ref();
    let (a, b, vault_a, vault_b) = if quote_first {
        (&WSOL, &X, &VAULT_Y, &VAULT_X)
    } else {
        (&X, &WSOL, &VAULT_X, &VAULT_Y)
    };
    check(
        &d[168..200] == a.as_ref()
            && &d[200..232] == b.as_ref()
            && &d[232..264] == vault_a.as_ref()
            && &d[264..296] == vault_b.as_ref()
            && u128::from_le_bytes(word(&d, 360)?) > 0
            && number(&d, 472)? <= now
            // Timestamp activation, enabled, SPL x2, both output tokens, customizable, fee v1.
            && d[480..487] == [1, 0, 0, 0, 0, 1, 1],
        MARKET,
    )?;
    // A two-sided raise opens inside the range. Swaps move only the live root.
    let initial = u128::from_le_bytes(word(&d, 152)?);
    check(
        number(&d, 8)? == 3_000_000
            && d[16..48] == [0; 32] // no base fee schedule
            && d[54..152] == [0; 98] // no compounding or dynamic fees
            && LOW < initial
            && initial < HIGH
            && u128::from_le_bytes(word(&d, 424)?) == LOW
            && u128::from_le_bytes(word(&d, 440)?) == HIGH,
        MARKET,
    )?;
    let root = u128::from_le_bytes(word(&d, 456)?);
    let price = if quote_first {
        reciprocal_spot(root)?
    } else {
        spot(root)?
    };
    Ok(Head { at: now, price })
}

#[derive(Clone, Copy, Debug, PartialEq)]
pub struct Head {
    pub at: u64,
    pub price: u64,
}

impl Head {
    // Sample and hold: only the price already observed
    // at the start earns seconds. The new spot cannot price elapsed time.
    pub fn mean(self, prior: Self) -> Result<Sample> {
        Ok(prior.price)
    }
}

pub fn valid_sample(price: Sample) -> bool {
    price > 0
}

pub fn lamports(price: Sample) -> Result<u64> {
    check(valid_sample(price), STATE)?;
    Ok(price)
}

pub fn load(history: &[u8]) -> Result<(Head, u64)> {
    let at = number(history, 8)?;
    let price = lamports(number(history, 16)?)?;
    Ok((Head { at, price }, at))
}

pub fn save(history: &mut [u8], head: Head, _now: u64) {
    history[8..16].copy_from_slice(&head.at.to_le_bytes());
    history[16..24].copy_from_slice(&head.price.to_le_bytes());
}

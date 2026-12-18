//! The farm executes in this program. Its writable account is never forwarded to DLMM.
use super::*;

pub const INTEGRATED: bool = cfg!(feature = "integrated");
// Local comparison only. The observer must pin the same step. No caller option.
#[cfg(any(test, not(feature = "damm-v2")))]
pub const GRID_BPS: u8 = if cfg!(feature = "wide-grid") { 50 } else { 10 };
pub const BOOK_LEN: usize = if INTEGRATED { 65 } else { 49 };
#[cfg(all(not(feature = "damm-v2"), any(test, not(feature = "live-rate"))))]
pub const MINT_TURNS: usize = 12;
#[cfg(all(not(feature = "damm-v2"), any(test, not(feature = "live-rate"))))]
pub const BURN_TURNS: u128 = 24;
#[cfg(not(any(feature = "live-rate", feature = "damm-v2")))]
pub const TICK_LEN: usize = 17 + (MINT_TURNS - 1) * 8 + 1;
#[cfg(all(feature = "live-rate", not(feature = "damm-v2")))]
pub const TICK_LEN: usize = 74;
// DAMM: version, last settlement, ATH, sale remainder, working X and Y dust.
#[cfg(feature = "damm-v2")]
pub const TICK_LEN: usize = 34;
#[cfg(any(feature = "live-rate", feature = "damm-v2"))]
pub const LIVE_TAG: &[u8; 8] = b"ATHREF02";
pub const PRICE_LEN: usize = if cfg!(any(feature = "live-rate", feature = "damm-v2")) {
    520
} else if INTEGRATED {
    32
} else {
    24
};

pub fn record(pid: &Key, acc: &AccountInfo, len: usize) -> ProgramResult {
    let version = if len == TICK_LEN {
        if cfg!(feature = "damm-v2") {
            5
        } else if cfg!(feature = "live-rate") {
            4
        } else {
            3
        }
    } else if INTEGRATED {
        2
    } else {
        1
    };
    require(
        acc.owner == pid
            && acc.is_writable
            && !acc.executable
            && acc.data_len() == len
            && acc.try_borrow_data()?[0] == version,
        E::InvalidAccountData,
    )
}

pub struct Ledger<'a, 'b>(Option<&'a AccountInfo<'b>>);
impl<'a, 'b> Ledger<'a, 'b> {
    pub fn split(
        pid: &Key,
        accounts: &'a [AccountInfo<'b>],
        data: &[u8],
    ) -> Result<(&'a [AccountInfo<'b>], Self), E> {
        if INTEGRATED && matches!(data, [1] | [2]) {
            let (farm, rest) = accounts.split_last().ok_or(E::NotEnoughAccountKeys)?;
            require(*farm.key == derived(pid, b"farm"), E::InvalidSeeds)?;
            require(
                farm.is_writable && farm.owner == pid && !farm.executable,
                E::InvalidAccountData,
            )?;
            require(!rest.iter().any(|a| a.key == farm.key), E::InvalidArgument)?;
            return Ok((rest, Self(Some(farm))));
        }
        Ok((accounts, Self(None)))
    }

    #[cfg(feature = "integrated")]
    pub fn reconcile(&self, pid: &Key, now: u64, physical: u64) -> Result<u64, E> {
        let economic =
            farm_lab::reconcile(pid, self.0.ok_or(E::NotEnoughAccountKeys)?, now, physical)?;
        require(economic >= physical, E::InvalidAccountData)?;
        Ok(economic)
    }
    #[cfg(not(feature = "integrated"))]
    pub fn reconcile(&self, _: &Key, _: u64, physical: u64) -> Result<u64, E> {
        require(self.0.is_none(), E::InvalidArgument)?;
        Ok(physical)
    }

    #[cfg(feature = "integrated")]
    pub fn delta(&self, pid: &Key, now: u64, minted: u64, burned: u64) -> ProgramResult {
        farm_lab::market_delta(
            pid,
            self.0.ok_or(E::NotEnoughAccountKeys)?,
            now,
            minted,
            burned,
        )
    }
    #[cfg(not(feature = "integrated"))]
    pub fn delta(&self, _: &Key, _: u64, _: u64, _: u64) -> ProgramResult {
        Ok(())
    }
}

pub fn elapsed(now: u64, last: u64) -> ProgramResult {
    require(
        now > 0 && (last == 0 || now.saturating_sub(last) >= INTERVAL),
        E::Custom(3),
    )
}

pub struct Observation {
    pub price: u64,
    pub high: u64,
    #[cfg(not(feature = "damm-v2"))]
    pub prior: u64,
}

pub fn observation(feed: &AccountInfo, now: u64) -> Result<Observation, E> {
    let len = PRICE_LEN;
    require(
        feed.key == &derived(&FEED, b"price")
            && feed.owner == &FEED
            && !feed.executable
            && feed.data_len() == len,
        E::InvalidAccountData,
    )?;
    #[cfg(any(feature = "live-rate", feature = "damm-v2"))]
    require(
        &feed.try_borrow_data()?[512..] == LIVE_TAG,
        E::InvalidAccountData,
    )?;
    let timestamp = read(feed, 0)?;
    let price = read(feed, 8)?;
    let high = read(feed, 16)?;
    let prior = if INTEGRATED { read(feed, 24)? } else { high };
    require(
        timestamp <= now
            && now - timestamp <= 90
            && price > 0
            && prior > 0
            && (!INTEGRATED || high == prior.max(price)),
        E::Custom(1),
    )?;
    Ok(Observation {
        price,
        high,
        #[cfg(not(feature = "damm-v2"))]
        prior,
    })
}

#[cfg(not(feature = "damm-v2"))]
pub fn active_bin(pool: &AccountInfo) -> Result<i32, E> {
    let d = pool.try_borrow_data()?;
    require(
        d.len() == 904
            && d[..8] == [33, 11, 49, 98, 181, 101, 177, 13]
            && d[80..83] == [GRID_BPS, 0, 0]
            && &d[88..120] == X.as_ref()
            && &d[120..152] == Y.as_ref()
            && &d[152..184] == FIXTURE[1].as_ref()
            && &d[184..216] == FIXTURE[2].as_ref()
            && &d[552..584] == FIXTURE[3].as_ref()
            && d[880..883] == [0, 0, 1],
        E::InvalidAccountData,
    )?;
    Ok(i32::from_le_bytes(
        d[76..80].try_into().map_err(|_| E::InvalidAccountData)?,
    ))
}

// Check the address, parent, size, layout and signed index together.
#[cfg(feature = "range-lab")]
pub const POSITIONS: u8 = 40;
#[cfg(feature = "range-lab")]
pub fn array_check(acc: &AccountInfo, pool: &Key, n: i32) -> ProgramResult {
    let id = i64::from(n).to_le_bytes();
    require(
        (0..=i32::from(POSITIONS)).contains(&n)
            && acc.owner == &DL
            && acc.is_writable
            && *acc.key == Key::find_program_address(&[b"bin_array", pool.as_ref(), &id], &DL).0,
        E::InvalidSeeds,
    )?;
    let d = acc.try_borrow_data()?;
    indexed_entries(&d, pool, n)?;
    Ok(())
}
#[cfg(any(test, not(feature = "damm-v2")))]
pub const BIN_COUNT: usize = 70;
#[cfg(not(feature = "damm-v2"))]
pub const BIN_SIZE: usize = 144;
#[cfg(not(feature = "damm-v2"))]
pub fn indexed_entries<'a>(d: &'a [u8], pool: &Key, n: i32) -> Result<&'a [u8], E> {
    require(
        d.len() == 56 + BIN_COUNT * BIN_SIZE
            && d[..8] == [92, 142, 92, 220, 5, 148, 70, 181]
            && d[8..16] == i64::from(n).to_le_bytes()
            && d[16] == 2
            && &d[24..56] == pool.as_ref(),
        E::InvalidAccountData,
    )?;
    Ok(&d[56..])
}

// Read the active bin's MM balance, never a vault balance inflated by
// donations, fees, other bins or open orders.
#[cfg(not(feature = "damm-v2"))]
pub fn active_depth(pool: &AccountInfo, bins: &AccountInfo, sale: bool) -> Result<(u64, u64), E> {
    let bin = active_bin(pool)?;
    let section = bin.div_euclid(BIN_COUNT as i32);
    #[cfg(not(feature = "range-lab"))]
    require(section == 0, E::Custom(20))?;
    let d = bins.try_borrow_data()?;
    let entries = indexed_entries(&d, pool.key, section)?;
    let offset = bin.rem_euclid(BIN_COUNT as i32) as usize * BIN_SIZE;
    let price = u128::from_le_bytes(
        entries[offset + 16..offset + 32]
            .try_into()
            .map_err(|_| E::InvalidAccountData)?,
    );
    let side = offset + if sale { 8 } else { 0 };
    let amount = u64::from_le_bytes(
        entries[side..side + 8]
            .try_into()
            .map_err(|_| E::InvalidAccountData)?,
    );
    depth_limits(sale, amount, price)
}

pub fn depth_limits(sale: bool, available: u64, price: u128) -> Result<(u64, u64), E> {
    require(price > 0, E::Custom(4))?;
    let output = available / 100;
    let input = if sale {
        (u128::from(output) << 64) / price
    } else {
        u128::from(output).checked_mul(price).ok_or(MATH)? >> 64
    };
    require(input > 0, E::Custom(4))?;
    Ok((u64::try_from(input).map_err(|_| MATH)?, output))
}

#[cfg(test)]
mod tests {
    use super::*;
    #[test]
    fn depth_rounds_down_in_both_directions() {
        let q = 1u128 << 64;
        assert_eq!(depth_limits(true, 999, q * 2), Ok((4, 9)));
        assert_eq!(depth_limits(false, 999, q * 2), Ok((18, 9)));
        assert!(depth_limits(true, 199, q * 2).is_err());
        assert!(depth_limits(false, 0, q).is_err());
        assert!(depth_limits(false, u64::MAX, u128::MAX).is_err());
    }
    #[test]
    fn no_boundary_burst() {
        assert!(elapsed(1800, 1799).is_err());
        assert!(elapsed(1799, 1800).is_err());
        assert!(elapsed(2698, 1799).is_err());
        assert!(elapsed(2699, 1799).is_ok());
    }
    #[test]
    fn minimum_rounds_up() {
        assert_eq!(min_receive(true, 1, 1), Ok(1));
        assert_eq!(min_receive(false, 101, 1_000_000), Ok(100));
        assert_eq!(min_receive(true, 100, 1_000_000), Ok(99));
        assert!(min_receive(false, 1, 0).is_err());
        assert!(min_receive(true, u64::MAX, u64::MAX).is_err());
    }
}

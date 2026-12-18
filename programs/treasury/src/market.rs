//! Local market with one active position per settlement.
use super::*;
#[cfg(feature = "range-lab")]
fn allocation(index: u8) -> Result<u64, E> {
    require(index < POSITIONS, E::Custom(20))?;
    let first = 8_400_000_000u64;
    if index == 0 {
        return Ok(first);
    }
    let mut left = 100_000_000_000u64 - first;
    for _ in 1..index {
        left -= left * 16 / 100;
    }
    Ok(if index + 1 == POSITIONS {
        left
    } else {
        left * 16 / 100
    })
}

// Test one adjacent step instead of losing an entire out-of-range move.
// The supply transaction still settles exactly once. Trading is unrestricted.
#[cfg(feature = "range-lab")]
fn adjacent(old: i32, before: u64, after: u64, target: Option<i32>) -> Option<i32> {
    if target == Some(old) || before == 0 || before == after {
        return Some(old);
    }
    let next = if before < after { old - 1 } else { old + 1 };
    (0..BIN_COUNT as i32).contains(&next).then_some(next)
}

#[cfg(not(feature = "range-lab"))]
const UPPER: Key = Key::from_str_const("GPqBLPxFW52xCUnx6TABm3XVchesBERDtSKFpADqeQkA");
fn rw(a: &AccountInfo) -> Meta {
    Meta::new(*a.key, false)
}
fn ro(a: &AccountInfo) -> Meta {
    Meta::new_readonly(*a.key, false)
}
fn sign(a: &AccountInfo) -> Meta {
    Meta::new_readonly(*a.key, true)
}
// None means a valid target outside the single array owned by this position.
#[cfg(any(test, not(feature = "live-rate")))]
fn bin_for(old: i32, before: u64, after: u64) -> Result<Option<i32>, E> {
    require(
        (0..BIN_COUNT as i32).contains(&old) && before > 0 && after > 0,
        E::Custom(20),
    )?;
    let mut price = 1_000_000_000_000u128;
    let next = |v: u128| v * 1001 / 1000;
    for _ in 0..old {
        price = next(price)
    }
    let target = price * u128::from(before) / u128::from(after);
    price = 1_000_000_000_000u128;
    if target < price {
        return Ok(None);
    }
    for bin in 0..BIN_COUNT as i32 - 1 {
        let n = next(price);
        if target <= n {
            return Ok(Some(if target - price <= n - target {
                bin
            } else {
                bin + 1
            }));
        }
        price = n;
    }
    Ok(None)
}

// The order fields share storage with reward accounting on older pairs.
// For the legacy undetermined mode, two empty reward mints select orders.
fn supports_orders(pair: &[u8]) -> Result<bool, E> {
    require(pair.len() == 904, E::InvalidAccountData)?;
    match pair[35] {
        0 => Ok(pair[264..296] == [0; 32] && pair[408..440] == [0; 32]),
        1 => Ok(false),
        2 => Ok(true),
        _ => Err(E::InvalidAccountData),
    }
}

fn occupied(bin: &[u8], orders: bool) -> bool {
    // DLMM 0.12 Bin layout: X/Y, LP shares, open orders, processing
    // remainder. Stored price and historical fee counters survive removal.
    bin[0..16] != [0; 16]
        || bin[32..48] != [0; 16]
        || (orders && (bin[112..120] != [0; 8] || bin[128..136] != [0; 8]))
}

// Scan the inclusive path AFTER removing our shares. A failed DLMM CPI
// aborts the transaction, so decide whether to call GoToABin up front.
fn reseed_bin(old: i32, target: Option<i32>, bins: &[u8], orders: bool) -> Result<i32, E> {
    let valid = 0..BIN_COUNT as i32;
    require(
        valid.contains(&old) && bins.len() == BIN_COUNT * BIN_SIZE,
        E::InvalidAccountData,
    )?;
    let Some(to) = target else {
        solana_msg::msg!("Rebase: target outside position, reseed active bin");
        return Ok(old);
    };
    require(valid.contains(&to), E::InvalidAccountData)?;
    if old == to {
        return Ok(old);
    }
    for index in old.min(to)..=old.max(to) {
        let offset = index as usize * BIN_SIZE;
        let bin = &bins[offset..offset + BIN_SIZE];
        if occupied(bin, orders) {
            solana_msg::msg!("Rebase: occupied path, reseed active bin");
            return Ok(old);
        }
    }
    Ok(to)
}

fn add_data(x: u64, y: u64, center: i32, low: i32, high: i32) -> Vec<u8> {
    // A whole number of basis points per price. Assign any remaining
    // points nearest spot so that each funded side sums to exactly 100%.
    fn weight(amount: u64, distance: i32, count: i32) -> u16 {
        if amount == 0 || distance < 0 {
            return 0;
        }
        (10_000 / count + i32::from(distance < 10_000 % count)) as u16
    }
    let count = (high - low + 1) as u32;
    let mut data = Vec::with_capacity(28 + count as usize * 8);
    data.extend_from_slice(&[181, 157, 89, 67, 143, 182, 52, 72]);
    data.extend_from_slice(&x.to_le_bytes());
    data.extend_from_slice(&y.to_le_bytes());
    data.extend_from_slice(&count.to_le_bytes());
    for id in low..=high {
        data.extend_from_slice(&id.to_le_bytes());
        data.extend_from_slice(&weight(x, id - center, high - center + 1).to_le_bytes());
        data.extend_from_slice(&weight(y, center - id, center - low + 1).to_le_bytes());
    }
    data
}

fn funded_range(center: i32, x: u64, y: u64) -> (i32, i32) {
    let distribute = cfg!(feature = "live-rate");
    let low = if distribute && y >= 10_000 { 0 } else { center };
    let high = if distribute && x >= 10_000 {
        BIN_COUNT as i32 - 1
    } else {
        center
    };
    (low, high)
}

fn verify_position(
    pos: &AccountInfo,
    pair: &Key,
    owner: &Key,
    base: i32,
    low: i32,
    high: i32,
) -> ProgramResult {
    // This PositionV2 spans exactly one array. A shared reserve increase alone
    // does not prove the protocol received any shares when reseeding.
    let d = pos.try_borrow_data()?;
    require(
        pos.owner == &DL
            && d.len() == 8120
            && d[..8] == [117, 176, 212, 199, 245, 180, 133, 182]
            && &d[8..40] == pair.as_ref()
            && &d[40..72] == owner.as_ref()
            && d[7912..7916] == base.to_le_bytes()
            && d[7916..7920] == (base + BIN_COUNT as i32 - 1).to_le_bytes()
            && (0..BIN_COUNT as i32).contains(&low)
            && (low..BIN_COUNT as i32).contains(&high),
        E::InvalidAccountData,
    )?;
    for bin in low..=high {
        let offset = 72 + bin as usize * 16;
        require(d[offset..offset + 16] != [0; 16], E::Custom(5))?;
    }
    Ok(())
}
// The first slice is due on the authorizing turn. Only the next eleven
// gross amounts need storage, even when every turn sets a new high.
#[cfg(any(test, not(feature = "live-rate")))]
#[derive(Default, Clone, Debug, PartialEq)]
struct MintSchedule {
    high: u64,
    upcoming: [u64; MINT_TURNS - 1],
    sale_remainder: u8,
}

#[cfg(any(test, not(feature = "live-rate")))]
impl MintSchedule {
    #[cfg(not(feature = "live-rate"))]
    fn load(state: &AccountInfo) -> Result<Self, E> {
        let mut plan = Self {
            high: read(state, 9)?,
            sale_remainder: state.try_borrow_data()?[TICK_LEN - 1],
            ..Self::default()
        };
        for (i, slot) in plan.upcoming.iter_mut().enumerate() {
            *slot = read(state, 17 + 8 * i)?;
        }
        require(
            plan.sale_remainder < 10 && (plan.high != 0 || plan == Self::default()),
            E::InvalidAccountData,
        )?;
        Ok(plan)
    }

    #[cfg(not(feature = "live-rate"))]
    fn commit(&self, state: &AccountInfo, now: u64) -> ProgramResult {
        let mut data = state.try_borrow_mut_data()?;
        data[1..9].copy_from_slice(&now.to_le_bytes());
        data[9..17].copy_from_slice(&self.high.to_le_bytes());
        for (i, slot) in self.upcoming.iter().enumerate() {
            let start = 17 + 8 * i;
            data[start..start + 8].copy_from_slice(&slot.to_le_bytes());
        }
        data[TICK_LEN - 1] = self.sale_remainder;
        Ok(())
    }

    fn release(&mut self, grant: u64) -> Result<u64, E> {
        let n = MINT_TURNS as u64;
        let unit = grant / n;
        let rem = grant % n;
        let gross = self.upcoming[0].checked_add(unit).ok_or(MATH)?;
        for i in 1..MINT_TURNS {
            let prior = self.upcoming.get(i).copied().unwrap_or(0);
            // Cumulative floors preserve every base unit without a large final slice.
            let turn = i as u64;
            let slice = unit + rem * (turn + 1) / n - rem * turn / n;
            self.upcoming[i - 1] = prior.checked_add(slice).ok_or(MATH)?;
        }
        Ok(gross)
    }

    // Returns (LP mint, pending treasury mint, LP burn). No catch-up when late.
    fn advance(&mut self, supply: u64, obs: &Observation) -> Result<(u64, u64, u64), E> {
        require(
            obs.prior >= self.high
                && obs.prior != 0
                && obs.price != 0
                && obs.high == obs.prior.max(obs.price),
            E::Custom(1),
        )?;
        let baseline = self.high == 0;
        let reference = if baseline { obs.prior } else { self.high };
        self.high = obs.high;
        let (s, p, h) = (
            u128::from(supply),
            u128::from(obs.price),
            u128::from(obs.high),
        );
        if p * 100 <= h * 95 {
            self.upcoming.fill(0);
            return Ok((0, 0, (s * (h - p) / h / 5 / BURN_TURNS) as u64));
        }
        if baseline && obs.high == reference {
            return Ok((0, 0, 0));
        }
        let gross = if obs.high > reference || self.upcoming.iter().any(|&v| v != 0) {
            let grant = s * u128::from(obs.high - reference) / u128::from(reference) / 10;
            self.release(u64::try_from(grant).map_err(|_| MATH)?)?
        } else {
            // floor(S * (100P - 95H) / (95H * 10 * 12)). Divide the
            // 128-bit product before scaling by 100 to preserve headroom.
            let sp = s * p;
            let premium = (sp / h) * 100 + (sp % h) * 100 / h - s * 95;
            (premium / 95 / 10 / MINT_TURNS as u128) as u64
        };
        let split = gross % 10 + u64::from(self.sale_remainder);
        let sale = gross / 10 + split / 10;
        self.sale_remainder = (split % 10) as u8;
        Ok((gross - sale, sale, 0))
    }
}

pub fn tick(
    pid: &Key,
    a: &[AccountInfo],
    init: bool,
    extend: bool,
    ledger: Ledger,
) -> ProgramResult {
    let [state, feed, lp, bx, by, pair, rx, ry, lo, event, x, y, token, dl, hi, pos, mint, proceeds, book, extra @ ..] =
        a
    else {
        return Err(E::NotEnoughAccountKeys);
    };
    require(
        extra.len()
            == if init || extend {
                3
            } else {
                usize::from(cfg!(feature = "live-rate"))
            },
        E::InvalidInstructionData,
    )?;
    for (i, k) in a.iter().enumerate() {
        require(!a[..i].iter().any(|j| j.key == k.key), E::InvalidArgument)?;
    }
    let (holder, bl) = Key::find_program_address(&[b"lp"], pid);
    require(
        *pair.key == FIXTURE[0]
            && *rx.key == FIXTURE[1]
            && *ry.key == FIXTURE[2]
            && *event.key == FIXTURE[5],
        E::InvalidArgument,
    )?;
    require(pair.owner == &DL && pair.is_writable, E::InvalidAccountData)?;
    let spot = active_bin(pair)?;
    require(*state.key == derived(pid, b"tick"), E::InvalidSeeds)?;
    record(pid, state, TICK_LEN)?;
    #[cfg(feature = "range-lab")]
    let section = {
        let count = state.try_borrow_data()?[68];
        let current = u8::try_from(spot.div_euclid(BIN_COUNT as i32)).map_err(|_| E::Custom(20))?;
        if init {
            require(count == 0, E::InvalidAccountData)?;
            0
        } else {
            require(current < count && count <= POSITIONS, E::Custom(20))?;
            if extend {
                require(count < POSITIONS, E::Custom(20))?;
                count
            } else {
                current
            }
        }
    };
    #[cfg(not(feature = "range-lab"))]
    let section = 0u8;
    let first_bin = i32::from(section) * BIN_COUNT as i32;
    let id = [section];
    let position_seeds: &[&[u8]] = if section == 0 {
        &[b"position"]
    } else {
        &[b"position", &id]
    };
    let (position, bp) = Key::find_program_address(position_seeds, pid);
    let (issuer, bi) = Key::find_program_address(&[b"mint"], pid);
    require(
        *lp.key == holder && *pos.key == position && *mint.key == issuer && pos.is_writable,
        E::InvalidSeeds,
    )?;

    #[cfg(not(feature = "range-lab"))]
    require(
        *lo.key == FIXTURE[4] && *hi.key == UPPER,
        E::InvalidArgument,
    )?;
    #[cfg(feature = "range-lab")]
    {
        array_check(lo, pair.key, i32::from(section))?;
        array_check(hi, pair.key, i32::from(section) + 1)?;
    }
    #[cfg(not(feature = "range-lab"))]
    for k in [lo, hi] {
        require(k.is_writable && k.owner == &DL, E::InvalidAccountData)?
    }
    require(
        *dl.key == DL && dl.executable && *token.key == TOKEN && token.executable,
        E::IncorrectProgramId,
    )?;
    validate_mints(x, y, &issuer)?;
    asset(rx, &X, pair.key)?;
    asset(ry, &Y, pair.key)?;
    require(*book.key == derived(pid, b"book"), E::InvalidSeeds)?;
    record(pid, book, BOOK_LEN)?;
    require(
        *bx.key == derived(pid, b"working-x")
            && *by.key == derived(pid, b"working-y")
            && *proceeds.key == derived(pid, b"asset"),
        E::InvalidSeeds,
    )?;
    asset(bx, &X, &holder)?;
    asset(by, &Y, &holder)?;
    asset(proceeds, &X, &derived(pid, b"treasury"))?;
    let lpseed: &[&[u8]] = &[b"lp", &[bl]];
    let bump = [bp];
    let posseed: &[&[u8]] = if section == 0 {
        &[b"position", &bump]
    } else {
        &[b"position", &id, &bump]
    };
    let mseed: &[&[u8]] = &[b"mint", &[bi]];
    let old = if extend {
        0
    } else {
        spot.checked_sub(first_bin).ok_or(MATH)?
    };
    require((0..BIN_COUNT as i32).contains(&old), E::Custom(20))?;
    indexed_entries(&lo.try_borrow_data()?, pair.key, i32::from(section))?;
    let now = u64::try_from(Clock::get()?.unix_timestamp).map_err(|_| MATH)?;
    let last = read(state, 1)?;
    #[cfg(not(feature = "live-rate"))]
    elapsed(now, last)?;
    #[cfg(not(feature = "live-rate"))]
    let mut plan = MintSchedule::load(state)?;
    #[cfg(feature = "live-rate")]
    let mut plan = live::RateState::load(state)?;
    #[cfg(feature = "range-lab")]
    if !extend && state.try_borrow_data()?[69] != section {
        plan.fraction = Default::default();
    }
    let physical = read(x, 36)?;
    let mut delta = (0, 0);
    let (reserve_x, reserve_y) = (read(rx, 64)?, read(ry, 64)?);
    let native_before = ry.lamports();

    let liq = |data| {
        invoke_signed(
            &Instruction {
                program_id: DL,
                accounts: vec![
                    rw(pos),
                    rw(pair),
                    ro(dl),
                    rw(bx),
                    rw(by),
                    rw(rx),
                    rw(ry),
                    ro(x),
                    ro(y),
                    rw(lo),
                    rw(hi),
                    sign(lp),
                    ro(token),
                    ro(token),
                    ro(event),
                    ro(dl),
                ],
                data,
            },
            a,
            &[lpseed],
        )
    };
    #[cfg(not(feature = "range-lab"))]
    let (mut ax, mut ay, mut new_bin) = (50_000_000_000u64, 50_000_000_000u64, old);
    #[cfg(feature = "range-lab")]
    let (mut ax, mut ay, mut new_bin) = (allocation(section)?, 0u64, old);
    let (mut prior_x, mut prior_y) = (read(bx, 64)?, read(by, 64)?);
    let added_x;
    let added_y;
    if init || extend {
        if init {
            require(plan == Default::default(), E::InvalidAccountData)?;
        } else {
            require(last != 0 && spot < first_bin, E::InvalidArgument)?;
        }
        #[cfg(feature = "range-lab")]
        if init {
            require(
                prior_x == 100_000_000_000 && prior_y == 0,
                E::InvalidAccountData,
            )?;
        }
        if extend {
            require(*feed.key == derived(&FEED, b"price"), E::InvalidSeeds)?;
        }
        if INTEGRATED && init {
            // A new pool has no trade history. Init never sizes from a price.
            require(
                *feed.key == derived(&FEED, b"price")
                    && ((feed.owner == &Key::default() && feed.data_is_empty())
                        || (feed.owner == &FEED && feed.data_len() == PRICE_LEN)),
                E::InvalidAccountData,
            )?;
            if feed.owner == &FEED && read(feed, 0)? != 0 {
                plan.high = observation(feed, now)?.high;
            }
            require(
                physical == 100_000_000_000 && read(book, 1)? == 0,
                E::InvalidAccountData,
            )?;
        } else if !extend {
            require(
                *feed.key == derived(&FEED, b"price")
                    && feed.owner == &FEED
                    && feed.data_len() == 24,
                E::InvalidAccountData,
            )?;
        }
        let [payer, sys, rent] = extra else {
            return Err(E::NotEnoughAccountKeys);
        };
        require(
            payer.is_signer
                && payer.is_writable
                && *sys.key == Key::default()
                && *rent.key == Key::from_str_const("SysvarRent111111111111111111111111111111111")
                && (extend || (old == 35 && last == 0)),
            E::InvalidArgument,
        )?;
        let mut data = vec![219, 192, 234, 71, 190, 191, 102, 80];
        data.extend_from_slice(&first_bin.to_le_bytes());
        data.extend_from_slice(&70i32.to_le_bytes());
        invoke_signed(
            &Instruction {
                program_id: DL,
                data,
                accounts: vec![
                    Meta::new(*payer.key, true),
                    Meta::new(position, true),
                    ro(pair),
                    sign(lp),
                    ro(sys),
                    ro(rent),
                    ro(event),
                    ro(dl),
                ],
            },
            a,
            &[posseed, lpseed],
        )?;
        prior_x = prior_x.checked_sub(ax).ok_or(MATH)?;
        prior_y = prior_y.checked_sub(ay).ok_or(MATH)?;
        added_x = ax;
        added_y = ay;
    } else {
        require(last != 0 && *pos.owner == DL, E::UninitializedAccount)?;
        let mut obs = observation(feed, now)?;
        if !INTEGRATED {
            obs.high = obs.prior.max(obs.price);
        }
        let supply = ledger.reconcile(pid, now, physical)?;
        #[cfg(not(feature = "live-rate"))]
        let (deposit, sale, burn) = plan.advance(supply, &obs)?;
        #[cfg(feature = "live-rate")]
        let (deposit, sale, burn) = plan.settle(supply, &obs, feed, &extra[0], now)?;
        if (deposit, sale, burn) == (0, 0, 0) {
            return plan.commit(state, now);
        }
        added_x = deposit;
        added_y = 0;
        delta = (deposit.checked_add(sale).ok_or(MATH)?, burn);

        let sale_before = read(proceeds, 64)?;
        require(sale_before >= read(book, 1)?, E::InsufficientFunds)?;
        liq(vec![10, 51, 61, 35, 112, 105, 24, 85])?;
        let pooled = read(bx, 64)?.checked_sub(prior_x).ok_or(MATH)?;
        ay = read(by, 64)?.checked_sub(prior_y).ok_or(MATH)?;
        ax = pooled
            .checked_add(deposit)
            .and_then(|v| v.checked_sub(burn))
            .ok_or(E::InsufficientFunds)?;
        require(active_bin(pair)? == spot, E::Custom(5))?;
        #[cfg(not(feature = "live-rate"))]
        let target = bin_for(old, pooled, ax)?;
        #[cfg(feature = "live-rate")]
        let target = plan.target(old, pooled, ax)?;
        #[cfg(feature = "range-lab")]
        let target = {
            let bounded = adjacent(old, pooled, ax, target);
            if bounded != target {
                plan.fraction = Default::default();
            }
            bounded
        };
        // Drop the data borrow before any further CPI writes to this array.
        {
            let data = lo.try_borrow_data()?;
            let bins = indexed_entries(&data, pair.key, i32::from(section))?;
            let orders = supports_orders(&pair.try_borrow_data()?)?;
            new_bin = reseed_bin(old, target, bins, orders)?;
            #[cfg(feature = "live-rate")]
            if Some(new_bin) != target
                || occupied(&bins[old as usize * BIN_SIZE..][..BIN_SIZE], orders)
            {
                plan.fraction = Default::default();
            }
        }
        for (dst, amount) in [(bx, deposit), (proceeds, sale)] {
            if amount == 0 {
                continue;
            }
            let mut data = vec![7];
            data.extend_from_slice(&amount.to_le_bytes());
            invoke_signed(
                &Instruction {
                    program_id: TOKEN,
                    data,
                    accounts: vec![rw(x), rw(dst), sign(mint)],
                },
                a,
                &[mseed],
            )?;
        }
        if burn > 0 {
            let mut data = vec![8];
            data.extend_from_slice(&burn.to_le_bytes());
            invoke_signed(
                &Instruction {
                    program_id: TOKEN,
                    data,
                    accounts: vec![rw(bx), rw(x), sign(lp)],
                },
                a,
                &[lpseed],
            )?;
        }
        require(
            read(proceeds, 64)?.checked_sub(sale_before) == Some(sale)
                && read(bx, 64)?.checked_sub(prior_x) == Some(ax),
            E::Custom(5),
        )?;
        let pending = read(book, 1)?.checked_add(sale).ok_or(MATH)?;
        book.try_borrow_mut_data()?[1..9].copy_from_slice(&pending.to_le_bytes());
        if new_bin != old {
            let mut data = vec![146, 72, 174, 224, 40, 253, 84, 174];
            data.extend_from_slice(&(first_bin + new_bin).to_le_bytes());
            invoke_signed(
                &Instruction {
                    program_id: DL,
                    data,
                    accounts: vec![rw(pair), ro(dl), ro(lo), ro(lo), ro(event), ro(dl)],
                },
                a,
                &[],
            )?;
        }
    }
    let (low, high) = funded_range(new_bin, ax, ay);
    let absolute = first_bin + new_bin;
    liq(add_data(
        ax,
        ay,
        absolute,
        first_bin + low,
        first_bin + high,
    ))?;
    #[cfg(feature = "live-rate")]
    {
        // DLMM floors each weighted deposit. Return only the measured
        // change from this call, never an existing working-account balance.
        let dx = read(bx, 64)?.checked_sub(prior_x).ok_or(MATH)?;
        let dy = read(by, 64)?.checked_sub(prior_y).ok_or(MATH)?;
        require(
            dx < (high - new_bin + 1) as u64 && dy < (new_bin - low + 1) as u64,
            E::Custom(5),
        )?;
        if dx > 0 || dy > 0 {
            liq(add_data(dx, dy, absolute, absolute, absolute))?;
        }
    }
    verify_position(pos, pair.key, &holder, first_bin, low, high)?;
    require(
        read(bx, 64)? == prior_x
            && read(by, 64)? == prior_y
            && active_bin(pair)? == (if extend { spot } else { absolute })
            && reserve_x
                .checked_add(added_x)
                .and_then(|v| v.checked_sub(delta.1))
                == Some(read(rx, 64)?)
            && reserve_y.checked_add(added_y) == Some(read(ry, 64)?)
            && native_before.checked_add(added_y) == Some(ry.lamports())
            && physical
                .checked_add(delta.0)
                .and_then(|v| v.checked_sub(delta.1))
                == Some(read(x, 36)?),
        E::Custom(5),
    )?;
    #[cfg(feature = "range-lab")]
    {
        let mut d = state.try_borrow_mut_data()?;
        if init || extend {
            d[68] = section + 1;
        }
        if extend {
            return Ok(());
        }
        d[69] = section;
    }
    if !init {
        ledger.delta(pid, now, delta.0, delta.1)?;
    }
    plan.commit(state, now)
}
#[cfg(test)]
mod tests {
    use super::*;
    #[cfg(feature = "range-lab")]
    #[test]
    fn limit_direct_movement_without_stepping_past_edge() {
        assert_eq!(adjacent(13, 2906, 7843, None), Some(12));
        assert_eq!(adjacent(13, 7843, 2906, None), Some(14));
        assert_eq!(adjacent(13, 40, 41, Some(8)), Some(12));
        assert_eq!(adjacent(13, 1000, 1001, Some(13)), Some(13));
        assert_eq!(adjacent(13, 0, 12, Some(13)), Some(13));
        assert_eq!(adjacent(0, 1, 2, None), None);
        assert_eq!(adjacent(69, 2, 1, None), None);
    }

    #[cfg(feature = "range-lab")]
    #[test]
    fn ladder_exhausts_only_the_committed_launch_allocation() {
        assert_eq!(allocation(0).unwrap(), 8_400_000_000);
        let mut left = 100_000_000_000u64;
        for index in 0..POSITIONS {
            let n = allocation(index).unwrap();
            assert!(n >= 10_000 && n <= left);
            left -= n;
            assert_eq!(left == 0, index + 1 == POSITIONS);
        }
        assert!(allocation(POSITIONS).is_err());
    }
    #[cfg(feature = "live-rate")]
    #[test]
    fn price_ladder_conserves_weights_and_stays_on_the_correct_side() {
        for center in 0..70 {
            for (x, y) in [
                (50_000_000_000, 50_000_000_000),
                (0, 10_001),
                (10_000, 1),
                (1, 0),
                (7, 8),
            ] {
                let (low, high) = funded_range(center, x, y);
                let data = add_data(x, y, center, low, high);
                let (mut sx, mut sy) = (0u32, 0u32);
                assert_eq!(data.len(), 28 + 8 * (high - low + 1) as usize);
                for (row, id) in data[28..].chunks_exact(8).zip(low..=high) {
                    assert_eq!(row[..4], id.to_le_bytes());
                    let a = u16::from_le_bytes([row[4], row[5]]) as u32;
                    let b = u16::from_le_bytes([row[6], row[7]]) as u32;
                    assert_eq!(a > 0, id >= center && x > 0);
                    assert_eq!(b > 0, id <= center && y > 0);
                    assert!(a + b > 0);
                    sx += a;
                    sy += b;
                }
                assert_eq!(sx, if x == 0 { 0 } else { 10_000 });
                assert_eq!(sy, if y == 0 { 0 } else { 10_000 });
            }
        }
    }
    #[test]
    fn boundaries() {
        assert_eq!(MINT_TURNS as u64 * INTERVAL, 3 * 3600);
        assert_eq!(BURN_TURNS as u64 * INTERVAL, 6 * 3600);
        assert_eq!(bin_for(35, 50000, 50090).unwrap(), Some(33));
        assert_eq!(bin_for(35, 50000, 54500).unwrap(), None);
        assert_eq!(bin_for(35, 50000, 45500).unwrap(), None);
        assert!(bin_for(-1, 50000, 50090).is_err());
        assert!(bin_for(70, 50000, 50090).is_err());
        assert!(bin_for(35, 0, 10).is_err());
        assert!(bin_for(35, 10, 0).is_err());
    }

    #[test]
    fn only_live_depth_on_the_inclusive_path_blocks_a_move() {
        let mut bins = vec![0u8; BIN_COUNT * BIN_SIZE];
        for (old, to) in [(35, 33), (33, 35), (0, 69), (69, 0)] {
            for i in 0..BIN_COUNT {
                for field in [0, 8, 16, 32, 47, 48, 80, 96, 112, 128, 136] {
                    let byte = i * BIN_SIZE + field;
                    bins[byte] = 1;
                    let blocked = (old.min(to)..=old.max(to)).contains(&(i as i32))
                        && matches!(field, 0 | 8 | 32 | 47 | 112 | 128);
                    assert_eq!(
                        reseed_bin(old, Some(to), &bins, true),
                        Ok(if blocked { old } else { to })
                    );
                    if field >= 112 {
                        assert_eq!(reseed_bin(old, Some(to), &bins, false), Ok(to));
                    }
                    bins[byte] = 0;
                }
            }
        }
        assert_eq!(reseed_bin(0, None, &bins, true), Ok(0));
        assert_eq!(reseed_bin(69, Some(69), &bins, true), Ok(69));
        assert!(reseed_bin(35, Some(33), &bins[..100], true).is_err());
        assert!(reseed_bin(35, Some(70), &bins, true).is_err());
        assert!(reseed_bin(-1, None, &bins, true).is_err());
    }

    #[test]
    fn order_modes_and_unknown_layouts() {
        let mut pair = [0; 904];
        assert_eq!(supports_orders(&pair), Ok(true));
        for offset in [264, 408] {
            pair[offset] = 1;
            assert_eq!(supports_orders(&pair), Ok(false));
            pair[offset] = 0;
        }
        pair[35] = 1;
        assert_eq!(supports_orders(&pair), Ok(false));
        pair[35] = 2;
        assert_eq!(supports_orders(&pair), Ok(true));
        pair[35] = 3;
        assert!(supports_orders(&pair).is_err());
        assert!(supports_orders(&pair[..200]).is_err());
    }

    fn obs(price: u64, prior: u64) -> Observation {
        Observation {
            price,
            prior,
            high: price.max(prior),
        }
    }

    #[test]
    fn three_hours_then_continuous_band() {
        let mut plan = MintSchedule::default();
        assert_eq!(plan.advance(100_000, &obs(100, 100)), Ok((0, 0, 0)));
        let (mut deposits, mut sales) = (0, 0);
        for turn in 1..=12 {
            let reading = if turn == 1 {
                obs(200, 100)
            } else {
                obs(196, 200)
            };
            let (lp, sale, burn) = plan.advance(100_000 + deposits + sales, &reading).unwrap();
            assert_eq!(burn, 0);
            deposits += lp;
            sales += sale;
            assert_eq!(deposits + sales, 10_000 * turn / 12);
            assert_eq!(sales, (deposits + sales) / 10);
        }
        assert_eq!((deposits, sales), (9_000, 1_000));
        assert_eq!(plan.upcoming, [0; 11]);
        for _ in 0..30 {
            // 98/95 - 1 = 3/95, times 1/10 of 22.8M, over 12 updates.
            assert_eq!(plan.advance(22_800_000, &obs(196, 200)), Ok((5400, 600, 0)));
        }
        assert_eq!(
            plan.advance(22_800_000, &obs(200, 200)),
            Ok((9000, 1000, 0))
        );
    }

    #[test]
    fn overlapping_grants_and_missed_publications() {
        let mut plan = MintSchedule::default();
        plan.advance(120_000, &obs(100, 100)).unwrap();
        // Even if an intermediate 110 publication was missed, use 100 -> 120 once.
        assert_eq!(plan.advance(120_000, &obs(116, 120)), Ok((180, 20, 0)));
        assert_eq!(plan.advance(240_000, &obs(126, 120)), Ok((270, 30, 0)));
        for _ in 0..10 {
            assert_eq!(plan.advance(240_000, &obs(126, 126)), Ok((270, 30, 0)));
        }
        assert_eq!(plan.advance(240_000, &obs(126, 126)), Ok((90, 10, 0)));
        assert_eq!(plan.upcoming, [0; 11]);
        assert_eq!(plan.advance(1, &obs(125, 125)), Err(E::Custom(1)));
    }

    #[test]
    fn burn_cancels_unissued_grant_and_keeps_six_hour_rate() {
        let mut plan = MintSchedule::default();
        plan.advance(2_400_000, &obs(200, 100)).unwrap();
        assert_eq!(plan.advance(2_400_000, &obs(190, 200)), Ok((0, 0, 1000)));
        assert_eq!(plan.upcoming, [0; 11]);
        for _ in 0..25 {
            assert_eq!(plan.advance(2_400_000, &obs(180, 200)), Ok((0, 0, 2000)));
        }
        assert_eq!(plan.advance(22_800_000, &obs(192, 200)), Ok((1800, 200, 0)));
    }

    #[test]
    fn integer_rounding_and_limits() {
        for amount in (0..120).chain([u64::MAX]) {
            let mut plan = MintSchedule::default();
            let mut issued = 0;
            for i in 1..=12 {
                issued += plan.release(if i == 1 { amount } else { 0 }).unwrap();
                assert_eq!(u128::from(issued), u128::from(amount) * i / 12);
            }
        }
        let mut plan = MintSchedule::default();
        assert_eq!(plan.advance(u64::MAX, &obs(u64::MAX, 1)), Err(MATH));
        let mut full = MintSchedule {
            high: u64::MAX,
            ..Default::default()
        };
        let (lp, sale, _) = full.advance(u64::MAX, &obs(u64::MAX, u64::MAX)).unwrap();
        assert_eq!(lp + sale, u64::MAX / (19 * 10 * 12));
    }
}

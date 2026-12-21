//! Integrated DAMM v2 router and historical offline comparisons.
#![allow(unexpected_cfgs)]
#[cfg(feature = "damm-v2")]
mod bootstrap;
#[cfg(feature = "damm-v2")]
mod curve;
#[cfg(any(feature = "live-rate", feature = "damm-v2"))]
mod live;
#[cfg(not(feature = "damm-v2"))]
mod market;
#[cfg(feature = "damm-v2")]
#[path = "damm.rs"]
mod market;
#[cfg(feature = "damm-v2")]
#[path = "../../observation/src/venue_fees.rs"]
mod venue_fees;
#[cfg(all(feature = "damm-v2", feature = "wide-grid"))]
compile_error!("Choose DAMM v2 or a historical DLMM build, never both.");
#[cfg(all(feature = "live-rate", not(feature = "damm-v2")))]
mod randomness;
mod router;
use router::*;
#[cfg(all(feature = "mainnet", feature = "local-fixture"))]
compile_error!("The mainnet and fixture bindings are mutually exclusive.");
#[cfg(not(any(feature = "local-fixture", feature = "mainnet")))]
compile_error!("Select mainnet with public bindings or local-fixture.");
use solana_account_info::AccountInfo;
use solana_cpi::invoke_signed;
use solana_instruction::{AccountMeta as Meta, Instruction};
use solana_program_error::{ProgramError as E, ProgramResult};
use solana_pubkey::Pubkey as Key;
use solana_sysvar::{clock::Clock, Sysvar};
#[cfg(any(feature = "local-fixture", feature = "mainnet"))]
solana_program_entrypoint::entrypoint!(process);

#[cfg(not(feature = "mainnet"))]
const X: Key = Key::new_from_array([73; 32]);
#[cfg(feature = "mainnet")]
const X: Key = Key::from_str_const(env!("REBASE_X"));
const Y: Key = Key::from_str_const("So11111111111111111111111111111111111111112");
#[cfg(not(feature = "mainnet"))]
const FEED: Key = Key::new_from_array([77; 32]);
#[cfg(feature = "mainnet")]
const FEED: Key = Key::from_str_const(env!("REBASE_OBSERVER"));
const TOKEN: Key = Key::from_str_const("TokenkegQfeZyiNwAJbNbGKPFXCWuBvf9Ss623VQ5DA");
#[cfg(not(feature = "damm-v2"))]
const DL: Key = Key::from_str_const("LBUZKhRxPF3XUpBCjp4YzTKgLccjZhTSDM9YuVaPwxo");
#[cfg(not(feature = "damm-v2"))]
const FIXTURE: [Key; 6] = [
    Key::from_str_const("6u8DApoDU1vHG18rkwZWSV329oGEn8QEo1Y4fu6Qpdnd"),
    Key::from_str_const("EErpABwCgCT6sF6hFti6YKXMNRFc2PCXPK6p4gZr2yMb"),
    Key::from_str_const("9HZvuEggKSjo6nPYqbzyHPgU86L1XLPtxQVn9eSnJYQp"),
    Key::from_str_const("4jPSn6oY3aiTPgonAxxaHHxQWUSSjoG4njoMPoPyHu5c"),
    Key::from_str_const("91286SpsWtFy2mLFmuds3yaZr6E9nAGscvPNizTmMahX"),
    Key::from_str_const("D1ZN9Wj1fRSUQfCjhvnu1hqDMT7hzjzBBpi12nVniYD6"),
];
const UNIT: u128 = 1_000_000;
const INTERVAL: u64 = 900;
const PERIODS: u64 = 24;
#[cfg(not(feature = "damm-v2"))]
const SALE_LIMIT: u64 = 10_000_000; // Archived DLMM only.
const MATH: E = E::ArithmeticOverflow;
fn require(valid: bool, why: E) -> ProgramResult {
    if valid {
        Ok(())
    } else {
        Err(why)
    }
}
fn read(a: &AccountInfo, i: usize) -> Result<u64, E> {
    let d = a.try_borrow_data()?;
    Ok(u64::from_le_bytes(
        d.get(i..i + 8)
            .ok_or(E::InvalidAccountData)?
            .try_into()
            .map_err(|_| E::InvalidAccountData)?,
    ))
}
fn derived(id: &Key, seed: &[u8]) -> Key {
    Key::find_program_address(&[seed], id).0
}
fn asset(a: &AccountInfo, mint: &Key, owner: &Key) -> ProgramResult {
    require(
        a.is_writable && a.owner == &TOKEN && a.data_len() == 165,
        E::InvalidAccountData,
    )?;
    if *mint == Y {
        let amount = read(a, 64)?;
        require(
            a.lamports()
                .checked_sub(read(a, 113)?)
                .is_some_and(|backing| backing >= amount),
            E::InvalidAccountData,
        )?;
    }
    let d = a.try_borrow_data()?;
    require(
        &d[0..32] == mint.as_ref()
            && &d[32..64] == owner.as_ref()
            && d[108] == 1
            && d[72..76] == [0; 4]
            && d[109..113] == u32::from(*mint == Y).to_le_bytes()
            && d[129..133] == [0; 4],
        E::InvalidAccountData,
    )
}
fn validate_mints<'a>(x: &AccountInfo<'a>, y: &AccountInfo<'a>, issuer: &Key) -> ProgramResult {
    require(
        *x.key == X && x.is_writable && *y.key == Y,
        E::InvalidAccountData,
    )?;
    for (m, decimals) in [(x, 6), (y, 9)] {
        require(
            m.owner == &TOKEN && m.data_len() == 82,
            E::InvalidAccountData,
        )?;
        let d = m.try_borrow_data()?;
        require(
            d[44..46] == [decimals, 1] && d[46..50] == [0; 4],
            E::InvalidAccountData,
        )?;
        if m.key == &Y {
            require(d[..4] == [0; 4], E::InvalidAccountData)?;
        } else if INTEGRATED {
            require(
                d[..4] == [1, 0, 0, 0] && &d[4..36] == issuer.as_ref(),
                E::InvalidAccountData,
            )?;
        }
    }
    Ok(())
}
#[cfg(any(not(feature = "damm-v2"), test))]
fn min_receive(sale: bool, amount: u64, price: u64) -> Result<u64, E> {
    let (numerator, denominator) = if sale {
        (u128::from(amount) * u128::from(price), UNIT)
    } else {
        (u128::from(amount) * UNIT, u128::from(price))
    };
    require(price > 0, E::InvalidArgument)?;
    let min = u64::try_from(
        numerator
            .checked_mul(99)
            .ok_or(MATH)?
            .div_ceil(denominator * 100),
    )
    .map_err(|_| MATH)?;
    require(min > 0, E::InvalidArgument)?;
    Ok(min)
}

pub fn process(pid: &Key, a: &[AccountInfo], data: &[u8]) -> ProgramResult {
    let clock = Clock::get()?;
    #[cfg(feature = "mainnet")]
    require(
        *pid == Key::from_str_const(env!("REBASE_ROUTER")),
        E::IncorrectProgramId,
    )?;
    // Only the local VM can install fixture bytes at this System Program PDA.
    #[cfg(feature = "local-fixture")]
    require(
        *pid == derived(&Key::default(), b"bungeefi-treasury-lab")
            && clock.epoch == 0
            && clock.epoch_start_timestamp == 0
            && clock.slot >= 500_000_000,
        E::IncorrectProgramId,
    )?;
    #[cfg(feature = "damm-v2")]
    if data == [6] {
        return bootstrap::prepare(pid, a);
    }
    #[cfg(feature = "damm-v2")]
    if data == [7] {
        return market::claim_fees(pid, a);
    }
    #[cfg(feature = "integrated")]
    match data {
        [10, args @ ..] if args.len() == 10 && a.len() == 5 => {
            #[cfg(feature = "damm-v2")]
            require(a[1].owner == pid, E::UninitializedAccount)?;
            let mut deposit = [0u8; 11];
            deposit[1..].copy_from_slice(args);
            return farm_lab::process(pid, a, &deposit);
        }
        // The farm validates all seven accounts and pays rewards only on full exit.
        [11] if a.len() == 7 => return farm_lab::process(pid, a, &[1]),
        [10..=12, ..] => return Err(E::InvalidInstructionData),
        _ => {}
    }
    #[cfg(all(feature = "live-rate", not(feature = "damm-v2")))]
    if data == [4] {
        let now = u64::try_from(clock.unix_timestamp).map_err(|_| MATH)?;
        return live::request_interval(pid, a, now);
    }
    let (a, ledger) = Ledger::split(pid, a, data)?;
    if data == [2] || data == [3] || (cfg!(feature = "range-lab") && data == [5]) {
        return market::tick(pid, a, data == [3], data == [5], ledger);
    }
    let sale = match data {
        [0] => true,
        [1] => false,
        _ => return Err(E::InvalidInstructionData),
    };
    #[cfg(feature = "damm-v2")]
    let [book, feed, auth, base, sol, pool, rx, ry, authority, event, x, y, token, dl] = a
    else {
        return Err(E::NotEnoughAccountKeys);
    };
    #[cfg(not(feature = "damm-v2"))]
    let [book, feed, auth, base, sol, pool, rx, ry, oracle, bins, event, x, y, token, dl] = a
    else {
        return Err(E::NotEnoughAccountKeys);
    };
    for (i, acc) in a.iter().enumerate() {
        require(!a[..i].iter().any(|v| v.key == acc.key), E::InvalidArgument)?;
    }
    let (signer, bump) = Key::find_program_address(&[b"treasury"], pid);
    require(
        auth.key == &signer
            && *book.key == derived(pid, b"book")
            && *base.key == derived(pid, b"asset")
            && *sol.key == derived(pid, b"proceeds"),
        E::InvalidSeeds,
    )?;
    record(pid, book, BOOK_LEN)?;
    #[cfg(not(feature = "damm-v2"))]
    {
        require(
            *dl.key == DL && dl.executable && *token.key == TOKEN && token.executable,
            E::IncorrectProgramId,
        )?;
        validate_mints(x, y, &derived(pid, b"mint"))?;
        for (i, k) in FIXTURE.iter().enumerate() {
            #[cfg(feature = "range-lab")]
            if i == 4 {
                array_check(
                    bins,
                    pool.key,
                    active_bin(pool)?.div_euclid(BIN_COUNT as i32),
                )?;
                continue;
            }
            require(*a[5 + i].key == *k, E::InvalidArgument)?;
        }
        for k in [pool, oracle, bins] {
            require(k.is_writable && *k.owner == DL, E::InvalidAccountData)?;
        }
        asset(rx, &X, pool.key)?;
        asset(ry, &Y, pool.key)?;
    }
    #[cfg(feature = "damm-v2")]
    let venue = market::validate_venue(
        pool,
        rx,
        ry,
        authority,
        event,
        x,
        y,
        token,
        dl,
        &derived(pid, b"mint"),
    )?;
    asset(base, &X, &signer)?;
    asset(sol, &Y, &signer)?;
    let now = u64::try_from(clock.unix_timestamp).map_err(|_| MATH)?;
    let Observation { price, high, .. } = observation(feed, now)?;
    require(price <= high, E::Custom(1))?;
    let mut state = [0u64; 6];
    for (i, n) in state.iter_mut().enumerate() {
        *n = read(book, 1 + 8 * i)?;
    }
    let [pending, accounted, start, budget, last, spent] = state;
    require(
        read(base, 64)? >= pending && read(sol, 64)? >= accounted,
        E::InsufficientFunds,
    )?;
    let last_offset = if sale { 49 } else { 57 };
    let supply = read(x, 36)?;
    #[cfg(feature = "damm-v2")]
    let (depth, output_cap) = venue.depth(sale)?;
    #[cfg(not(feature = "damm-v2"))]
    let (depth, output_cap) = if INTEGRATED {
        active_depth(pool, bins, sale)?
    } else {
        (u64::MAX, u64::MAX)
    };
    let (src, dst, amount) = if sale {
        require(
            u128::from(price) * 100 > u128::from(high) * 95 && pending > 0,
            E::Custom(2),
        )?;
        #[cfg(feature = "damm-v2")]
        let amount = venue.sale_amount(pending.min(depth), price, output_cap)?;
        #[cfg(not(feature = "damm-v2"))]
        let amount = if INTEGRATED {
            pending.min(SALE_LIMIT).min(depth)
        } else {
            pending
        };
        state[0] = pending - amount;
        (base, sol, amount)
    } else {
        require(
            u128::from(price) * 5 <= u128::from(high) * 4 && accounted > 0,
            E::Custom(2),
        )?;
        let turn = now / INTERVAL;
        require(turn + 1 > last, E::Custom(3))?;
        let (origin, cap, used) =
            if budget == 0 || turn >= start.checked_add(PERIODS).ok_or(MATH)? {
                (turn, accounted, 0)
            } else {
                (start, budget, spent)
            };
        let slot = turn.checked_sub(origin).ok_or(MATH)?;
        let amount = (cap / PERIODS + u64::from(slot < cap % PERIODS))
            .min(accounted)
            .min(depth)
            .min(cap.checked_sub(used).ok_or(MATH)?);
        #[cfg(feature = "damm-v2")]
        let amount = venue.buy_amount(amount, price, output_cap)?;
        #[cfg(not(feature = "damm-v2"))]
        require(amount > 0, E::Custom(4))?;
        state = [
            pending,
            accounted - amount,
            origin,
            cap,
            turn + 1,
            used.checked_add(amount).ok_or(MATH)?,
        ];
        (sol, base, amount)
    };
    if INTEGRATED {
        elapsed(now, read(book, last_offset)?)?;
        if !sale {
            ledger.reconcile(pid, now, supply)?;
        }
    }
    let before = read(src, 64)?;
    let old = read(dst, 64)?;
    let (in_vault, out_vault) = if sale { (rx, ry) } else { (ry, rx) };
    let reserve_in = read(in_vault, 64)?;
    let reserve_out = read(out_vault, 64)?;
    let lamports = sol.lamports();
    require(before >= amount, E::InsufficientFunds)?;
    #[cfg(feature = "damm-v2")]
    let min = venue.minimum(sale, amount, price)?;
    #[cfg(not(feature = "damm-v2"))]
    let min = min_receive(sale, amount, price)?;
    let seeds: &[&[u8]] = &[b"treasury", &[bump]];
    #[cfg(feature = "damm-v2")]
    market::swap(a, auth, src, dst, amount, min, false, seeds)?;
    #[cfg(not(feature = "damm-v2"))]
    {
        let mut args = vec![248, 198, 158, 145, 225, 117, 135, 200];
        args.extend_from_slice(&amount.to_le_bytes());
        args.extend_from_slice(&min.to_le_bytes());
        let rw = |acc: &AccountInfo| Meta::new(*acc.key, false);
        let ro = |acc: &AccountInfo| Meta::new_readonly(*acc.key, false);
        let swap = Instruction {
            program_id: DL,
            data: args,
            accounts: vec![
                rw(pool),
                ro(dl),
                rw(rx),
                rw(ry),
                rw(src),
                rw(dst),
                ro(x),
                ro(y),
                rw(oracle),
                ro(dl),
                Meta::new_readonly(signer, true),
                ro(token),
                ro(token),
                ro(event),
                ro(dl),
                rw(bins),
            ],
        };
        invoke_signed(&swap, &a[2..], &[seeds])?;
    }
    let got = read(dst, 64)?.checked_sub(old).ok_or(MATH)?;
    require(
        got >= min
            && got <= output_cap
            && before.checked_sub(read(src, 64)?) == Some(amount)
            && read(in_vault, 64)?.checked_sub(reserve_in) == Some(amount)
            && reserve_out.checked_sub(read(out_vault, 64)?) == Some(got)
            && read(x, 36)? == supply
            && if sale {
                sol.lamports().checked_sub(lamports) == Some(got)
            } else {
                lamports.checked_sub(sol.lamports()) == Some(amount)
            },
        E::Custom(5),
    )?;
    if sale {
        state[1] = accounted.checked_add(got).ok_or(MATH)?;
    } else {
        let mut data = vec![8u8];
        data.extend_from_slice(&got.to_le_bytes());
        let burn = Instruction {
            program_id: TOKEN,
            data,
            accounts: vec![
                Meta::new(*base.key, false),
                Meta::new(*x.key, false),
                Meta::new_readonly(signer, true),
            ],
        };
        invoke_signed(
            &burn,
            &[base.clone(), x.clone(), auth.clone(), token.clone()],
            &[seeds],
        )?;
        require(
            read(base, 64)? == old && supply.checked_sub(read(x, 36)?) == Some(got),
            E::Custom(6),
        )?;
        ledger.delta(pid, now, 0, got)?;
    }
    let mut d = book.try_borrow_mut_data()?;
    for (i, n) in state.iter().enumerate() {
        d[1 + 8 * i..9 + 8 * i].copy_from_slice(&n.to_le_bytes());
    }
    if INTEGRATED {
        d[last_offset..last_offset + 8].copy_from_slice(&now.to_le_bytes());
    }
    Ok(())
}

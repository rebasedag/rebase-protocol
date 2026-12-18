//! Integrated SOL vault and isolated SBF fixture. Review docs/protocol.md before changing the account contract.
use crate::stream::{split, Position, Result, Stream, MATH};
use solana_account_info::AccountInfo;
use solana_cpi::{invoke, invoke_signed};
use solana_instruction::{AccountMeta, Instruction};
use solana_program_error::{ProgramError as Error, ProgramResult};
use solana_pubkey::Pubkey;
use solana_system_interface::instruction as system;
use solana_sysvar::{clock::Clock, rent::Rent, Sysvar};

const SYS: Pubkey = Pubkey::new_from_array([0; 32]);
const TOKEN: Pubkey = Pubkey::from_str_const("TokenkegQfeZyiNwAJbNbGKPFXCWuBvf9Ss623VQ5DA");
// Public keys bound at build time. There is no recipient setter.
#[cfg(not(feature = "mainnet"))]
const FEE: Pubkey = Pubkey::new_from_array([51; 32]);
#[cfg(feature = "mainnet")]
const FEE: Pubkey = Pubkey::from_str_const(env!("REBASE_FEE_WALLET"));
#[cfg(not(feature = "mainnet"))]
const MINT: Pubkey = Pubkey::new_from_array([73; 32]);
#[cfg(feature = "mainnet")]
const MINT: Pubkey = Pubkey::from_str_const(env!("REBASE_X"));
#[cfg(feature = "integrated")]
const ISSUER_SEED: &[u8] = b"mint";
#[cfg(not(feature = "integrated"))]
const ISSUER_SEED: &[u8] = b"issue";
pub const FARM_LEN: usize = if cfg!(feature = "integrated") { 73 } else { 65 };
const FARM_TAG: u8 = if cfg!(feature = "integrated") { 2 } else { 1 };
const POS_LEN: usize = 49;

// Fixture-only builds must reject a live clock.
fn checked_clock() -> Result<i64> {
    let c = Clock::get()?;
    #[cfg(not(feature = "mainnet"))]
    check(
        c.epoch == 0 && c.epoch_start_timestamp == 0,
        Error::InvalidArgument,
    )?;
    Ok(c.unix_timestamp)
}

fn check(ok: bool, error: Error) -> ProgramResult {
    if ok {
        Ok(())
    } else {
        Err(error)
    }
}
fn word<const N: usize>(buf: &[u8], at: usize) -> Result<[u8; N]> {
    buf.get(at..at + N)
        .ok_or(Error::InvalidAccountData)?
        .try_into()
        .map_err(|_| Error::InvalidAccountData)
}
fn number(buf: &[u8], at: usize) -> Result<u64> {
    Ok(u64::from_le_bytes(word(buf, at)?))
}
fn decimal(buf: &[u8], at: usize) -> Result<u128> {
    Ok(u128::from_le_bytes(word(buf, at)?))
}
fn unique(accounts: &[AccountInfo]) -> ProgramResult {
    for (i, a) in accounts.iter().enumerate() {
        check(
            !accounts[..i].iter().any(|b| b.key == a.key),
            Error::InvalidArgument,
        )?;
    }
    Ok(())
}
fn transfer<'a>(
    user: &AccountInfo<'a>,
    dest: &AccountInfo<'a>,
    sys: &AccountInfo<'a>,
    n: u64,
) -> ProgramResult {
    if n == 0 {
        return Ok(());
    }
    let before = user.lamports();
    let old = dest.lamports();
    invoke(
        &system::transfer(user.key, dest.key, n),
        &[user.clone(), dest.clone(), sys.clone()],
    )?;
    check(
        dest.lamports().checked_sub(old) == Some(n)
            && before.checked_sub(user.lamports()) == Some(n),
        Error::InvalidAccountData,
    )
}
fn state<'a>(
    id: &Pubkey,
    account: &AccountInfo<'a>,
    create: Option<(&AccountInfo<'a>, &AccountInfo<'a>)>,
    seeds: &[&[u8]],
    size: usize,
    tag: u8,
) -> Result<bool> {
    let (key, bump) = Pubkey::find_program_address(seeds, id);
    check(key == *account.key, Error::InvalidSeeds)?;
    check(
        account.is_writable && !account.executable,
        Error::InvalidAccountData,
    )?;
    let fresh = account.owner == &SYS && account.try_borrow_data()?.is_empty();
    if fresh {
        let (user, sys) = create.ok_or(Error::UninitializedAccount)?;
        let needed = Rent::get()?
            .minimum_balance(size)
            .saturating_sub(account.lamports());
        transfer(user, account, sys, needed)?;
        let bytes = [bump];
        let mut signed = seeds.to_vec();
        signed.push(&bytes);
        for instruction in [
            system::allocate(account.key, size as u64),
            system::assign(account.key, id),
        ] {
            invoke_signed(&instruction, &[account.clone(), sys.clone()], &[&signed])?;
        }
        let mut bytes = account.try_borrow_mut_data()?;
        check(
            account.owner == id && bytes.len() == size,
            Error::InvalidAccountData,
        )?;
        bytes[0] = tag;
    }
    let bytes = account.try_borrow_data()?;
    check(
        account.owner == id && bytes.len() == size && bytes[0] == tag,
        Error::InvalidAccountData,
    )?;
    Ok(fresh)
}

fn load_farm<'a>(
    pid: &Pubkey,
    farm: &AccountInfo<'a>,
    create: Option<(&AccountInfo<'a>, &AccountInfo<'a>)>,
) -> Result<Stream> {
    if state(pid, farm, create, &[b"farm"], FARM_LEN, FARM_TAG)? {
        return Ok(Stream::default());
    }
    let a = farm.try_borrow_data()?;
    Ok(Stream {
        total: number(&a, 1)?,
        last: number(&a, 9)?,
        index: decimal(&a, 17)?,
        issued: number(&a, 33)?,
        remainder: number(&a, 41)?,
        supply: number(&a, 49)?,
        peak: number(&a, 57)?,
        #[cfg(feature = "integrated")]
        claimed: number(&a, 65)?,
    })
}

/// The integrated DAMM launch activates a preallocated, empty farm once.
/// This also permits rebases with no farmers and no synthetic deposit.
#[cfg(feature = "integrated")]
pub fn activate(pid: &Pubkey, farm: &AccountInfo) -> ProgramResult {
    check(
        *farm.key == Pubkey::find_program_address(&[b"farm"], pid).0
            && farm.owner == pid
            && farm.is_writable
            && !farm.executable
            && farm.try_borrow_data()?[..] == [0; FARM_LEN],
        Error::InvalidAccountData,
    )?;
    farm.try_borrow_mut_data()?[0] = FARM_TAG;
    store_farm(&Stream::default(), farm)
}

fn store_farm(f: &Stream, farm: &AccountInfo) -> ProgramResult {
    let mut a = farm.try_borrow_mut_data()?;
    a[1..9].copy_from_slice(&f.total.to_le_bytes());
    a[9..17].copy_from_slice(&f.last.to_le_bytes());
    a[17..33].copy_from_slice(&f.index.to_le_bytes());
    a[33..41].copy_from_slice(&f.issued.to_le_bytes());
    a[41..49].copy_from_slice(&f.remainder.to_le_bytes());
    a[49..57].copy_from_slice(&f.supply.to_le_bytes());
    a[57..65].copy_from_slice(&f.peak.to_le_bytes());
    #[cfg(feature = "integrated")]
    a[65..73].copy_from_slice(&f.claimed.to_le_bytes());
    Ok(())
}

fn store(f: &Stream, p: &Position, farm: &AccountInfo, pos: &AccountInfo) -> ProgramResult {
    store_farm(f, farm)?;
    let mut b = pos.try_borrow_mut_data()?;
    b[1..9].copy_from_slice(&p.balance.to_le_bytes());
    b[9..25].copy_from_slice(&p.checkpoint.to_le_bytes());
    b[25..41].copy_from_slice(&p.unpaid.to_le_bytes());
    Ok(())
}

fn accrue(pid: &Pubkey, farm: &AccountInfo, now: u64) -> Result<Stream> {
    #[cfg(target_os = "solana")]
    check(
        u64::try_from(checked_clock()?).ok() == Some(now),
        Error::InvalidArgument,
    )?;
    let mut f = load_farm(pid, farm, None)?;
    f.advance(now)?;
    Ok(f)
}

/// Accrue only. When sizing an integrated market action use reconcile instead
/// so that independent holder burns are deducted from economic supply.
pub fn checkpoint(pid: &Pubkey, farm: &AccountInfo, now: u64) -> Result<u64> {
    let f = accrue(pid, farm, now)?;
    store_farm(&f, farm)?;
    Ok(f.supply)
}

/// Before a market action, pass the validated pre-CPI SPL mint supply.
/// Burn timing is unknown. Account at observation time after settling elapsed
/// emissions, without undoing an accrued peak or charging a prior burn twice.
#[cfg(feature = "integrated")]
pub fn reconcile(pid: &Pubkey, farm: &AccountInfo, now: u64, physical: u64) -> Result<u64> {
    let mut f = accrue(pid, farm, now)?;
    f.observe_mint(physical)?;
    store_farm(&f, farm)?;
    Ok(f.supply)
}

/// Internal router call only. The calling path must measure the pinned mint's
/// actual market deltas and propagate errors to roll back the entire action.
pub fn market_delta(
    pid: &Pubkey,
    farm: &AccountInfo,
    now: u64,
    minted: u64,
    burned: u64,
) -> ProgramResult {
    let mut f = accrue(pid, farm, now)?;
    f.market(minted, burned)?;
    store_farm(&f, farm)
}

pub fn process(id: &Pubkey, accounts: &[AccountInfo], data: &[u8]) -> ProgramResult {
    let (tag, args) = data.split_first().ok_or(Error::InvalidInstructionData)?;
    let (count, len) = match tag {
        0 => (5, 10),
        1 => (7, 0),
        _ => return Err(Error::InvalidInstructionData),
    };
    check(
        args.len() == len && accounts.len() == count,
        Error::InvalidInstructionData,
    )?;
    unique(accounts)?;
    let [user, farm, pos, rest @ ..] = accounts else {
        return Err(Error::NotEnoughAccountKeys);
    };
    check(user.is_signer, Error::MissingRequiredSignature)?;
    check(
        user.owner == &SYS && user.data_is_empty() && !user.executable && user.is_writable,
        Error::InvalidAccountData,
    )?;
    let timestamp = checked_clock()?;
    let deposit = if *tag == 0 {
        let (recipient, sys) = (&rest[0], &rest[1]);
        check(
            sys.key == &SYS && sys.executable && !sys.is_writable,
            Error::IncorrectProgramId,
        )?;
        check(
            recipient.is_writable
                && !recipient.executable
                && recipient.key == &FEE
                && recipient.owner == &SYS
                && recipient.data_is_empty(),
            Error::InvalidArgument,
        )?;
        // Reject invalid fee terms before any rent or allocation CPI.
        let (net, fee) = split(number(args, 0)?, u16::from_le_bytes(word(args, 8)?))?;
        Some((sys, recipient, net, fee))
    } else {
        None
    };
    let create = deposit.map(|(sys, ..)| (user, sys));
    let mut f = load_farm(id, farm, create)?;
    state(id, pos, create, &[b"stake", user.key.as_ref()], POS_LEN, 2)?;
    let mut p = {
        let b = pos.try_borrow_data()?;
        check(b[41..] == [0; 8], Error::InvalidAccountData)?;
        Position {
            balance: number(&b, 1)?,
            checkpoint: decimal(&b, 9)?,
            unpaid: decimal(&b, 25)?,
        }
    };
    // Returning the entire stake must leave a viable account for fractional credit.
    let reserve = pos
        .lamports()
        .checked_sub(p.balance)
        .ok_or(Error::InvalidAccountData)?;
    check(
        Rent::get()?.is_exempt(reserve, POS_LEN),
        Error::InvalidAccountData,
    )?;
    // A clock regression cannot create backpay or freeze principal.
    let now = if *tag == 1 {
        u64::try_from(timestamp).unwrap_or(0).max(f.last)
    } else {
        u64::try_from(timestamp).map_err(|_| Error::InvalidArgument)?
    };
    f.advance_position(&mut p, now)?;
    match deposit {
        Some((sys, recipient, net, fee)) => {
            p.balance = p.balance.checked_add(net).ok_or(MATH)?;
            f.total = f.total.checked_add(net).ok_or(MATH)?;
            transfer(user, pos, sys, net)?;
            transfer(user, recipient, sys, fee)?;
        }
        None => {
            let [mint, dst, auth, token] = rest else {
                return Err(Error::NotEnoughAccountKeys);
            };
            let (issuer, bump) = Pubkey::find_program_address(&[ISSUER_SEED], id);
            check(
                auth.key == &issuer
                    && !auth.is_writable
                    && token.key == &TOKEN
                    && token.executable
                    && !token.is_writable,
                Error::IncorrectProgramId,
            )?;
            check(
                mint.key == &MINT
                    && !mint.executable
                    && mint.is_writable
                    && mint.owner == &TOKEN
                    && mint.data_len() == 82,
                Error::InvalidAccountData,
            )?;
            check(
                dst.is_writable && !dst.executable && dst.owner == &TOKEN && dst.data_len() == 165,
                Error::InvalidAccountData,
            )?;
            {
                let m = mint.try_borrow_data()?;
                check(
                    m[..4] == [1, 0, 0, 0]
                        && m[4..36] == issuer.to_bytes()
                        && m[44] == 6
                        && m[45] == 1
                        && m[46..50] == [0; 4],
                    Error::InvalidAccountData,
                )?;
                let t = dst.try_borrow_data()?;
                // A zero payout skips MintToChecked. Validate the classic SPL
                // option tags here too. Delegates and close authorities are legal.
                check(
                    t[..32] == MINT.to_bytes()
                        && t[32..64] == user.key.to_bytes()
                        && u32::from_le_bytes(word(&t, 72)?) <= 1
                        && t[108] == 1
                        && t[109..113] == [0; 4]
                        && u32::from_le_bytes(word(&t, 129)?) <= 1,
                    Error::InvalidAccountData,
                )?;
            }
            let prior_supply = number(&mint.try_borrow_data()?, 36)?;
            let (principal, due) = f.exit(&mut p, prior_supply)?;
            let paid = user.lamports().checked_add(principal).ok_or(MATH)?;
            let expected_supply = prior_supply.checked_add(due).ok_or(MATH)?;
            // A failed mint or receipt check rolls back the principal as well.
            store(&f, &p, farm, pos)?;
            **pos.try_borrow_mut_lamports()? = reserve;
            **user.try_borrow_mut_lamports()? = paid;
            if due == 0 {
                return Ok(());
            }
            let mut buf = vec![14u8]; // Classic SPL MintToChecked
            buf.extend_from_slice(&due.to_le_bytes());
            buf.push(6);
            let before = number(&dst.try_borrow_data()?, 64)?;
            let ix = Instruction {
                program_id: TOKEN,
                accounts: vec![
                    AccountMeta::new(MINT, false),
                    AccountMeta::new(*dst.key, false),
                    AccountMeta::new_readonly(issuer, true),
                ],
                data: buf,
            };
            invoke_signed(
                &ix,
                &[mint.clone(), dst.clone(), auth.clone(), token.clone()],
                &[&[ISSUER_SEED, &[bump]]],
            )?;
            return check(
                number(&dst.try_borrow_data()?, 64)?.checked_sub(before) == Some(due)
                    && number(&mint.try_borrow_data()?, 36)? == expected_supply,
                Error::InvalidAccountData,
            );
        }
    }
    store(&f, &p, farm, pos)
}

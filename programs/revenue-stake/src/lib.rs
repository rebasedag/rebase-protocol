//! Native SOL revenue for holders of one legacy SPL mint. See ../ABI.md.
//! No privileged instruction. The pool signs only checked reBase withdrawals.
#![allow(unexpected_cfgs)]

mod state;
#[cfg(test)]
mod tests;

use solana_account_info::AccountInfo;
use solana_cpi::invoke_signed;
use solana_instruction::{AccountMeta as Meta, Instruction};
use solana_program_error::{ProgramError as E, ProgramResult};
use solana_pubkey::Pubkey as Key;
use solana_system_interface::instruction as system;
use solana_sysvar::{clock::Clock, rent::Rent, Sysvar};
use state::{Pool, Stake, POOL_LEN, STAKE_LEN};

solana_program_entrypoint::entrypoint!(process);

const MINT: Key = Key::from_str_const("5tConchMtiR35zP76Vbz1uv8xoG5APhwchX36Cj8base");
const TOKEN: Key = Key::from_str_const("TokenkegQfeZyiNwAJbNbGKPFXCWuBvf9Ss623VQ5DA");
const ATA: Key = Key::from_str_const("ATokenGPvbdGVxr1b2hvZbsiqW5xWH25efTNsLJA8knL");
const BAD: E = E::InvalidAccountData;
const ARGS: E = E::InvalidInstructionData;
const MISMATCH: E = E::Custom(4);

fn check(ok: bool, err: E) -> ProgramResult {
    if ok {
        Ok(())
    } else {
        Err(err)
    }
}

#[derive(Clone, Copy, Debug, PartialEq, Eq)]
enum Action {
    Init,
    Stake(u64),
    Unstake(u64),
    Claim,
    Fund(u64),
}

impl Action {
    fn parse(data: &[u8]) -> Result<Self, E> {
        match data {
            [0] => Ok(Self::Init),
            [3] => Ok(Self::Claim),
            [tag, bytes @ ..] => {
                let amount = u64::from_le_bytes(bytes.try_into().map_err(|_| ARGS)?);
                check(amount != 0, ARGS)?;
                match tag {
                    1 => Ok(Self::Stake(amount)),
                    2 => Ok(Self::Unstake(amount)),
                    4 => Ok(Self::Fund(amount)),
                    _ => Err(ARGS),
                }
            }
            _ => Err(ARGS),
        }
    }

    fn accounts(self) -> usize {
        match self {
            Self::Init | Self::Unstake(_) => 7,
            Self::Stake(_) => 8,
            Self::Claim | Self::Fund(_) => 3,
        }
    }
}

fn program(a: &AccountInfo, key: &Key) -> ProgramResult {
    check(a.key == key && a.executable, E::IncorrectProgramId)
}

fn vacant(a: &AccountInfo) -> bool {
    *a.owner == Key::default() && a.data_is_empty() && !a.executable
}

fn associated(owner: &Key) -> Key {
    Key::find_program_address(&[owner.as_ref(), TOKEN.as_ref(), MINT.as_ref()], &ATA).0
}

fn mint(a: &AccountInfo) -> ProgramResult {
    check(a.key == &MINT && a.owner == &TOKEN && !a.executable, BAD)?;
    let d = a.try_borrow_data()?;
    // Legacy SPL, initialized with 6 decimals and no freeze authority.
    check(d.len() == 82 && d[44..50] == [6, 1, 0, 0, 0, 0], BAD)
}

fn tokens(a: &AccountInfo, owner: &Key) -> Result<u64, E> {
    check(a.owner == &TOKEN && !a.executable, BAD)?;
    let d = a.try_borrow_data()?;
    check(
        d.len() == 165
            && &d[..32] == MINT.as_ref()
            && &d[32..64] == owner.as_ref()
            && d[72..76] == [0; 4]
            && d[108] == 1
            && d[109..113] == [0; 4]
            && d[121..133] == [0; 12],
        BAD,
    )?;
    Ok(u64::from_le_bytes(d[64..72].try_into().map_err(|_| BAD)?))
}

fn validate(id: &Key, a: &[AccountInfo], action: Action) -> Result<(u8, u8), E> {
    check(a.len() == action.accounts(), ARGS)?;
    check(a[0].is_signer, E::MissingRequiredSignature)?;
    for (i, account) in a.iter().enumerate() {
        check(
            !a[..i].iter().any(|x| x.key == account.key),
            E::InvalidArgument,
        )?;
    }
    check(
        a[0].is_writable && !a[0].executable && a[1].is_writable,
        BAD,
    )?;
    let (pool, bump) = Key::find_program_address(&[b"pool"], id);
    check(a[1].key == &pool, E::InvalidSeeds)?;
    if action != Action::Init {
        check(a[1].owner == id && !a[1].executable, BAD)?;
    }
    match action {
        Action::Init => {
            check(vacant(&a[1]), E::AccountAlreadyInitialized)?;
            check(vacant(&a[0]) && a[2].is_writable, BAD)?;
            check(*a[2].key == associated(&pool), E::InvalidSeeds)?;
            mint(&a[3])?;
            program(&a[4], &TOKEN)?;
            program(&a[5], &Key::default())?;
            program(&a[6], &ATA)?;
            Ok((bump, 0))
        }
        Action::Fund(_) => {
            check(vacant(&a[0]), BAD)?;
            program(&a[2], &Key::default())?;
            Ok((bump, 0))
        }
        Action::Stake(_) | Action::Unstake(_) | Action::Claim => {
            let (stake, stake_bump) = Key::find_program_address(&[b"stake", a[0].key.as_ref()], id);
            check(a[2].key == &stake, E::InvalidSeeds)?;
            check(a[2].is_writable && !a[2].executable, BAD)?;
            if action != Action::Claim {
                check(a[3].is_writable && a[4].is_writable, BAD)?;
                check(*a[3].key == associated(&pool), E::InvalidSeeds)?;
                mint(&a[5])?;
                program(&a[6], &TOKEN)?;
                if matches!(action, Action::Stake(_)) {
                    check(*a[4].key == associated(a[0].key), E::InvalidSeeds)?;
                    program(&a[7], &Key::default())?;
                }
            }
            Ok((bump, stake_bump))
        }
    }
}

// Pre-existing lamports reduce setup cost but never enter the reward ledger.
fn allocate(a: &[AccountInfo], id: &Key, i: usize, len: usize, seeds: &[&[u8]]) -> ProgramResult {
    let target = &a[i];
    check(vacant(target), E::AccountAlreadyInitialized)?;
    let top_up = Rent::get()?
        .minimum_balance(len)
        .saturating_sub(target.lamports());
    if top_up != 0 {
        invoke_signed(&system::transfer(a[0].key, target.key, top_up), a, &[])?;
    }
    invoke_signed(&system::allocate(target.key, len as u64), a, &[seeds])?;
    invoke_signed(&system::assign(target.key, id), a, &[seeds])?;
    check(target.owner == id && target.data_len() == len, BAD)
}

fn init(a: &[AccountInfo], id: &Key, bump: u8, now: u64) -> ProgramResult {
    allocate(a, id, 1, POOL_LEN, &[b"pool", &[bump]])?;
    let create = Instruction {
        program_id: ATA,
        accounts: vec![
            Meta::new(*a[0].key, true),
            Meta::new(*a[2].key, false),
            Meta::new_readonly(*a[1].key, false),
            Meta::new_readonly(MINT, false),
            Meta::new_readonly(Key::default(), false),
            Meta::new_readonly(TOKEN, false),
        ],
        data: vec![1], // CreateIdempotent
    };
    invoke_signed(&create, a, &[])?;
    tokens(&a[2], a[1].key)?;
    Pool {
        last: now,
        ..Pool::default()
    }
    .store(&mut a[1].try_borrow_mut_data()?)
}

fn move_principal(
    a: &[AccountInfo],
    bump: u8,
    amount: u64,
    adding: bool,
    total: u64,
) -> ProgramResult {
    let vault = tokens(&a[3], a[1].key)?;
    let wallet = tokens(&a[4], a[0].key)?;
    check(vault >= total, MISMATCH)?;
    let (src, dst, authority) = if adding { (4, 3, 0) } else { (3, 4, 1) };
    let mut data = vec![12]; // SPL TransferChecked, 6 decimals
    data.extend_from_slice(&amount.to_le_bytes());
    data.push(6);
    let transfer = Instruction {
        program_id: TOKEN,
        accounts: vec![
            Meta::new(*a[src].key, false),
            Meta::new_readonly(MINT, false),
            Meta::new(*a[dst].key, false),
            Meta::new_readonly(*a[authority].key, true),
        ],
        data,
    };
    if adding {
        invoke_signed(&transfer, a, &[])?;
    } else {
        invoke_signed(&transfer, a, &[&[b"pool", &[bump]]])?;
    }
    let next_vault = tokens(&a[3], a[1].key)?;
    let next_wallet = tokens(&a[4], a[0].key)?;
    let (debit, credit) = if adding {
        (
            wallet.checked_sub(next_wallet),
            next_vault.checked_sub(vault),
        )
    } else {
        (
            vault.checked_sub(next_vault),
            next_wallet.checked_sub(wallet),
        )
    };
    check(debit == Some(amount) && credit == Some(amount), MISMATCH)
}

fn backed(balance: u64, accounted: u64) -> ProgramResult {
    let reserve = Rent::get()?.minimum_balance(POOL_LEN);
    check(
        balance.checked_sub(accounted).is_some_and(|n| n >= reserve),
        MISMATCH,
    )
}

fn fund(a: &[AccountInfo], pool: &mut Pool, amount: u64) -> ProgramResult {
    pool.fund(amount)?;
    let before = a[1].lamports();
    invoke_signed(&system::transfer(a[0].key, a[1].key, amount), a, &[])?;
    let after = a[1].lamports();
    check(after.checked_sub(before) == Some(amount), MISMATCH)?;
    backed(after, pool.accounted)
}

fn claim(a: &[AccountInfo], pool: &mut Pool, stake: &mut Stake) -> ProgramResult {
    let amount = stake.claim(pool)?;
    let remaining = a[1].lamports().checked_sub(amount).ok_or(MISMATCH)?;
    let owner = a[0]
        .lamports()
        .checked_add(amount)
        .ok_or(E::ArithmeticOverflow)?;
    backed(remaining, pool.accounted)?;
    **a[1].try_borrow_mut_lamports()? = remaining;
    **a[0].try_borrow_mut_lamports()? = owner;
    Ok(())
}

fn process(id: &Key, a: &[AccountInfo], data: &[u8]) -> ProgramResult {
    let action = Action::parse(data)?;
    let (bump, stake_bump) = validate(id, a, action)?;
    let now = Clock::get()?.unix_timestamp.max(0) as u64;
    if action == Action::Init {
        return init(a, id, bump, now);
    }
    let mut pool = Pool::load(&a[1].try_borrow_data()?)?;
    pool.advance(now)?;
    if let Action::Fund(amount) = action {
        fund(a, &mut pool, amount)?;
    } else {
        let adding = matches!(action, Action::Stake(_));
        let fresh = vacant(&a[2]);
        let mut stake = if fresh {
            check(adding, E::UninitializedAccount)?;
            Stake::default()
        } else {
            check(a[2].owner == id, BAD)?;
            Stake::load(&a[2].try_borrow_data()?)?
        };
        match action {
            Action::Claim => claim(a, &mut pool, &mut stake)?,
            Action::Stake(amount) | Action::Unstake(amount) => {
                let total = pool.total;
                stake.resize(&mut pool, amount, adding)?;
                if fresh {
                    allocate(
                        a,
                        id,
                        2,
                        STAKE_LEN,
                        &[b"stake", a[0].key.as_ref(), &[stake_bump]],
                    )?;
                }
                move_principal(a, bump, amount, adding, total)?;
            }
            _ => return Err(ARGS),
        }
        stake.store(&mut a[2].try_borrow_mut_data()?)?;
    }
    pool.store(&mut a[1].try_borrow_mut_data()?)
}

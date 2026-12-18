use super::filter::*;
use solana_account_info::AccountInfo;
use solana_cpi::{invoke, invoke_signed};
use solana_program_error::{ProgramError as E, ProgramResult};
use solana_pubkey::Pubkey as Key;
use solana_system_interface::instruction as system;
use solana_sysvar::{clock::Clock, rent::Rent, Sysvar};

const SYSTEM: Key = Key::new_from_array([0; 32]);
pub(crate) const WSOL: Key = Key::from_str_const("So11111111111111111111111111111111111111112");

// Immutable program and mint bindings.
#[cfg(not(feature = "mainnet"))]
const ID: Key = Key::new_from_array([77; 32]);
#[cfg(feature = "mainnet")]
const ID: Key = Key::from_str_const(env!("REBASE_OBSERVER"));
#[cfg(not(feature = "mainnet"))]
pub(crate) const X: Key = Key::new_from_array([73; 32]);
#[cfg(feature = "mainnet")]
pub(crate) const X: Key = Key::from_str_const(env!("REBASE_X"));

fn create<'a>(
    payer: &AccountInfo<'a>,
    pda: &AccountInfo<'a>,
    sys: &AccountInfo<'a>,
    seed: &[u8],
    bump: u8,
    size: usize,
) -> ProgramResult {
    let shortfall = Rent::get()?
        .minimum_balance(size)
        .saturating_sub(pda.lamports());
    if shortfall > 0 {
        invoke(
            &system::transfer(payer.key, pda.key, shortfall),
            &[payer.clone(), pda.clone(), sys.clone()],
        )?;
    }
    for ix in [
        system::allocate(pda.key, size as u64),
        system::assign(pda.key, &ID),
    ] {
        invoke_signed(&ix, &[pda.clone(), sys.clone()], &[&[seed, &[bump]]])?;
    }
    check(pda.owner == &ID && pda.data_len() == size, STATE)
}

pub fn process(id: &Key, accounts: &[AccountInfo], data: &[u8]) -> ProgramResult {
    check(data == [0], E::InvalidInstructionData)?;
    // A CPI could downgrade a writable pool to read-only just for the sample.
    #[cfg(all(feature = "damm-v2", target_os = "solana"))]
    check(
        solana_instruction::syscalls::get_stack_height()
            == solana_instruction::TRANSACTION_LEVEL_STACK_HEIGHT,
        E::InvalidArgument,
    )?;
    const ACCOUNT_COUNT: usize = if cfg!(feature = "damm-v2") { 5 } else { 6 };
    check(accounts.len() == ACCOUNT_COUNT, E::NotEnoughAccountKeys)?;
    let [payer, price, history, sources @ .., sys] = accounts else {
        return Err(E::NotEnoughAccountKeys);
    };
    let clock = Clock::get()?;
    #[cfg(feature = "mainnet")]
    check(*id == ID, E::IncorrectProgramId)?;
    // No live mainnet slot this late can be in epoch zero.
    #[cfg(feature = "local-fixture")]
    check(
        *id == ID && clock.epoch == 0 && clock.slot >= 500_000_000,
        E::IncorrectProgramId,
    )?;
    let now = u64::try_from(clock.unix_timestamp).map_err(|_| TIME)?;
    check(payer.is_signer, E::MissingRequiredSignature)?;
    check(
        payer.is_writable && payer.owner == &SYSTEM && payer.data_is_empty() && !payer.executable,
        E::InvalidArgument,
    )?;
    check(sys.key == &SYSTEM && sys.executable, E::IncorrectProgramId)?;
    for (i, a) in accounts.iter().enumerate() {
        check(
            !accounts[..i].iter().any(|b| b.key == a.key),
            E::InvalidArgument,
        )?;
        if i != 0 {
            check(
                !a.is_signer
                    && a.is_writable == (i <= 2)
                    && a.executable == (i == ACCOUNT_COUNT - 1),
                E::InvalidArgument,
            )?;
        }
    }
    let (pk, pb) = Key::find_program_address(&[b"price"], id);
    let (hk, hb) = Key::find_program_address(&[b"observations"], id);
    check(pk == *price.key && hk == *history.key, E::InvalidSeeds)?;
    let init = price.owner == &SYSTEM;
    for (account, size) in [(price, FEED), (history, SIZE)] {
        if init {
            check(account.owner == &SYSTEM && account.data_is_empty(), STATE)?;
        } else {
            check(account.owner == id && account.data_len() == size, STATE)?;
        }
    }
    let head = market(sources, &clock, now)?;
    if init {
        create(payer, price, sys, b"price", pb, FEED)?;
        create(payer, history, sys, b"observations", hb, SIZE)?;
    }
    observe(
        &mut history.try_borrow_mut_data()?,
        &mut price.try_borrow_mut_data()?,
        init,
        head,
        now,
    )
}

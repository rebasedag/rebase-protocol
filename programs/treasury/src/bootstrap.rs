//! Post-sale setup. Only the finalized destination can become the issuer.
//! This instruction pays rent and opens empty custody. It cannot issue tokens.
use super::*;
use solana_system_interface::instruction as system;
use solana_sysvar::rent::Rent;

fn allocate(
    pid: &Key,
    accounts: &[AccountInfo],
    account: &AccountInfo,
    seed: &[u8],
    size: usize,
    owner: &Key,
    extra: u64,
) -> ProgramResult {
    let (key, bump) = Key::find_program_address(&[seed], pid);
    require(
        account.key == &key
            && account.owner == &Key::default()
            && account.is_writable
            && account.data_is_empty()
            && !account.executable,
        E::AccountAlreadyInitialized,
    )?;
    let rent = Rent::get()?
        .minimum_balance(size)
        .checked_add(extra)
        .ok_or(MATH)?;
    let amount = rent.saturating_sub(account.lamports());
    if amount > 0 {
        invoke_signed(
            &system::transfer(accounts[0].key, &key, amount),
            accounts,
            &[],
        )?;
    }
    for ix in [
        system::allocate(&key, size as u64),
        system::assign(&key, owner),
    ] {
        invoke_signed(&ix, accounts, &[&[seed, &[bump]]])?;
    }
    require(
        account.owner == owner && account.data_len() == size,
        E::InvalidAccountData,
    )
}

pub fn prepare(pid: &Key, a: &[AccountInfo]) -> ProgramResult {
    let [sponsor, tick, book, farm, bx, by, asset_x, proceeds, x, y, issuer, token, sys] = a else {
        return Err(E::NotEnoughAccountKeys);
    };
    for (i, acc) in a.iter().enumerate() {
        require(!a[..i].iter().any(|k| k.key == acc.key), E::InvalidArgument)?;
    }
    require(
        sponsor.is_signer
            && sponsor.is_writable
            && sponsor.owner == sys.key
            && sponsor.data_is_empty()
            && *sys.key == Key::default()
            && sys.executable
            && *token.key == TOKEN
            && token.executable,
        E::InvalidArgument,
    )?;
    let signer = derived(pid, b"mint");
    require(*issuer.key == signer, E::InvalidSeeds)?;
    validate_mints(x, y, &signer)?;
    require(
        (1..=farm_lab::stream::START).contains(&read(x, 36)?),
        E::InvalidAccountData,
    )?;
    allocate(pid, a, tick, b"tick", TICK_LEN, pid, 0)?;
    allocate(pid, a, book, b"book", BOOK_LEN, pid, 0)?;
    allocate(pid, a, farm, b"farm", farm_lab::FARM_LEN, pid, 0)?;
    tick.try_borrow_mut_data()?[0] = 5;
    book.try_borrow_mut_data()?[0] = 2;
    let lp = derived(pid, b"lp");
    let treasury = derived(pid, b"treasury");
    for (account, seed, mint, owner, extra) in [
        (bx, b"working-x".as_slice(), x, lp, 0),
        (by, b"working-y", y, lp, 0),
        (asset_x, b"asset", x, treasury, 0),
        (proceeds, b"proceeds", y, treasury, 0),
    ] {
        allocate(pid, a, account, seed, 165, &TOKEN, extra)?;
        let mut data = vec![18]; // InitializeAccount3
        data.extend_from_slice(owner.as_ref());
        invoke_signed(
            &Instruction {
                program_id: TOKEN,
                data,
                accounts: vec![
                    Meta::new(*account.key, false),
                    Meta::new_readonly(*mint.key, false),
                ],
            },
            a,
            &[],
        )?;
        asset(account, mint.key, &owner)?;
    }
    Ok(())
}

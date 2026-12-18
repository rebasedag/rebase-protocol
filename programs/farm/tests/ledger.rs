//! Exercise the public router API on both exact layouts.
#![cfg(feature = "local-fixture")]

#[cfg(feature = "integrated")]
use farm_lab::reconcile;
use farm_lab::{checkpoint, market_delta};
use solana_account_info::AccountInfo;
use solana_program_error::ProgramError as Error;
use solana_pubkey::Pubkey;

const START: u64 = 100_000_000_000;
const DAY: u64 = 86_400;
const DAILY: u64 = 5_200_000_000;

const LEN: usize = if cfg!(feature = "integrated") { 73 } else { 65 };
const TAG: u8 = if cfg!(feature = "integrated") { 2 } else { 1 };

fn ledger(stake: u64) -> [u8; LEN] {
    let mut raw = [0; LEN];
    raw[0] = TAG;
    raw[1..9].copy_from_slice(&stake.to_le_bytes());
    raw[49..57].copy_from_slice(&START.to_le_bytes());
    raw[57..65].copy_from_slice(&START.to_le_bytes());
    raw
}

fn read(account: &AccountInfo, at: usize) -> u64 {
    u64::from_le_bytes(
        account.try_borrow_data().unwrap()[at..at + 8]
            .try_into()
            .unwrap(),
    )
}

#[test]
fn checkpoints_include_debt_and_preserve_peak_through_burn() {
    let pid = Pubkey::new_unique();
    let key = Pubkey::find_program_address(&[b"farm"], &pid).0;
    let mut raw = ledger(10);
    let mut rent = 2_000_000;
    let farm = AccountInfo::new(&key, false, true, &mut rent, &mut raw, &pid, false);
    // The day BEFORE the threshold-crossing market mint runs at full speed.
    market_delta(&pid, &farm, DAY, START - DAILY, 0).unwrap();
    assert_eq!(read(&farm, 33), DAILY);
    assert_eq!(checkpoint(&pid, &farm, DAY).unwrap(), 2 * START);
    assert_eq!(
        checkpoint(&pid, &farm, 2 * DAY).unwrap(),
        2 * START + DAILY / 2
    );
    market_delta(&pid, &farm, 2 * DAY, 0, 2 * START - DAILY).unwrap();
    assert_eq!(read(&farm, 57), 2 * START + DAILY / 2);
    assert_eq!(checkpoint(&pid, &farm, 3 * DAY).unwrap(), 2 * DAILY);
    assert_eq!(read(&farm, 33), 2 * DAILY);
    assert_eq!(read(&farm, 1), 10);
    assert_eq!(read(&farm, 9), 3 * DAY);
    assert_eq!(farm.lamports(), 2_000_000);
}

#[test]
fn empty_farm_can_cross_many_tiers_without_backpay() {
    let pid = Pubkey::new_unique();
    let key = Pubkey::find_program_address(&[b"farm"], &pid).0;
    let mut raw = ledger(0);
    let mut rent = 2_000_000;
    let farm = AccountInfo::new(&key, false, true, &mut rent, &mut raw, &pid, false);
    market_delta(&pid, &farm, DAY, 7 * START, 7 * START).unwrap();
    assert_eq!(checkpoint(&pid, &farm, DAY * 400).unwrap(), START);
    assert_eq!(read(&farm, 57), 8 * START);
    assert_eq!(read(&farm, 33), 0);
    farm.try_borrow_mut_data().unwrap()[1] = 1;
    assert_eq!(
        checkpoint(&pid, &farm, DAY * 401).unwrap(),
        START + DAILY / 8
    );
}

#[test]
fn failed_delta_and_regressing_time_leave_bytes_untouched() {
    let pid = Pubkey::new_unique();
    let key = Pubkey::find_program_address(&[b"farm"], &pid).0;
    let mut raw = ledger(1);
    let mut rent = 2_000_000;
    let farm = AccountInfo::new(&key, false, true, &mut rent, &mut raw, &pid, false);
    checkpoint(&pid, &farm, 1).unwrap();
    let before = farm.try_borrow_data().unwrap().to_vec();
    assert_eq!(checkpoint(&pid, &farm, 0), Err(Error::InvalidArgument));
    assert_eq!(
        market_delta(&pid, &farm, 0, 5, 0),
        Err(Error::InvalidArgument)
    );
    for (mint, burn) in [(u64::MAX, 0), (0, START + DAILY + 1), (u64::MAX, u64::MAX)] {
        assert_eq!(
            market_delta(&pid, &farm, DAY, mint, burn),
            Err(Error::ArithmeticOverflow)
        );
        assert_eq!(&**farm.try_borrow_data().unwrap(), before);
    }
    assert_eq!(checkpoint(&pid, &farm, DAY).unwrap(), START + DAILY);
}

#[test]
fn helpers_require_existing_writable_canonical_farm() {
    let pid = Pubkey::new_unique();
    let key = Pubkey::find_program_address(&[b"farm"], &pid).0;
    let other = Pubkey::new_unique();
    let bad = Error::InvalidAccountData;
    for (address, owner, writable, executable, length, error) in [
        (other, pid, true, false, LEN, Error::InvalidSeeds),
        (key, other, true, false, LEN, bad.clone()),
        (key, pid, false, false, LEN, bad.clone()),
        (key, pid, true, true, LEN, bad.clone()),
        (key, pid, true, false, LEN - 1, bad.clone()),
        (key, pid, true, false, LEN + 1, bad.clone()),
        (
            key,
            Pubkey::default(),
            true,
            false,
            0,
            Error::UninitializedAccount,
        ),
    ] {
        let mut raw = ledger(1).to_vec();
        raw.resize(length, 0);
        let before = raw.clone();
        let mut rent = 2_000_000;
        let farm = AccountInfo::new(
            &address, false, writable, &mut rent, &mut raw, &owner, executable,
        );
        assert_eq!(checkpoint(&pid, &farm, 1), Err(error.clone()));
        #[cfg(feature = "integrated")]
        assert_eq!(reconcile(&pid, &farm, 1, START), Err(error.clone()));
        assert_eq!(market_delta(&pid, &farm, 1, 1, 0), Err(error));
        assert_eq!(raw, before);
    }
    for (offset, value) in [(0, 0), (17, 1), (41, DAY), (49, START + 1), (57, 0)] {
        let mut raw = ledger(1);
        raw[offset..offset + 8].copy_from_slice(&value.to_le_bytes());
        let before = raw;
        let mut rent = 2_000_000;
        let farm = AccountInfo::new(&key, false, true, &mut rent, &mut raw, &pid, false);
        assert_eq!(checkpoint(&pid, &farm, 1), Err(bad.clone()));
        assert_eq!(market_delta(&pid, &farm, 1, 1, 0), Err(bad.clone()));
        assert_eq!(raw, before);
    }
}

#[cfg(feature = "integrated")]
#[test]
fn holder_and_market_burns_are_each_booked_once() {
    let pid = Pubkey::new_unique();
    let key = Pubkey::find_program_address(&[b"farm"], &pid).0;
    let mut raw = ledger(3);
    let mut rent = 2_000_000;
    let farm = AccountInfo::new(&key, false, true, &mut rent, &mut raw, &pid, false);
    let mut physical = START;
    assert_eq!(
        reconcile(&pid, &farm, DAY, physical).unwrap(),
        START + DAILY
    );
    // One of three equal stakers fully exits. Index dust remains unpaid.
    let paid = DAILY / 3;
    farm.try_borrow_mut_data().unwrap()[1..9].copy_from_slice(&2u64.to_le_bytes());
    farm.try_borrow_mut_data().unwrap()[65..73].copy_from_slice(&paid.to_le_bytes());
    physical += paid;
    let debt = DAILY - paid;
    assert_eq!(
        reconcile(&pid, &farm, DAY, physical).unwrap(),
        START + DAILY
    );
    physical -= 100;
    for _ in 0..2 {
        assert_eq!(
            reconcile(&pid, &farm, DAY, physical).unwrap(),
            physical + debt
        );
        assert_eq!(read(&farm, 57), START + DAILY);
    }
    market_delta(&pid, &farm, DAY, START, 500).unwrap();
    physical = physical + START - 500;
    let peak = physical + debt + 500;
    assert_eq!(
        reconcile(&pid, &farm, DAY, physical).unwrap(),
        physical + debt
    );
    assert_eq!(read(&farm, 57), peak);
    assert_eq!(reconcile(&pid, &farm, DAY, 0).unwrap(), debt);
    assert_eq!(
        reconcile(&pid, &farm, 2 * DAY, 0).unwrap(),
        debt + DAILY / 2
    );
    assert_eq!(read(&farm, 57), peak);
    assert_eq!(read(&farm, 65), paid);
    assert_eq!(read(&farm, 1), 2);
}

#[cfg(feature = "integrated")]
#[test]
fn surplus_overburn_and_stale_observations_are_atomic() {
    let pid = Pubkey::new_unique();
    let key = Pubkey::find_program_address(&[b"farm"], &pid).0;
    let mut raw = ledger(1);
    let mut rent = 2_000_000;
    let farm = AccountInfo::new(&key, false, true, &mut rent, &mut raw, &pid, false);
    reconcile(&pid, &farm, DAY, START).unwrap();
    let before = farm.try_borrow_data().unwrap().to_vec();
    // Physical is still below economic supply. It exceeds circulation by one.
    assert_eq!(
        reconcile(&pid, &farm, DAY * 2, START + 1),
        Err(Error::InvalidAccountData)
    );
    assert_eq!(
        reconcile(&pid, &farm, DAY - 1, START - 1),
        Err(Error::InvalidArgument)
    );
    assert_eq!(
        market_delta(&pid, &farm, DAY, 0, START + 1),
        Err(Error::InvalidAccountData)
    );
    assert_eq!(&**farm.try_borrow_data().unwrap(), before);
}

#[cfg(feature = "integrated")]
#[test]
fn never_infer_claims_from_legacy_or_malformed_state() {
    let pid = Pubkey::new_unique();
    let key = Pubkey::find_program_address(&[b"farm"], &pid).0;
    for (length, tag, issued, claimed) in [
        (65, 1, 0u64, 0u64),
        (73, 1, 0, 0),
        (73, 2, 0, 1),
        (73, 2, START + 1, 0),
    ] {
        let mut raw = ledger(0);
        raw[0] = tag;
        raw[33..41].copy_from_slice(&issued.to_le_bytes());
        raw[65..73].copy_from_slice(&claimed.to_le_bytes());
        let before = raw;
        let mut rent = 2_000_000;
        let farm = AccountInfo::new(
            &key,
            false,
            true,
            &mut rent,
            &mut raw[..length],
            &pid,
            false,
        );
        assert_eq!(
            reconcile(&pid, &farm, DAY, 0),
            Err(Error::InvalidAccountData)
        );
        assert_eq!(raw, before);
    }
}

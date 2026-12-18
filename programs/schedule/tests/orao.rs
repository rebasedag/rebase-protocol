#![cfg(feature = "orao-v2")]

use bungeefi_schedule::{
    orao::{authenticate_next, next_request, Error, PROGRAM},
    Action, AuthenticatedWindowSeed, WINDOW_SECONDS,
};
use solana_account_info::AccountInfo;
use solana_pubkey::Pubkey;
use solana_sha256_hasher::hash;

// Host-only synthetic consumer and provider account. PDA vectors from solders.
const CONSUMER: Pubkey = Pubkey::new_from_array([23; 32]);
const CLIENT: Pubkey = Pubkey::from_str_const("FLzrD1snMtQ81Q5bg6JCLiUSStMTwjj6VpxadWs8mPft");
const REQUEST: Pubkey = Pubkey::from_str_const("E2c3Ao7p2LsCFEkE4JpoLrT4PBmQjFWtkQzDgWuB6B57");
const NOW: u64 = 42 * WINDOW_SECONDS - 1;

fn fulfilled() -> Vec<u8> {
    let mut data = hash(b"account:RandomnessV2").to_bytes()[..8].to_vec();
    data.push(1);
    data.extend(CLIENT.to_bytes());
    data.extend(next_request(&CONSUMER, NOW).unwrap().force);
    data.extend(0..64);
    data
}

fn verify(
    key: Pubkey,
    owner: Pubkey,
    data: &mut [u8],
    now: u64,
) -> Result<AuthenticatedWindowSeed, Error> {
    let mut balance = 1;
    let account = AccountInfo::new(&key, false, false, &mut balance, data, &owner, false);
    authenticate_next(&CONSUMER, now, &account)
}

#[test]
fn unique_next_request_and_pre_window_cache() {
    let request = next_request(&CONSUMER, NOW).unwrap();
    assert_eq!(
        (request.client, request.bump, request.address),
        (CLIENT, 255, REQUEST)
    );
    assert_eq!(
        request,
        next_request(&CONSUMER, 41 * WINDOW_SECONDS).unwrap()
    );
    let mut data = fulfilled();
    let seed = verify(REQUEST, PROGRAM, &mut data, NOW).unwrap();
    // Python SHA256(domain || force || bytes(range(64))).
    assert_eq!(
        seed.record(),
        (
            42,
            [
                218, 203, 38, 191, 125, 52, 172, 186, 162, 161, 16, 174, 8, 110, 121, 191, 173,
                249, 188, 7, 178, 241, 15, 79, 86, 111, 252, 191, 171, 213, 246, 26,
            ]
        )
    );
    assert_eq!(
        seed.timing(NOW, Action::Buyback),
        Err(bungeefi_schedule::Error::WrongWindow)
    );
    assert!(seed.timing(NOW + 1, Action::Buyback).is_ok());
    for now in [NOW - WINDOW_SECONDS, NOW + 1] {
        assert_eq!(
            verify(REQUEST, PROGRAM, &mut data, now),
            Err(Error::WrongRequest)
        );
    }
}

#[test]
fn account_substitution_and_privileges() {
    let mut data = fulfilled();
    assert_eq!(
        verify(CLIENT, PROGRAM, &mut data, NOW),
        Err(Error::WrongRequest)
    );
    assert_eq!(
        verify(REQUEST, CONSUMER, &mut data, NOW),
        Err(Error::InvalidAccount)
    );
    for (signer, writable, executable) in [
        (true, false, false),
        (false, true, false),
        (false, false, true),
    ] {
        let mut balance = 1;
        let account = AccountInfo::new(
            &REQUEST,
            signer,
            writable,
            &mut balance,
            &mut data,
            &PROGRAM,
            executable,
        );
        assert_eq!(
            authenticate_next(&CONSUMER, NOW, &account),
            Err(Error::InvalidAccount)
        );
    }
    let mut balance = 1;
    let account = AccountInfo::new(
        &REQUEST,
        false,
        false,
        &mut balance,
        &mut data,
        &PROGRAM,
        false,
    );
    assert_eq!(
        authenticate_next(&CLIENT, NOW, &account),
        Err(Error::WrongRequest)
    );
    let _borrowed = account.try_borrow_mut_data().unwrap();
    assert_eq!(
        authenticate_next(&CONSUMER, NOW, &account),
        Err(Error::InvalidAccount)
    );
    for id in [Pubkey::default(), PROGRAM] {
        assert_eq!(next_request(&id, NOW), Err(Error::InvalidContext));
    }
    assert_eq!(
        next_request(&CONSUMER, u64::MAX),
        Err(Error::InvalidContext)
    );
}

#[test]
fn malformed_pending_unrelated_and_zero_output() {
    for length in [0, 8, 73, 136, 138, 749] {
        let mut data = fulfilled();
        data.resize(length, 0);
        assert_eq!(
            verify(REQUEST, PROGRAM, &mut data, NOW),
            Err(Error::InvalidLayout)
        );
    }
    for (at, expected) in [
        (0, Error::InvalidLayout),
        (8, Error::InvalidLayout), // discriminator, pending
        (9, Error::WrongClient),
        (40, Error::WrongClient),
        (41, Error::WrongRequest),
        (72, Error::WrongRequest),
    ] {
        let mut data = fulfilled();
        data[at] ^= 1;
        assert_eq!(verify(REQUEST, PROGRAM, &mut data, NOW), Err(expected));
    }
    let mut data = fulfilled();
    data[73..].fill(0);
    assert_eq!(
        verify(REQUEST, PROGRAM, &mut data, NOW),
        Err(Error::MissingResult)
    );
}

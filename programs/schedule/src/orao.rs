//! Optional, read-only ORAO Classic RandomnessV2 adapter for a single-market program.
//! Trusts the pinned provider's code, upgrades, configuration and fulfillment quorum.
//! Cache exactly once in the preceding window. See README for liveness limits.

use crate::{AuthenticatedWindowSeed, WINDOW_SECONDS};
use solana_account_info::AccountInfo;
use solana_pubkey::Pubkey;
use solana_sha256_hasher::hashv;

/// ORAO Classic mainnet ID from the provider SDK, independent of the consumer.
pub const PROGRAM: Pubkey = Pubkey::from_str_const("VRFzZoJdhFWL8rkvu87LpKM3RbcVezpMEc6X5GVDr7y");
pub const CLIENT_SEED: &[u8] = b"schedule-orao";
const REQUEST_SEED: &[u8] = b"orao-vrf-randomness-request";
const TAG: [u8; 8] = [139, 239, 184, 215, 227, 86, 191, 226];
const FULFILLED: u8 = 1;
const LENGTH: usize = 8 + 1 + 32 + 32 + 64;

#[derive(Clone, Copy, Debug, Eq, PartialEq)]
pub enum Error {
    InvalidContext,
    InvalidAccount,
    InvalidLayout,
    WrongClient,
    WrongRequest,
    MissingResult,
}

#[derive(Clone, Copy, Debug, Eq, PartialEq)]
pub struct Request {
    pub window: u64,
    pub client: Pubkey,
    pub bump: u8,
    pub force: [u8; 32],
    pub address: Pubkey,
}

/// Derive the *only* admissible request from the runtime program ID and Clock.
/// The client is a dedicated payer PDA. No user-provided nonce, key or round.
pub fn next_request(consumer: &Pubkey, now: u64) -> Result<Request, Error> {
    let window = now / WINDOW_SECONDS + 1;
    if window > u64::MAX / WINDOW_SECONDS || consumer == &Pubkey::default() || consumer == &PROGRAM
    {
        return Err(Error::InvalidContext);
    }
    let (client, bump) =
        Pubkey::try_find_program_address(&[CLIENT_SEED, PROGRAM.as_ref()], consumer)
            .ok_or(Error::InvalidContext)?;
    let force = hashv(&[
        b"bungeefi/schedule/v1/orao",
        consumer.as_ref(),
        &window.to_le_bytes(),
    ])
    .to_bytes();
    let (address, _) = Pubkey::try_find_program_address(&[REQUEST_SEED, &force], &PROGRAM)
        .ok_or(Error::InvalidContext)?;
    Ok(Request {
        window,
        client,
        bump,
        force,
        address,
    })
}

/// Authenticate the provider-owned result for the *next* window. The consumer
/// must limit its client to that request and reject overwriting a cached result.
/// This verifies account provenance, not the individual oracle signatures.
pub fn authenticate_next(
    consumer: &Pubkey,
    now: u64,
    account: &AccountInfo<'_>,
) -> Result<AuthenticatedWindowSeed, Error> {
    if account.is_writable || account.is_signer || account.executable || account.owner != &PROGRAM {
        return Err(Error::InvalidAccount);
    }
    let request = next_request(consumer, now)?;
    if account.key != &request.address {
        return Err(Error::WrongRequest);
    }
    let data = account
        .try_borrow_data()
        .map_err(|_| Error::InvalidAccount)?;
    if data.len() != LENGTH || data.get(..8) != Some(&TAG[..]) || data.get(8) != Some(&FULFILLED) {
        return Err(Error::InvalidLayout);
    }
    if data.get(9..41) != Some(request.client.as_ref()) {
        return Err(Error::WrongClient);
    }
    if data.get(41..73) != Some(&request.force[..]) {
        return Err(Error::WrongRequest);
    }
    let output = data.get(73..).ok_or(Error::InvalidLayout)?;
    if output == [0; 64] {
        return Err(Error::MissingResult);
    }
    let seed = hashv(&[b"bungeefi/schedule/v1/orao-result", &request.force, output]).to_bytes();
    AuthenticatedWindowSeed::from_verified_record(request.window, seed)
        .map_err(|_| Error::MissingResult)
}

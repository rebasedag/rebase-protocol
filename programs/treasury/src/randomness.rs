//! ORAO Classic RequestV2, paid in SOL by the keeper. The tick owner must
//! commit the returned key once and reject replacements until settlement.
use super::*;
use solana_sha256_hasher::hashv;

const ORAO: Key = Key::from_str_const("VRFzZoJdhFWL8rkvu87LpKM3RbcVezpMEc6X5GVDr7y");
const NETWORK: Key = Key::from_str_const("5ER1oENnV4srxYdAynUfRzWeQCPQaqMiAp4VqyMbSqnK");
const REQUEST_SEED: &[u8] = b"orao-vrf-randomness-request";
// Anchor discriminator, RequestAccount variant, client and seed occupy 73 bytes.
const PENDING_LEN: usize = 73 + 4 + 7 * (32 + 64);
const FULFILLED_LEN: usize = 73 + 64;

fn tag(name: &[u8]) -> [u8; 8] {
    let mut bytes = [0; 8];
    bytes.copy_from_slice(&hashv(&[name]).to_bytes()[..8]);
    bytes
}

fn address(force: &[u8]) -> Result<Key, E> {
    Key::try_find_program_address(&[REQUEST_SEED, force], &ORAO)
        .map(|(key, _)| key)
        .ok_or(E::InvalidSeeds)
}

fn prepare(pid: &Key, a: &[AccountInfo; 6], last: u64) -> Result<(Instruction, [u8; 32]), E> {
    let [payer, network, treasury, vrf, system, program] = a;
    require(payer.is_signer, E::MissingRequiredSignature)?;
    require(
        program.key == &ORAO && system.key == &Key::default(),
        E::IncorrectProgramId,
    )?;
    for (i, account) in a.iter().enumerate() {
        require(
            account.is_signer == (i == 0)
                && account.is_writable == (i < 4)
                && account.executable == (i >= 4)
                && !a[..i].iter().any(|other| other.key == account.key),
            E::InvalidArgument,
        )?;
    }
    require(
        payer.owner == system.key && payer.try_borrow_data()?.is_empty(),
        E::InvalidAccountData,
    )?;
    require(
        network.key == &NETWORK && network.owner == &ORAO,
        E::InvalidAccountData,
    )?;
    {
        // NetworkConfiguration starts with authority, SOL treasury, request fee.
        let d = network.try_borrow_data()?;
        require(
            d.len() == 472
                && d[..8] == tag(b"account:NetworkState")
                && &d[40..72] == treasury.key.as_ref(),
            E::InvalidAccountData,
        )?;
    }
    let force = hashv(&[
        b"rebase/interval/v1",
        pid.as_ref(),
        payer.key.as_ref(),
        &last.to_le_bytes(),
    ])
    .to_bytes();
    require(vrf.key == &address(&force)?, E::InvalidSeeds)?;
    // An unallocated PDA may have received dust. Never adopt an existing request.
    require(
        vrf.owner == system.key && vrf.try_borrow_data()?.is_empty(),
        E::AccountAlreadyInitialized,
    )?;
    let mut data = Vec::with_capacity(40);
    data.extend_from_slice(&tag(b"global:request_v2"));
    data.extend_from_slice(&force);
    let ix = Instruction {
        program_id: ORAO,
        accounts: vec![
            Meta::new(*payer.key, true),
            Meta::new(*network.key, false),
            Meta::new(*treasury.key, false),
            Meta::new(*vrf.key, false),
            Meta::new_readonly(*system.key, false),
        ],
        data,
    };
    Ok((ix, force))
}

fn check_pending(vrf: &AccountInfo, payer: &Key, force: &[u8; 32]) -> ProgramResult {
    require(vrf.owner == &ORAO && !vrf.executable, E::InvalidAccountData)?;
    let d = vrf.try_borrow_data()?;
    require(
        d.len() == PENDING_LEN
            && d[..8] == tag(b"account:RandomnessV2")
            && d[8] == 0
            && &d[9..41] == payer.as_ref()
            && d[41..73] == *force
            && d[73..77] == [0; 4], // empty responses Vec
        E::InvalidAccountData,
    )
}

pub fn request(pid: &Key, accounts: &[AccountInfo], last: u64) -> Result<Key, E> {
    let a: &[AccountInfo; 6] = accounts.try_into().map_err(|_| E::NotEnoughAccountKeys)?;
    let (ix, force) = prepare(pid, a, last)?;
    // Forward only the keeper's signature. No tick, vault or PDA signer seeds.
    solana_cpi::invoke(&ix, a)?;
    check_pending(&a[3], a[0].key, &force)?;
    Ok(*a[3].key)
}

/// Seconds from request time. The committed key binds the client and interval
/// checked on creation. ORAO authenticates the fulfillment quorum.
pub fn delay(request: &AccountInfo, expected: &Key) -> Result<u64, E> {
    require(
        request.key == expected
            && request.owner == &ORAO
            && !request.is_signer
            && !request.is_writable
            && !request.executable,
        E::InvalidArgument,
    )?;
    let d = request.try_borrow_data()?;
    require(
        d.len() == FULFILLED_LEN
            && d[..8] == tag(b"account:RandomnessV2")
            && d[8] == 1
            && d[9..41] != [0; 32]
            && d[73..] != [0; 64],
        E::InvalidAccountData,
    )?;
    require(&address(&d[41..73])? == expected, E::InvalidSeeds)?;
    let word = u64::from_le_bytes(d[73..81].try_into().map_err(|_| E::InvalidAccountData)?);
    Ok(120 + word % 181)
}

#[cfg(test)]
mod tests {
    use super::*;

    // Independent SHA-256 and solders PDA vectors, no network or private keys.
    const SYS: Key = Key::new_from_array([0; 32]);
    const PID: Key = Key::new_from_array([23; 32]);
    const PAYER: Key = Key::new_from_array([31; 32]);
    const FEE: Key = Key::new_from_array([32; 32]);
    const LAST: u64 = 0x0807_0605_0403_0201;
    const FORCE: [u8; 32] = [
        50, 19, 241, 199, 107, 234, 176, 4, 80, 147, 143, 81, 93, 42, 231, 24, 36, 116, 249, 118,
        176, 153, 189, 158, 196, 100, 18, 166, 54, 130, 142, 34,
    ];
    const VRF: Key = Key::from_str_const("7D3eZehmcGh3bnV1ugiFugmRmPtnQvnojTVLJ3nAKQqx");

    fn with_accounts(test: impl FnOnce([AccountInfo; 6])) {
        let mut config = [0; 472];
        config[..8].copy_from_slice(&[212, 237, 148, 56, 97, 245, 51, 169]);
        config[40..72].copy_from_slice(FEE.as_ref());
        config[72..80].copy_from_slice(&500_000u64.to_le_bytes());
        let mut balances = [1; 6];
        let [p, n, t, r, s, o] = &mut balances;
        test([
            AccountInfo::new(&PAYER, true, true, p, &mut [], &SYS, false),
            AccountInfo::new(&NETWORK, false, true, n, &mut config, &ORAO, false),
            AccountInfo::new(&FEE, false, true, t, &mut [], &SYS, false),
            AccountInfo::new(&VRF, false, true, r, &mut [], &SYS, false),
            AccountInfo::new(&SYS, false, false, s, &mut [], &SYS, true),
            AccountInfo::new(&ORAO, false, false, o, &mut [], &SYS, true),
        ]);
    }

    #[test]
    fn classic_sol_request_wire_format() {
        assert_eq!(
            Key::find_program_address(&[b"orao-vrf-network-configuration"], &ORAO).0,
            NETWORK
        );
        with_accounts(|a| {
            let (ix, force) = prepare(&PID, &a, LAST).unwrap();
            assert_eq!(force, FORCE);
            assert_eq!(ix.program_id, ORAO);
            assert_eq!(ix.data[..8], [38, 151, 209, 6, 195, 102, 28, 217]);
            assert_eq!(ix.data[8..], FORCE);
            assert_eq!(ix.accounts.len(), 5);
            for (i, m) in ix.accounts.iter().enumerate() {
                assert_eq!(m.pubkey, *a[i].key);
                assert_eq!(m.is_signer, i == 0);
                assert_eq!(m.is_writable, i < 4);
            }
        });
    }

    #[test]
    fn reject_substitutions_privilege_changes_and_reuse_before_cpi() {
        with_accounts(|a| {
            assert!(request(&PID, &a[..5], LAST).is_err());
            assert!(prepare(&PID, &a, LAST + 1).is_err());
            assert!(prepare(&FEE, &a, LAST).is_err());
            for i in 0..6 {
                let mut bad = a.clone();
                bad[i].key = &PID;
                assert!(prepare(&PID, &bad, LAST).is_err());
                let mut bad = a.clone();
                bad[i].is_signer = !bad[i].is_signer;
                assert!(prepare(&PID, &bad, LAST).is_err());
                let mut bad = a.clone();
                bad[i].is_writable = !bad[i].is_writable;
                assert!(prepare(&PID, &bad, LAST).is_err());
            }
            for i in [0, 1, 3] {
                let mut bad = a.clone();
                bad[i].owner = if i == 1 { &SYS } else { &ORAO };
                assert!(prepare(&PID, &bad, LAST).is_err());
            }
            for i in [0, 40] {
                a[1].try_borrow_mut_data().unwrap()[i] ^= 1;
                assert!(prepare(&PID, &a, LAST).is_err());
                a[1].try_borrow_mut_data().unwrap()[i] ^= 1;
            }
        });
    }

    fn layout(len: usize, variant: u8) -> Vec<u8> {
        let mut d = vec![0; len];
        d[..8].copy_from_slice(&[139, 239, 184, 215, 227, 86, 191, 226]);
        d[8] = variant;
        d[9..41].copy_from_slice(PAYER.as_ref());
        d[41..73].copy_from_slice(&FORCE);
        d
    }

    #[test]
    fn only_fresh_pending_can_be_committed() {
        let mut d = layout(749, 0);
        let mut balance = 1;
        let mut a = AccountInfo::new(&VRF, false, true, &mut balance, &mut d, &ORAO, false);
        check_pending(&a, &PAYER, &FORCE).unwrap();
        for i in [0, 8, 9, 41, 73] {
            a.try_borrow_mut_data().unwrap()[i] ^= 1;
            assert!(check_pending(&a, &PAYER, &FORCE).is_err());
            a.try_borrow_mut_data().unwrap()[i] ^= 1;
        }
        a.is_writable = false;
        assert!(delay(&a, &VRF).is_err());
        a.owner = &SYS;
        assert!(check_pending(&a, &PAYER, &FORCE).is_err());
    }

    #[test]
    fn delay_uses_little_endian_and_checks_all_64_bytes_for_zero() {
        let mut d = layout(137, 1);
        let mut balance = 1;
        let a = AccountInfo::new(&VRF, false, false, &mut balance, &mut d, &ORAO, false);
        assert!(delay(&a, &VRF).is_err());
        a.try_borrow_mut_data().unwrap()[136] = 1;
        for (word, seconds) in [
            (0u64, 120),
            (180, 300),
            (181, 120),
            (0x0706_0504_0302_0100, 203),
        ] {
            a.try_borrow_mut_data().unwrap()[73..81].copy_from_slice(&word.to_le_bytes());
            assert_eq!(delay(&a, &VRF), Ok(seconds));
        }
    }

    #[test]
    fn fulfillment_requires_exact_layout_provenance_and_commitment() {
        for len in [73, 136, 137, 138, 749] {
            let mut d = layout(len, 1);
            d[len - 1] = 1;
            let mut balance = 1;
            let mut a = AccountInfo::new(&VRF, false, false, &mut balance, &mut d, &ORAO, false);
            if len != 137 {
                assert!(delay(&a, &VRF).is_err());
                continue;
            }
            assert!(delay(&a, &PID).is_err());
            assert!(check_pending(&a, &PAYER, &FORCE).is_err());
            for i in [0, 8, 41] {
                a.try_borrow_mut_data().unwrap()[i] ^= 1;
                assert!(delay(&a, &VRF).is_err());
                a.try_borrow_mut_data().unwrap()[i] ^= 1;
            }
            a.is_writable = true;
            assert!(delay(&a, &VRF).is_err());
            a.is_writable = false;
            a.is_signer = true;
            assert!(delay(&a, &VRF).is_err());
            a.is_signer = false;
            a.executable = true;
            assert!(delay(&a, &VRF).is_err());
            a.executable = false;
            a.owner = &SYS;
            assert!(delay(&a, &VRF).is_err());
        }
    }
}

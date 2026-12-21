//! Permissionless DAMM fee collection. No LP transfers or liquidity operations.
use super::*;

// Independent of the SOL farm integration fee and the rebase treasury.
const RECIPIENT: Key = Key::from_str_const("Ei5R9iiaRryKPpGzXt4ZJUjZq6Bc6WfyPEG64nya4KLZ");
const CLAIM_POSITION_FEE: [u8; 8] = [180, 38, 154, 17, 133, 33, 162, 211];

fn destination(account: &AccountInfo, mint: &Key) -> ProgramResult {
    let ata =
        Key::find_program_address(&[RECIPIENT.as_ref(), TOKEN.as_ref(), mint.as_ref()], &ATA).0;
    require(*account.key == ata, E::InvalidSeeds)?;
    asset(account, mint, &RECIPIENT)
}

#[inline(never)]
fn collect(
    a: &[AccountInfo],
    reverse: bool,
    position: usize,
    seed: &[u8],
    bump: u8,
) -> ProgramResult {
    let [pair, rx, ry, authority, event, x, y, token, program, lp, work, work_nft, issuer, _, passive, receipt, dx, dy] =
        a
    else {
        return Err(E::NotEnoughAccountKeys);
    };
    let (owner, pos, nft) = if position == 0 {
        (lp, work, work_nft)
    } else {
        (issuer, passive, receipt)
    };
    let (da, db) = order(reverse, dx, dy);
    let (va, vb) = order(reverse, rx, ry);
    let (ma, mb) = order(reverse, x, y);
    // The fee instruction receives neither the treasury nor working inventory.
    // Pool, both mints, NFT and owner are read-only in this CPI.
    cp(
        a,
        vec![
            ro(authority),
            ro(pair),
            rw(pos),
            rw(da),
            rw(db),
            rw(va),
            rw(vb),
            ro(ma),
            ro(mb),
            ro(nft),
            sign(owner),
            ro(token),
            ro(token),
            ro(event),
            ro(program),
        ],
        CLAIM_POSITION_FEE.to_vec(),
        &[&[seed, &[bump]]],
    )
}

#[inline(never)]
pub fn claim_fees(pid: &Key, a: &[AccountInfo]) -> ProgramResult {
    let [pair, rx, ry, authority, event, x, y, token, program, lp, work, work_nft, issuer, sale, passive, receipt, dx, dy] =
        a
    else {
        return Err(E::NotEnoughAccountKeys);
    };
    for (i, acc) in a.iter().enumerate() {
        require(!a[..i].iter().any(|v| v.key == acc.key), E::InvalidArgument)?;
    }
    let (holder, bl) = Key::find_program_address(&[b"lp"], pid);
    let (mint, bi) = Key::find_program_address(&[b"mint"], pid);
    require(*lp.key == holder && *issuer.key == mint, E::InvalidSeeds)?;
    let pool_before = validate_venue(pair, rx, ry, authority, event, x, y, token, program, &mint)?;
    let original = sale_nft(pid, sale, &mint)?;
    require(
        *passive.key == Key::find_program_address(&[b"position", original.as_ref()], &CP).0
            && *receipt.key
                == Key::find_program_address(
                    &[mint.as_ref(), T22.as_ref(), original.as_ref()],
                    &ATA,
                )
                .0,
        E::InvalidSeeds,
    )?;
    let active = derived(pid, b"position");
    position_keys(work, work_nft, &active)?;
    let moving = verify_position(work, work_nft, &active, &holder)?;
    let kept = verify_position(passive, receipt, &original, &mint)?;
    require(moving > 0 && kept > 0, INVALID)?;
    destination(dx, &X)?;
    destination(dy, &Y)?;
    let before = [read(rx, 64)?, read(ry, 64)?, read(dx, 64)?, read(dy, 64)?];
    collect(a, pool_before.reverse, 0, b"lp", bl)?;
    collect(a, pool_before.reverse, 1, b"mint", bi)?;
    let after = pool(pair)?;
    require(
        after.s == pool_before.s
            && after.l == pool_before.l
            && verify_position(work, work_nft, &active, &holder)? == moving
            && verify_position(passive, receipt, &original, &mint)? == kept,
        BALANCE,
    )?;
    for (i, (vault, dest)) in [(rx, dx), (ry, dy)].iter().enumerate() {
        let paid = before[i].checked_sub(read(vault, 64)?).ok_or(BALANCE)?;
        require(
            read(dest, 64)?.checked_sub(before[i + 2]) == Some(paid),
            BALANCE,
        )?;
    }
    Ok(())
}

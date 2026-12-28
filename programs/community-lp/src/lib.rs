//! Fixed 2% reBase community LP. The only NFT signer for each member is
//! their unique PDA. See SPEC.md for the authorization and payment invariants.
#![allow(unexpected_cfgs)]
mod math;
use solana_account_info::AccountInfo;
use solana_cpi::invoke_signed;
use solana_instruction::{AccountMeta as Meta, Instruction};
use solana_program_error::{ProgramError as E, ProgramResult};
use solana_pubkey::Pubkey as Key;
use solana_system_interface::instruction as system;
use solana_sysvar::{clock::Clock, rent::Rent, Sysvar};
solana_program_entrypoint::entrypoint!(process);

const CP: Key = Key::from_str_const("cpamdpZCGKUy5JxQXB4dcpGPiikHawvSWAd6mEn1sGG");
const POOL: Key = Key::from_str_const("3Pu6Nb3ZxKgngsVP5kuTbpjy48WuBQAKwBgdMVdAG6uG");
const CFG: Key = Key::from_str_const("HQ6vW45Kug23h2A4LkyUqB4UFfGx4LqY1uZLLfQemEjU");
const X: Key = Key::from_str_const("5tConchMtiR35zP76Vbz1uv8xoG5APhwchX36Cj8base");
const Y: Key = Key::from_str_const("So11111111111111111111111111111111111111112");
const RX: Key = Key::from_str_const("D2jH7uTF8tdpf3LEGN3qsCGNvnpxSNKcv4DvmzyEPwFt");
const RY: Key = Key::from_str_const("3xvVFnRPn57Q8ABUh3BbfhYKL1ZiJRXjJqzXF9My1e5j");
const AUTH: Key = Key::from_str_const("HLnpSz9h2S4hiLQ43rnSD9XkcUThA7B8hQMKmDaiTLcC");
const EVENT: Key = Key::from_str_const("3rmHSu74h1ZcmAisVcWerTCiRDQbUrBKmcwptYGjHfet");
const TOKEN: Key = Key::from_str_const("TokenkegQfeZyiNwAJbNbGKPFXCWuBvf9Ss623VQ5DA");
const T22: Key = Key::from_str_const("TokenzQdBNbLqP5VEhdkAS6EPFLC1PHnBqCXEpPxuEb");
const ATA: Key = Key::from_str_const("ATokenGPvbdGVxr1b2hvZbsiqW5xWH25efTNsLJA8knL");
const LOW: u128 = 4295048016;
const HIGH: u128 = 79226673521066979257578248091;
const BAD: E = E::InvalidAccountData;
const ARGS: E = E::InvalidInstructionData;
const EARLY: E = E::Custom(1);
const EMPTY: E = E::Custom(2);
const LIMIT: E = E::Custom(3);
const MISMATCH: E = E::Custom(4);
const EXPIRED: E = E::Custom(5);
const DUST: E = E::Custom(6);
// At any in-range price, at least one asset must round to a nonzero
// withdrawal. Below this bound a position can become uncloseable (6006).
const MIN_POSITION: u128 = 2 << 64;
const INIT: u8 = 0;
const ADD: u8 = 1;
const REMOVE: u8 = 2;
const CLAIM: u8 = 3;
const CLOSE: u8 = 4;
const VENUE: &[u8; 8] = b"RBLPOOL1";
const MEMBER: &[u8; 8] = b"RBLMEMB1";

fn check(b: bool, e: E) -> ProgramResult {
    if b {
        Ok(())
    } else {
        Err(e)
    }
}
fn u64at(d: &[u8], i: usize) -> u64 {
    u64::from_le_bytes(d[i..i + 8].try_into().unwrap())
}
fn word(d: &[u8], i: usize) -> u128 {
    u128::from_le_bytes(d[i..i + 16].try_into().unwrap())
}
fn counter(d: &[u8], i: usize) -> [u128; 2] {
    [word(d, i), word(d, i + 16)]
}
fn pda(id: &Key, seeds: &[&[u8]]) -> Key {
    Key::find_program_address(seeds, id).0
}
fn ro(a: &AccountInfo) -> Meta {
    Meta::new_readonly(*a.key, false)
}
fn rw(a: &AccountInfo) -> Meta {
    Meta::new(*a.key, false)
}
fn sign(a: &AccountInfo) -> Meta {
    Meta::new_readonly(*a.key, true)
}
fn pay(a: &AccountInfo) -> Meta {
    Meta::new(*a.key, true)
}
fn send(
    a: &[AccountInfo],
    program_id: Key,
    accounts: Vec<Meta>,
    data: Vec<u8>,
    seeds: &[&[&[u8]]],
) -> ProgramResult {
    invoke_signed(
        &Instruction {
            program_id,
            accounts,
            data,
        },
        a,
        seeds,
    )
}
fn blank(a: &AccountInfo) -> bool {
    *a.owner == Key::default() && a.data_is_empty() && !a.executable
}
#[derive(Default)]
struct SetupLimits {
    payer_before: u64,
    max_debit: u64,
    opening_y: u64,
}
impl SetupLimits {
    // Snapshot before allocating either wrapper PDA. The payer only covers
    // missing rent, including DAMM's padded Token-2022 receipt mint.
    fn new(rent: &Rent, init: bool, balance: impl Fn(usize) -> u64) -> Result<Self, E> {
        let position = [(2, 16), (3, 465), (4, 165), (5, 408)];
        let venue = [(1, 40), (6, 1112), (7, 165), (8, 165)];
        let mut max_debit = 0u64;
        for &(i, len) in position.iter().chain(if init { &venue[..] } else { &[] }) {
            let needed = rent.minimum_balance(len).saturating_sub(balance(i));
            max_debit = max_debit.checked_add(needed).ok_or(LIMIT)?;
        }
        // SPL initializes native tokens from lamports above the rent reserve.
        // That balance predates this deposit and cannot count as provider funds.
        let opening_y = if init {
            balance(8).saturating_sub(rent.minimum_balance(165))
        } else {
            0
        };
        Ok(Self {
            payer_before: balance(0),
            max_debit,
            opening_y,
        })
    }
    fn check_debit(&self, payer_after: u64) -> ProgramResult {
        check(
            self.payer_before.saturating_sub(payer_after) <= self.max_debit,
            LIMIT,
        )
    }
}
#[inline(never)]
fn alloc(
    a: &[AccountInfo],
    pid: &Key,
    index: usize,
    len: usize,
    seeds: &[&[u8]],
    tag: &[u8; 8],
) -> ProgramResult {
    let t = &a[index];
    check(blank(t) && t.is_writable, E::AccountAlreadyInitialized)?;
    let needed = Rent::get()?
        .minimum_balance(len)
        .saturating_sub(t.lamports());
    if needed > 0 {
        invoke_signed(&system::transfer(a[0].key, t.key, needed), a, &[])?;
    }
    invoke_signed(&system::allocate(t.key, len as u64), a, &[seeds])?;
    invoke_signed(&system::assign(t.key, pid), a, &[seeds])?;
    check(t.owner == pid && t.data_len() == len, BAD)?;
    t.try_borrow_mut_data()?[..8].copy_from_slice(tag);
    Ok(())
}
fn token(a: &AccountInfo, m: &Key, w: &Key) -> Result<u64, E> {
    let d = a.try_borrow_data()?;
    check(
        a.owner == &TOKEN
            && d.len() == 165
            && &d[..32] == m.as_ref()
            && &d[32..64] == w.as_ref()
            && d[108] == 1
            && d[72..76] == [0; 4]
            && d[129..133] == [0; 4],
        BAD,
    )?;
    Ok(u64at(&d, 64))
}
fn assets(a: &[AccountInfo]) -> Result<[u64; 4], E> {
    Ok([
        token(&a[9], &X, a[0].key)?,
        token(&a[10], &Y, a[0].key)?,
        token(&a[7], &X, &AUTH)?,
        token(&a[8], &Y, &AUTH)?,
    ])
}
#[derive(Default, Copy, Clone)]
struct Market {
    total: u128,
    price: u128,
    index: [u128; 2],
}
#[inline(never)]
fn market(pid: &Key, a: &[AccountInfo]) -> Result<Market, E> {
    let v = a[1].try_borrow_data()?;
    let d = a[6].try_borrow_data()?;
    check(
        a[1].owner == pid
            && v.len() == 40
            && &v[..8] == VENUE
            && a[6].owner == &CP
            && d.len() == 1112
            && d[..8] == [241, 154, 109, 4, 17, 177, 109, 188]
            && d[648..680] == v[8..40]
            && &d[168..200] == X.as_ref()
            && &d[200..232] == Y.as_ref()
            && &d[232..264] == RX.as_ref()
            && &d[264..296] == RY.as_ref()
            && word(&d, 424) == LOW
            && word(&d, 440) == HIGH
            && d[484] == 1
            && d[485] == 0
            && d[696] == 1,
        BAD,
    )?;
    Ok(Market {
        total: word(&d, 360),
        price: word(&d, 456),
        index: counter(&d, 520),
    })
}
// Hold deposits to the advertised terms. A disabled pool must not impose
// any additional wrapper restriction on withdrawing principal or fees.
fn terms(a: &[AccountInfo]) -> ProgramResult {
    let d = a[6].try_borrow_data()?;
    check(
        d.len() == 1112
            && u64at(&d, 8) == 20_000_000
            && d[16..40] == [0; 24]
            && d[56] == 0
            && d[486] == 1
            && d[481] == 0,
        BAD,
    )
}
#[derive(Default, Copy, Clone)]
struct Position {
    l: u128,
    checkpoint: [u128; 2],
    pending: u64,
}
#[inline(never)]
fn position(a: &[AccountInfo]) -> Result<Position, E> {
    let n = a[4].try_borrow_data()?;
    let d = a[5].try_borrow_data()?;
    check(
        a[4].owner == &T22
            && n.len() == 165
            && &n[..32] == a[3].key.as_ref()
            && &n[32..64] == a[2].key.as_ref()
            && u64at(&n, 64) == 1
            && n[72..76] == [0; 4]
            && n[108] == 1
            && n[129..133] == [0; 4]
            && a[5].owner == &CP
            && d.len() == 408
            && d[..8] == [170, 188, 143, 228, 122, 64, 247, 208]
            && &d[8..40] == POOL.as_ref()
            && &d[40..72] == a[3].key.as_ref()
            && d[168..200] == [0; 32]
            && d[392..396] == [0; 4]
            && u64at(&d, 136) == 0,
        BAD,
    )?;
    Ok(Position {
        l: word(&d, 152),
        checkpoint: counter(&d, 104),
        pending: u64at(&d, 144),
    })
}
#[derive(Default)]
struct Order {
    tag: u8,
    l: u128,
    x: u64,
    y: u64,
    root: u128,
}
fn parse(d: &[u8], now: u64) -> Result<Order, E> {
    match (d.first().copied(), d.len()) {
        (Some(CLAIM | CLOSE), 1) => Ok(Order {
            tag: d[0],
            ..Order::default()
        }),
        (Some(INIT), 57) | (Some(ADD | REMOVE), 41) => {
            let t = Order {
                tag: d[0],
                l: word(d, 1),
                x: u64at(d, 17),
                y: u64at(d, 25),
                root: if d[0] == INIT { word(d, 41) } else { 0 },
            };
            check(
                t.l > 0
                    && (t.x != 0 || t.y != 0)
                    && (t.tag != INIT || (LOW + 1..HIGH).contains(&t.root)),
                ARGS,
            )?;
            check(now <= u64at(d, 33), EXPIRED)?;
            if matches!(t.tag, INIT | ADD) {
                check(t.l >= MIN_POSITION, DUST)?;
            }
            Ok(t)
        }
        _ => Err(ARGS),
    }
}

// The receipt PDA signs only when DAMM creates a new position mint.
#[inline(never)]
fn open(a: &[AccountInfo], q: &Order, seeds: &[&[u8]]) -> ProgramResult {
    let mut m = vec![ro(&a[2]), pay(&a[3]), rw(&a[4])];
    let mut data;
    if q.tag == INIT {
        m.extend([
            pay(&a[0]),
            ro(&a[19]),
            ro(&a[13]),
            rw(&a[6]),
            rw(&a[5]),
            ro(&a[11]),
            ro(&a[12]),
            rw(&a[7]),
            rw(&a[8]),
            rw(&a[9]),
            rw(&a[10]),
            ro(&a[16]),
            ro(&a[16]),
        ]);
        data = vec![95, 180, 10, 172, 84, 174, 232, 40];
        data.extend_from_slice(&q.l.to_le_bytes());
        data.extend_from_slice(&q.root.to_le_bytes());
        data.push(0); // activate now
    } else {
        m.extend([rw(&a[6]), rw(&a[5]), ro(&a[13]), pay(&a[0])]);
        data = vec![48, 215, 197, 153, 96, 203, 180, 133];
    }
    m.extend([ro(&a[17]), ro(&a[18]), ro(&a[14]), ro(&a[15])]);
    send(a, CP, m, data, &[seeds])
}
// Temporary capped SPL delegation is local to this atomic call. Existing
// delegates are rejected, both approvals revoked before the balance checks.
fn allowance(a: &[AccountInfo], i: usize, limit: Option<u64>) -> ProgramResult {
    match limit {
        Some(n) => {
            let mut d = vec![4];
            d.extend_from_slice(&n.to_le_bytes());
            send(a, TOKEN, vec![rw(&a[i]), ro(&a[2]), sign(&a[0])], d, &[])
        }
        None => send(a, TOKEN, vec![rw(&a[i]), sign(&a[0])], vec![5], &[]),
    }
}
#[inline(never)]
fn change(a: &[AccountInfo], q: &Order, seeds: &[&[u8]]) -> ProgramResult {
    let mut metas = Vec::with_capacity(15);
    if q.tag == ADD {
        allowance(a, 9, Some(q.x))?;
        allowance(a, 10, Some(q.y))?;
    } else {
        metas.push(ro(&a[13]))
    }
    metas.extend([
        if q.tag == CLAIM { ro(&a[6]) } else { rw(&a[6]) },
        rw(&a[5]),
        rw(&a[9]),
        rw(&a[10]),
        rw(&a[7]),
        rw(&a[8]),
        ro(&a[11]),
        ro(&a[12]),
        ro(&a[4]),
        sign(&a[2]),
        ro(&a[16]),
        ro(&a[16]),
        ro(&a[14]),
        ro(&a[15]),
    ]);
    let mut data = match q.tag {
        ADD => vec![181, 157, 89, 67, 143, 182, 52, 72],
        REMOVE => vec![80, 85, 209, 72, 24, 206, 177, 108],
        CLAIM => vec![180, 38, 154, 17, 133, 33, 162, 211],
        _ => return Err(ARGS),
    };
    if q.tag != CLAIM {
        data.extend_from_slice(&q.l.to_le_bytes());
        data.extend_from_slice(&q.x.to_le_bytes());
        data.extend_from_slice(&q.y.to_le_bytes());
    }
    send(a, CP, metas, data, &[seeds])?;
    if q.tag == ADD {
        allowance(a, 9, None)?;
        allowance(a, 10, None)?;
    }
    Ok(())
}
#[inline(never)]
fn close(a: &[AccountInfo], seeds: &[&[u8]], pos: Position) -> ProgramResult {
    check(
        pos.l == 0 && pos.pending == 0 && a[0].is_writable && a[3].is_writable && a[4].is_writable,
        LIMIT,
    )?;
    send(
        a,
        CP,
        vec![
            rw(&a[3]),
            rw(&a[4]),
            rw(&a[6]),
            rw(&a[5]),
            ro(&a[13]),
            rw(&a[0]),
            sign(&a[2]),
            ro(&a[17]),
            ro(&a[14]),
            ro(&a[15]),
        ],
        vec![123, 134, 81, 0, 49, 68, 98, 98],
        &[seeds],
    )?;
    check(
        a[3].lamports() == 0 && a[4].lamports() == 0 && a[5].lamports() == 0,
        MISMATCH,
    )?;
    let next = a[0]
        .lamports()
        .checked_add(a[2].lamports())
        .ok_or(MISMATCH)?;
    **a[2].try_borrow_mut_lamports()? = 0;
    **a[0].try_borrow_mut_lamports()? = next;
    a[2].resize(0)?;
    a[2].assign(&Key::default());
    Ok(())
}
fn reconcile(b: [u64; 4], a: [u64; 4], q: &Order, due: u64) -> ProgramResult {
    let adding = q.tag == INIT || q.tag == ADD;
    let (src, dst) = if adding { (b, a) } else { (a, b) };
    let x = src[0].checked_sub(dst[0]).ok_or(MISMATCH)?;
    let y = src[1].checked_sub(dst[1]).ok_or(MISMATCH)?;
    check(
        dst[2].checked_sub(src[2]) == Some(x) && dst[3].checked_sub(src[3]) == Some(y),
        MISMATCH,
    )?;
    if q.tag == CLAIM {
        return check(x == 0 && y == due && due > 0, MISMATCH);
    }
    if adding {
        check(x <= q.x && y <= q.y && (x != 0 || y != 0), LIMIT)
    } else {
        check(x >= q.x && y >= q.y, LIMIT)
    }
}
fn expected(old: u128, q: &Order) -> Result<u128, E> {
    match q.tag {
        ADD | INIT => old.checked_add(q.l),
        REMOVE => old.checked_sub(q.l),
        CLAIM => Some(old),
        _ => None,
    }
    .ok_or(LIMIT)
}
#[inline(never)]
fn validate(pid: &Key, a: &[AccountInfo], q: &Order) -> Result<[u8; 3], E> {
    check(a.len() == 20, ARGS)?;
    for (i, t) in a.iter().enumerate() {
        check(!a[..i].iter().any(|u| t.key == u.key), E::InvalidArgument)?;
    }
    if q.tag != CLAIM {
        check(a[0].is_signer, E::MissingRequiredSignature)?
    }
    let user = a[0].key;
    let (venue, bv) = Key::find_program_address(&[b"venue"], pid);
    let (member, bm) = Key::find_program_address(&[b"member", user.as_ref()], pid);
    let (mint, bn) = Key::find_program_address(&[b"receipt", user.as_ref()], pid);
    for (i, key) in [
        (1, venue),
        (2, member),
        (3, mint),
        (4, pda(&CP, &[b"position_nft_account", mint.as_ref()])),
        (5, pda(&CP, &[b"position", mint.as_ref()])),
        (6, POOL),
        (7, RX),
        (8, RY),
        (11, X),
        (12, Y),
        (13, AUTH),
        (14, EVENT),
        (15, CP),
        (16, TOKEN),
        (17, T22),
        (18, Key::default()),
        (19, CFG),
    ] {
        check(a[i].key == &key, E::InvalidSeeds)?;
    }
    // Only a signing provider may recover to other accounts. On both paths
    // assets() still checks both mints and authorities before and after CPI.
    if !(a[0].is_signer && matches!(q.tag, REMOVE | CLAIM)) {
        for (i, mint) in [(9, X), (10, Y)] {
            let ata = pda(&ATA, &[user.as_ref(), TOKEN.as_ref(), mint.as_ref()]);
            check(a[i].key == &ata, E::InvalidSeeds)?;
        }
    }
    for i in [15, 16, 17, 18] {
        check(a[i].executable, E::IncorrectProgramId)?;
    }
    check(
        a[2].is_writable && a[5].is_writable && (q.tag == CLAIM || a[6].is_writable),
        BAD,
    )?;
    if q.tag == CLOSE {
        return Ok([bv, bm, bn]);
    }
    for i in [7, 8, 9, 10] {
        check(a[i].is_writable, BAD)?;
    }
    for (i, n) in [(11, 6), (12, 9)] {
        let d = a[i].try_borrow_data()?;
        check(
            a[i].owner == &TOKEN && d.len() == 82 && d[44] == n && d[45] == 1,
            BAD,
        )?;
    }
    if q.tag == INIT {
        let c = a[19].try_borrow_data()?;
        check(
            a[19].owner == &CP
                && c.len() == 328
                && c[..8] == [155, 12, 170, 224, 30, 250, 204, 130]
                && u64at(&c, 72) == 20_000_000
                && c[80..105] == [0; 25]
                && c[201] == 1,
            BAD,
        )?;
        check(
            blank(&a[6]) && blank(&a[7]) && blank(&a[8]) && blank(&a[1]),
            E::AccountAlreadyInitialized,
        )?;
    }
    Ok([bv, bm, bn])
}

fn process(pid: &Key, a: &[AccountInfo], data: &[u8]) -> ProgramResult {
    let now = u64::try_from(Clock::get()?.unix_timestamp).map_err(|_| BAD)?;
    check(now > 0, BAD)?;
    let q = parse(data, now)?;
    let [bv, bm, bn] = validate(pid, a, &q)?;
    let user = a[0].key;
    let venue: &[&[u8]] = &[b"venue", &[bv]];
    let member: &[&[u8]] = &[b"member", user.as_ref(), &[bm]];
    let receipt: &[&[u8]] = &[b"receipt", user.as_ref(), &[bn]];
    let fresh = blank(&a[2]);
    let init = q.tag == INIT;
    if init {
        check(fresh && a[1].is_writable, BAD)?;
    }
    let setup = if fresh {
        check(
            (init || q.tag == ADD)
                && a[0].is_writable
                && blank(&a[0])
                && (3..=5).all(|i| a[i].is_writable && blank(&a[i])),
            BAD,
        )?;
        SetupLimits::new(&Rent::get()?, init, |i| a[i].lamports())?
    } else {
        SetupLimits::default()
    };
    let before = if init {
        alloc(a, pid, 1, 40, venue, VENUE)?;
        a[1].try_borrow_mut_data()?[8..].copy_from_slice(a[2].key.as_ref());
        Market::default()
    } else {
        let b = market(pid, a)?;
        if q.tag == ADD {
            terms(a)?;
        }
        b
    };
    let (pos, last) = if fresh {
        alloc(a, pid, 2, 16, member, MEMBER)?;
        a[2].try_borrow_mut_data()?[8..].copy_from_slice(&now.to_le_bytes());
        (Position::default(), now)
    } else {
        let d = a[2].try_borrow_data()?;
        check(a[2].owner == pid && d.len() == 16 && &d[..8] == MEMBER, BAD)?;
        (position(a)?, u64at(&d, 8))
    };
    if q.tag == CLOSE {
        return close(a, member, pos);
    }
    let due = math::pending(pos.l, before.index, pos.checkpoint, pos.pending);
    if q.tag == CLAIM {
        check(math::due(now, last), EARLY)?;
        check(due > 0, EMPTY)?;
    }
    let next_l = expected(pos.l, &q)?;
    if q.tag != CLAIM {
        check(next_l == 0 || next_l >= MIN_POSITION, DUST)?;
    }
    let next_total = expected(before.total, &q)?;
    let balances = if init {
        [
            token(&a[9], &X, user)?,
            token(&a[10], &Y, user)?,
            0,
            setup.opening_y,
        ]
    } else {
        assets(a)?
    };
    if fresh {
        open(a, &q, receipt)?;
        setup.check_debit(a[0].lamports())?;
    }
    if !init {
        change(a, &q, member)?;
    }
    let after = market(pid, a)?;
    if init || q.tag == ADD {
        terms(a)?;
    }
    let next = position(a)?;
    check(
        next.l == next_l
            && after.total == next_total
            && after.price == if init { q.root } else { before.price }
            && before.index == after.index
            && next.checkpoint == after.index
            && next.pending == if q.tag == CLAIM { 0 } else { due },
        MISMATCH,
    )?;
    reconcile(balances, assets(a)?, &q, due)?;
    if q.tag == CLAIM {
        a[2].try_borrow_mut_data()?[8..].copy_from_slice(&now.to_le_bytes());
    }
    Ok(())
}

#[test]
fn setup_debit_boundary() {
    let rent = Rent::default();
    let payer = 100_000_000;
    let member_funding = rent.minimum_balance(0);
    let reserve = rent.minimum_balance(165);
    let cost = |sizes: &[usize]| sizes.iter().map(|&n| rent.minimum_balance(n)).sum::<u64>();
    let position = cost(&[465, 165, 408, 16]) - member_funding;
    let venue = cost(&[1112, 40, 165]); // Native vault is already fully funded.
    for (init, debit) in [(false, position), (true, position + venue)] {
        let limits = SetupLimits::new(&rent, init, |i| match i {
            0 => payer,
            2 => member_funding,
            8 => reserve + 7,
            _ => 0,
        })
        .unwrap();
        assert_eq!(limits.opening_y, if init { 7 } else { 0 });
        assert_eq!(limits.check_debit(payer - debit), Ok(()));
        assert_eq!(limits.check_debit(payer - debit - 1), Err(LIMIT));
    }
}

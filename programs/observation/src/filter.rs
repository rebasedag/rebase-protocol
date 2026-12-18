use solana_program_error::{ProgramError as E, ProgramResult};

pub type Result<T> = core::result::Result<T, E>;
pub const MARKET: E = E::Custom(1);
#[cfg(not(feature = "damm-v2"))]
pub const ORACLE: E = E::Custom(2);
#[cfg(not(feature = "damm-v2"))]
pub const STALE: E = E::Custom(3);
pub const STATE: E = E::Custom(4);
pub const TIME: E = E::Custom(5);
const PRICE: E = E::Custom(6);
const MIN: u64 = 30;
const MAX: u64 = 90;
const WINDOW: u64 = 900;
const SLOTS: usize = (WINDOW / MIN) as usize;
const COUNT: usize = START_OFFSET + 8;
const HEADER: usize = COUNT + 1;
const WIDTH: usize = core::mem::size_of::<Sample>();
const INTERVAL: usize = WIDTH + 1;
const BASE: usize = HEADER + INTERVAL * SLOTS;
const RECORD: usize = 32;

pub fn check(ok: bool, error: E) -> ProgramResult {
    if ok {
        Ok(())
    } else {
        Err(error)
    }
}
pub fn word<const N: usize>(data: &[u8], pos: usize) -> Result<[u8; N]> {
    data.get(pos..pos + N)
        .and_then(|s| s.try_into().ok())
        .ok_or(E::InvalidAccountData)
}
pub fn number(data: &[u8], pos: usize) -> Result<u64> {
    Ok(u64::from_le_bytes(word(data, pos)?))
}

#[cfg_attr(feature = "damm-v2", path = "damm.rs")]
#[cfg_attr(not(feature = "damm-v2"), path = "classic.rs")]
mod source;
pub use source::*;

fn anchor(history: &mut [u8], now: u64) {
    history.fill(0);
    history[..8].copy_from_slice(VERSION);
    history[START_OFFSET..COUNT].copy_from_slice(&now.to_le_bytes());
}

// Validate the stored suffix before a repeat, a gap or a new interval can
// hide a corrupt bucket. Slots outside the declared count may be leftovers.
fn validate_window(
    history: &[u8],
    prior: Head,
    seen: u64,
    start: u64,
    stamp: u64,
) -> ProgramResult {
    let mut span = 0;
    for item in history[HEADER..]
        .chunks_exact(INTERVAL)
        .take(history[COUNT] as usize)
    {
        let sample = Sample::from_le_bytes(word(item, 0)?);
        let seconds = u64::from(item[WIDTH]);
        check(
            span < WINDOW && valid_sample(sample) && (MIN..=MAX).contains(&seconds),
            STATE,
        )?;
        span += seconds;
    }
    // Until the first full window, the oldest endpoint is the anchor.
    // Subsequently the retained suffix can start later, but never earlier.
    let oldest = prior
        .at
        .checked_sub(span)
        .filter(|t| *t != 0)
        .ok_or(STATE)?;
    check(
        start.saturating_sub(oldest) <= MAX_SOURCE_AGE && (span >= WINDOW || oldest <= start),
        STATE,
    )?;
    if span >= WINDOW && seen - start >= WINDOW {
        // Every accepted endpoint with both windows ready must publish.
        check(stamp == prior.at, STATE)
    } else {
        // A pre-gap publication survives while the new window warms up.
        check(stamp <= oldest, STATE)
    }
}

// Intervals are stored newest first. Retain whole intervals until their
// combined duration covers the window. A partial oldest interval would
// require assumptions about the path inside a cumulative delta.
fn append(history: &mut [u8], sample: Sample, seconds: u8) -> Result<Option<Sample>> {
    let old = history[COUNT] as usize;
    history.copy_within(HEADER..BASE - INTERVAL, HEADER + INTERVAL);
    history[HEADER..HEADER + WIDTH].copy_from_slice(&sample.to_le_bytes());
    history[HEADER + WIDTH] = seconds;
    let mut sorted = [(0 as Sample, 0u8); SLOTS];
    let mut span = 0;
    let mut count = 0;
    for item in history[HEADER..BASE].chunks_exact(INTERVAL).take(old + 1) {
        let b = Sample::from_le_bytes(word(item, 0)?);
        let t = item[WIDTH];
        let mut j = count;
        while j > 0 && sorted[j - 1].0 > b {
            sorted[j] = sorted[j - 1];
            j -= 1;
        }
        sorted[j] = (b, t);
        count += 1;
        span += u64::from(t);
        if span >= WINDOW {
            break;
        }
    }
    history[COUNT] = count as u8;
    if span < WINDOW {
        return Ok(None);
    }
    let mut weight = 0;
    for (b, t) in &sorted[..count] {
        weight += u64::from(*t);
        if weight * 2 >= span {
            return Ok(Some(*b));
        }
    }
    Err(STATE)
}

pub fn observe(
    history: &mut [u8],
    feed: &mut [u8],
    init: bool,
    head: Head,
    now: u64,
) -> ProgramResult {
    check(history.len() == SIZE && feed.len() == FEED, STATE)?;
    if init {
        anchor(history, now);
        save(history, head, now);
        feed.fill(0);
        return Ok(());
    }
    check(
        &history[..8] == VERSION && history[COUNT] as usize <= SLOTS,
        STATE,
    )?;
    let (prior, seen) = load(history)?;
    let start = number(history, START_OFFSET)?;
    let (stamp, price) = (number(feed, 0)?, number(feed, 8)?);
    let (high, before) = (number(feed, 16)?, number(feed, 24)?);
    check(
        start > 0
            && start <= seen
            && prior.at > 0
            && prior.at <= seen
            && seen - prior.at <= MAX_SOURCE_AGE,
        STATE,
    )?;
    validate_window(history, prior, seen, start, stamp)?;
    check(
        feed == [0; FEED]
            || (stamp > 0
                && stamp <= prior.at
                && price > 0
                && before > 0
                && high == before.max(price)),
        STATE,
    )?;
    #[cfg(feature = "live-rate")]
    let last_ref = live::validate(feed, stamp)?;
    check(now >= seen && head.at >= prior.at, TIME)?;
    let dt = head.at - prior.at;
    #[cfg(not(feature = "damm-v2"))]
    if dt == 0 {
        return check(head == prior, ORACLE);
    }
    let mean = head.mean(prior)?;
    if dt < MIN {
        return Ok(());
    }
    if dt > MAX || now - seen > MAX {
        anchor(history, now);
        save(history, head, now);
        return Ok(());
    }
    save(history, head, now);
    if let Some(median) = append(history, mean, dt as u8)? {
        if now - start >= WINDOW {
            let current = lamports(median)?;
            let previous = if high == 0 { current } else { high };
            for (out, n) in
                feed.chunks_exact_mut(8)
                    .zip([head.at, current, previous.max(current), previous])
            {
                out.copy_from_slice(&n.to_le_bytes());
            }
            #[cfg(feature = "live-rate")]
            {
                let r = live::reference(current, previous.max(current), last_ref);
                live::publish(feed, stamp, head.at, r);
            }
        }
    }
    Ok(())
}

#[cfg(not(feature = "live-rate"))]
pub const FEED: usize = RECORD;
pub const SIZE: usize = BASE;
#[cfg(feature = "live-rate")]
#[path = "live_rate.rs"]
mod live;
#[cfg(feature = "live-rate")]
pub use live::FEED;

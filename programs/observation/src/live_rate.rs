//! Published prices and the persistent mint reference for elapsed-time consumers.
use super::{check, number, Result, MAX, MIN, RECORD, STATE};

const SNAPSHOT: usize = RECORD + 8;
const END: usize = RECORD + 12 * SNAPSHOT;
const FORMAT: &[u8; 8] = b"ATHREF02";
pub const FEED: usize = END + FORMAT.len();

// A new high alone never moves the reference. Zero denotes the first publication.
pub(super) fn reference(price: u64, high: u64, previous: u64) -> u64 {
    if previous == 0 || 20 * u128::from(price) <= 17 * u128::from(high) {
        high
    } else {
        previous
    }
}

// The caller has checked the header and accepts a zero timestamp only on a
// completely zero feed. Validate every stored transition before any mutation.
pub(super) fn validate(feed: &[u8], stamp: u64) -> Result<u64> {
    if stamp == 0 {
        return Ok(0);
    }
    check(
        &feed[END..] == FORMAT && feed[..RECORD] == feed[RECORD..2 * RECORD],
        STATE,
    )?;
    let (mut last_at, mut last_high, mut last_ref) = (0, 0, 0);
    for row in feed[RECORD..END].chunks_exact(SNAPSHOT).rev() {
        let at = number(row, 0)?;
        if at == 0 {
            check(last_at == 0 && row == [0; SNAPSHOT], STATE)?;
            continue;
        }
        let price = number(row, 8)?;
        let high = number(row, 16)?;
        let prior = number(row, 24)?;
        let r = number(row, 32)?;
        check(
            price > 0 && r > 0 && r <= prior && high == prior.max(price),
            STATE,
        )?;
        if last_at != 0 {
            check(
                at > last_at && (MIN..=MAX).contains(&(at - last_at)) && prior == last_high,
                STATE,
            )?;
        }
        // The oldest row can follow a gap or eviction. Its carried reference
        // is unknown, but even that row must honor the inclusive reset.
        let carried = if last_at == 0 { r } else { last_ref };
        check(r == reference(price, high, carried), STATE)?;
        (last_at, last_high, last_ref) = (at, high, r);
    }
    Ok(last_ref)
}

// The header already contains the new publication. A gap discards elapsed
// history only. The caller derived both H and R from the last publication.
pub(super) fn publish(feed: &mut [u8], previous: u64, at: u64, r: u64) {
    if previous == 0 || at - previous > MAX {
        feed[RECORD + SNAPSHOT..END].fill(0);
    } else {
        feed.copy_within(RECORD..END - SNAPSHOT, RECORD + SNAPSHOT);
    }
    feed.copy_within(..RECORD, RECORD);
    feed[2 * RECORD..RECORD + SNAPSHOT].copy_from_slice(&r.to_le_bytes());
    feed[END..].copy_from_slice(FORMAT);
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn exact_threshold_repeated_high_recovery_and_new_high() {
        let mut feed = [0; FEED];
        let (mut stamp, mut high) = (0u64, 0u64);
        for (price, expected) in [
            (100, 100),
            (120, 100),
            (120, 100),
            (114, 100),
            (109, 100),
            (108, 100),
            (103, 100),
            (102, 120),
            (100, 120),
            (120, 120),
            (126, 120),
            (126, 120),
        ] {
            let prior = if high == 0 { price } else { high };
            high = prior.max(price);
            let r = reference(price, high, validate(&feed, stamp).unwrap());
            let now = stamp + 60;
            for (dst, n) in feed[..32]
                .chunks_exact_mut(8)
                .zip([now, price, high, prior])
            {
                dst.copy_from_slice(&n.to_le_bytes());
            }
            publish(&mut feed, stamp, now, r);
            stamp = now;
            assert_eq!(validate(&feed, stamp), Ok(expected));
        }
        // Products overflow u64 at this scale.
        let h = u64::MAX - 5;
        let boundary = (u128::from(h) * 17 / 20) as u64;
        assert_eq!(reference(boundary, h, 1), h);
        assert_eq!(reference(boundary + 1, h, 1), 1);
    }

    #[test]
    fn oldest_row_must_reset_and_new_high_cannot_raise_its_own_reference() {
        for [p, h, prior, invalid] in [[102u64, 120, 120, 100], [126, 126, 120, 126]] {
            let mut feed = [0; FEED];
            for (dst, n) in feed[..32].chunks_exact_mut(8).zip([60, p, h, prior]) {
                dst.copy_from_slice(&n.to_le_bytes());
            }
            publish(&mut feed, 0, 60, invalid);
            assert_eq!(validate(&feed, 60), Err(STATE));
        }
    }
}

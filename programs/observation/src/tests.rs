use crate::filter::*;

// Independent floors of 1,000,000 × (1 + step / 10,000)^bin.
const AT_MINUS_1: u64 = if cfg!(feature = "wide-grid") {
    995_024
} else {
    999_000
};
const AT_35: u64 = if cfg!(feature = "wide-grid") {
    1_190_726
} else {
    1_035_601
};
const AT_60: u64 = if cfg!(feature = "wide-grid") {
    1_348_850
} else {
    1_061_804
};

#[test]
fn price_units() {
    #[cfg(feature = "wide-grid")]
    assert_eq!((BIN_STEP, LIMIT, FEED), (50, 7032, 520));
    #[cfg(not(feature = "wide-grid"))]
    assert_eq!((BIN_STEP, LIMIT), (10, 35163));
    assert_eq!(lamports(1), Ok(1_000_000 + u64::from(BIN_STEP) * 100));
    assert_eq!(lamports(35), Ok(AT_35));
    assert_eq!(lamports(60), Ok(AT_60));
    assert_eq!(lamports(0), Ok(1_000_000));
    assert_eq!(lamports(-1), Ok(AT_MINUS_1));
    for b in [i32::MIN, -LIMIT, LIMIT, i32::MAX] {
        assert!(lamports(b).is_err());
    }
}

#[test]
fn grid_is_monotone_over_all_representable_bins() {
    let mut last = 0;
    let mut over = false;
    for b in -LIMIT..=LIMIT {
        match lamports(b) {
            Ok(p) => {
                assert!(!over && p >= last);
                last = p;
            }
            Err(_) => {
                if b >= 0 {
                    over = true;
                } else {
                    assert_eq!(last, 0);
                }
            }
        }
    }
    assert!(over && last > 18_000_000_000_000_000_000);
}

#[test]
fn signed_ring_with_wrap_and_future_refusal() {
    // idx 0, previous sample at 1. Active cumulative totals can be negative.
    let mut data = [0u8; 96];
    data[..8].copy_from_slice(&[139, 194, 131, 179, 140, 179, 229, 244]);
    data[16] = 2;
    data[24] = 2;
    for (i, t, c) in [(0, 500u64, -2500i128), (1, 300, -1500)] {
        let p = 32 + 32 * i;
        data[p..p + 16].copy_from_slice(&c.to_le_bytes());
        data[p + 16..p + 24].copy_from_slice(&(t - 10).to_le_bytes());
        data[p + 24..p + 32].copy_from_slice(&t.to_le_bytes());
    }
    assert_eq!(
        Head::live(&data, 530),
        Ok(Head {
            at: 500,
            cumulative: -2500
        })
    );
    assert_eq!(Head::live(&data, 499), Err(STALE));
    assert_eq!(Head::live(&data, 531), Err(STALE));
    for n in 0..data.len() {
        assert!(Head::live(&data[..n], 500).is_err());
    }
    data[8..16].copy_from_slice(&u64::MAX.to_le_bytes());
    assert_eq!(Head::live(&data, 500), Err(ORACLE));
}

struct Stream {
    h: [u8; SIZE],
    f: [u8; FEED],
    point: Head,
}
impl Stream {
    fn start() -> Self {
        let mut s = Self {
            h: [0; SIZE],
            f: [0; FEED],
            point: Head {
                at: 1000,
                cumulative: 0,
            },
        };
        observe(&mut s.h, &mut s.f, true, s.point, 1000).unwrap();
        s
    }
    fn step(&mut self, dt: u64, bin: i32, lag: u64) {
        self.point.at += dt;
        self.point.cumulative += i128::from(dt) * i128::from(bin);
        observe(
            &mut self.h,
            &mut self.f,
            false,
            self.point,
            self.point.at + lag,
        )
        .unwrap();
    }
    fn feed(&self) -> [u64; 4] {
        [0, 8, 16, 24].map(|i| number(&self.f, i).unwrap())
    }
}

#[test]
fn unequal_intervals_are_weighted_by_time() {
    let mut s = Stream::start();
    for _ in 0..12 {
        s.step(30, 800, 0);
    }
    for _ in 0..5 {
        s.step(90, -1, 0);
    }
    assert_eq!(s.feed(), [0; 4]);
    s.step(90, -1, 0);
    assert_eq!(s.feed(), [1900, AT_MINUS_1, AT_MINUS_1, AT_MINUS_1]);
}

#[test]
fn skew_and_signed_fractional_deltas() {
    let mut s = Stream::start();
    for _ in 0..15 {
        s.step(29, 0, 0);
        s.step(1, -1, 0);
        assert_eq!(s.feed(), [0; 4]);
        s.step(30, 1, 0);
    }
    // -1/30 floors to -1. Equal weighting breaks ties at the lower bin.
    assert_eq!(s.feed(), [1900, AT_MINUS_1, AT_MINUS_1, AT_MINUS_1]);
    let prev = s.feed();
    s.step(70, 35, 21); // 91s between Clock reads even with recent source
    assert_eq!(s.feed(), prev);
    assert_eq!(s.h[48], 0);
    for _ in 0..10 {
        s.step(90, 35, 0);
    }
    assert_eq!(s.feed(), prev); // only 879 seconds of new live coverage
    s.step(30, 35, 0);
    assert_eq!(s.feed(), [2900, AT_35, AT_35, AT_MINUS_1]);
}

#[test]
fn clock_and_source_must_advance() {
    let mut s = Stream::start();
    s.step(60, 35, 1);
    let old = s.h;
    let p = s.point;
    for (time, head, err) in [
        (1060, p, TIME),
        (1062, Head { at: 1059, ..p }, TIME),
        (1062, Head { cumulative: 0, ..p }, ORACLE),
        (
            1090,
            Head {
                at: 1090,
                cumulative: i128::MIN,
            },
            ORACLE,
        ),
    ] {
        assert_eq!(observe(&mut s.h, &mut s.f, false, head, time), Err(err));
        assert_eq!(s.h, old);
    }
}

#[test]
fn invalid_saved_window_cannot_be_hidden_by_replay_rollover_or_a_gap() {
    let mut s = Stream::start();
    for _ in 0..15 {
        s.step(60, 35, 0);
    }
    for dt in [0, 60, 91] {
        let head = Head {
            at: s.point.at + dt,
            cumulative: s.point.cumulative + i128::from(dt) * 35,
        };
        for case in 0..7 {
            let (mut history, mut feed) = (s.h, s.f);
            match case {
                0 => feed.fill(0), // Would reinitialize the high and reference.
                1 => {
                    feed[..8].copy_from_slice(&(s.point.at - 1).to_le_bytes());
                    #[cfg(feature = "live-rate")]
                    feed.copy_within(..8, 32);
                }
                2 => history[53 + 14 * 5] = 0, // Would roll out on the next append.
                3 => history[48] -= 1,         // A counted interval is missing.
                4 => history[16..32].copy_from_slice(&i128::MAX.to_le_bytes()),
                5 => history[49..53].copy_from_slice(&i32::MIN.to_le_bytes()),
                _ => {
                    history[48] += 1; // Extra interval after full coverage.
                    history[53 + 15 * 5] = 60;
                }
            }
            let before = (history, feed);
            assert_eq!(
                observe(&mut history, &mut feed, false, head, head.at),
                Err(STATE),
                "case {case}, dt {dt}"
            );
            assert_eq!((history, feed), before);
        }
    }
}

#[test]
fn delayed_anchor_requires_both_clocks_and_keeps_the_source_timestamp() {
    let mut s = Stream::start();
    observe(&mut s.h, &mut s.f, true, s.point, 1030).unwrap();
    for _ in 0..10 {
        s.step(90, 35, 0);
    }
    assert_eq!(s.feed(), [0; 4]); // 900 source seconds, 870 Clock seconds.
    s.step(0, 35, 30);
    assert_eq!(s.feed(), [0; 4]); // Time alone cannot publish.
    s.step(30, 35, 30);
    assert_eq!(s.feed(), [1930, AT_35, AT_35, AT_35]);
    s.step(60, 35, 30);
    assert_eq!(s.feed()[0], 1990);
}

#[test]
fn sliding_window_matches_expanded_seconds() {
    let mut s = Stream::start();
    let mut ranges = std::collections::VecDeque::new();
    let mut high = 0;
    for i in 0..600u64 {
        let dt = 30 + ((i * 37) % 61);
        let b = ((i * 193) % 333) as i32 - 150;
        s.step(dt, b, 0);
        ranges.push_back((dt, b));
        let mut span = ranges.iter().map(|(t, _)| t).sum::<u64>();
        if span < 900 {
            assert_eq!(s.feed(), [0; 4]);
            continue;
        }
        while span - ranges[0].0 >= 900 {
            span -= ranges.pop_front().unwrap().0;
        }
        let mut seconds: Vec<i32> = ranges
            .iter()
            .flat_map(|&(t, id)| std::iter::repeat_n(id, t as usize))
            .collect();
        seconds.sort_unstable();
        let current = lamports(seconds[(seconds.len() - 1) / 2]).unwrap();
        let prior = if high == 0 { current } else { high };
        high = high.max(current);
        assert_eq!(s.feed(), [s.point.at, current, high, prior]);
    }
}

#[cfg(feature = "live-rate")]
mod live_rate {
    use super::*;

    fn warm() -> Stream {
        let mut s = Stream::start();
        assert_eq!(s.f.len(), 520);
        assert_eq!(s.h.len(), 199);
        for _ in 0..15 {
            assert_eq!(s.f, [0; 520]);
            s.step(60, 35, 0);
        }
        assert_eq!(s.feed(), [1900, AT_35, AT_35, AT_35]);
        assert_eq!(&s.f[32..64], &s.f[..32]);
        assert_eq!(number(&s.f, 64), Ok(AT_35));
        assert_eq!(s.f[72..512], [0; 440]);
        assert_eq!(&s.f[512..], b"ATHREF02");
        s
    }

    #[test]
    fn only_publications_shift_the_last_twelve_snapshots() {
        let mut s = warm();
        let initial = s.f;
        let state = s.h;
        s.step(0, 0, 1);
        s.step(29, 60, 0);
        assert_eq!(s.f, initial);
        assert_eq!(s.h, state);
        let mut expected = vec![initial[32..72].to_vec()];
        for i in 1..=135 {
            s.step(if i == 1 { 1 } else { 30 }, 60, 0);
            assert_eq!(s.feed()[0], 1900 + i * 30);
            let mut snapshot = s.f[..32].to_vec();
            snapshot.extend(AT_35.to_le_bytes());
            expected.insert(0, snapshot);
            expected.truncate(12);
            let mut bytes = expected.concat();
            bytes.resize(480, 0);
            assert_eq!(s.f[32..512], bytes);
            assert_eq!(&s.f[512..], b"ATHREF02");
        }
        assert_eq!(s.feed()[2], AT_60);
    }

    #[test]
    fn gaps_keep_both_values_and_only_clear_elapsed_history() {
        let mut s = warm();
        for _ in 0..16 {
            s.step(60, 60, 0);
        }
        let high = AT_60;
        let initial = AT_35;
        s.step(90, 60, 0);
        assert_eq!(number(&s.f, 72), Ok(2860));
        s.step(60, 60, 30);
        assert_eq!(number(&s.f, 112), Ok(2860));
        let last = s.f;
        let (dip_bin, dip_price) = if cfg!(feature = "wide-grid") {
            (40, 1_220_794)
        } else {
            (5, 1_005_010)
        };
        s.step(91, dip_bin, 0); // Only 61 seconds between Clock reads.
        for _ in 0..9 {
            s.step(90, dip_bin, 0);
        }
        assert_eq!(s.f, last);
        s.step(90, dip_bin, 0);
        assert_eq!(s.feed(), [4001, dip_price, high, high]);
        assert_eq!(number(&s.f, 64), Ok(initial));
        assert_eq!(s.f[72..512], [0; 440]);
        s.step(30, dip_bin, 0);
        assert_eq!(number(&s.f, 72), Ok(4001));
        assert_eq!(s.f[112..512], [0; 400]);

        // The first publication after a gap can itself trigger a reset.
        s.step(91, -120, 0);
        for _ in 0..10 {
            s.step(90, -120, 0);
        }
        assert_eq!(s.feed()[2], high);
        assert_eq!(number(&s.f, 64), Ok(high));
        for _ in 0..20 {
            s.step(60, 60, 0);
        }
        assert_eq!(s.feed()[1], high);
        assert_eq!(number(&s.f, 64), Ok(high));
    }

    #[cfg(feature = "wide-grid")]
    #[test]
    fn one_position_spans_the_reset_and_buyback_boundaries() {
        let mut s = warm();
        for (bin, expected_ref) in [
            (60, AT_35),
            (39, AT_35),
            (38, AT_35),
            (28, AT_35),
            (27, AT_60),
            (16, AT_60),
            (15, AT_60),
        ] {
            for _ in 0..15 {
                s.step(60, bin, 0);
            }
            let [_, p, h, _] = s.feed();
            assert_eq!(h, AT_60);
            assert_eq!(p, lamports(bin).unwrap());
            assert_eq!(10 * p <= 9 * h, bin <= 38);
            assert_eq!(20 * p <= 17 * h, bin <= 27);
            assert_eq!(5 * p <= 4 * h, bin <= 15);
            assert_eq!(number(&s.f, 64), Ok(expected_ref));
        }
    }

    #[test]
    fn invalid_history_fails_even_on_a_repeat_endpoint() {
        let mut s = warm();
        s.step(60, 35, 0);
        s.step(60, 35, 0);
        let original = s.h;
        for (offset, value) in [
            (32, 2019),       // leading record mismatch
            (72, 2020),       // duplicate
            (72, 2021),       // newer than its predecessor
            (72, 1929),       // gap > 90
            (80, 0),          // zero price
            (96, AT_35 - 1),  // inconsistent high chain
            (64, 0),          // missing current reference
            (104, AT_35 + 1), // reference above prior
            (144, AT_35 - 1), // inconsistent carry from oldest
            (152 + 8, 1),     // nonzero padding
            (512, 0),         // missing marker
        ] {
            let mut bad = s.f;
            bad[offset..offset + 8].copy_from_slice(&u64::to_le_bytes(value));
            let before = bad;
            assert_eq!(
                observe(&mut s.h, &mut bad, false, s.point, s.point.at),
                Err(STATE)
            );
            assert_eq!(bad, before);
            assert_eq!(s.h, original);
        }
        for len in [32, 512, 519] {
            assert_eq!(
                observe(&mut s.h, &mut s.f[..len], false, s.point, s.point.at),
                Err(STATE)
            );
        }
        s.f[72..112].fill(0);
        assert_eq!(
            observe(&mut s.h, &mut s.f, false, s.point, s.point.at),
            Err(STATE)
        );
    }
}

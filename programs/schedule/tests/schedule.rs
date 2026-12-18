use bungeefi_schedule::{
    Action::{self, Buyback, LpBurn},
    AuthenticatedWindowSeed as Seed, Error, Market, Schedule, Timing, TURNS, TURN_SECONDS,
    WINDOW_SECONDS,
};

const BUY: Market = Market {
    price: 80,
    high: 100,
};
const LP: Market = Market {
    price: 95,
    high: 100,
};

// Synthetic records only in host tests. No seed fixture is linked into the library.
fn fixture(window: u64) -> Seed {
    Seed::from_verified_record(window, [7; 32]).unwrap()
}

fn clock(seed: Seed, turn: u64, action: Action) -> Timing {
    let now = seed.record().0 * WINDOW_SECONDS + turn * TURN_SECONDS;
    seed.timing(now, action).unwrap()
}

#[test]
fn pinned_vectors_for_both_domains() {
    // Independent Python hashlib / struct '<QQ' window, pair with little-endian words.
    let seed = fixture(42);
    let mut state = Schedule::default();
    let mut proceeds = 2_400_019;
    for (turn, buy_offset, buy, burn_offset, burn) in [
        (0, 514, 122_851, 383, 92_591),
        (1, 308, 77_151, 510, 107_411),
        (22, 493, 93_230, 413, 84_130),
        (23, 366, 106_770, 398, 115_870),
    ] {
        let start = 42 * 21_600 + turn * 900;
        let b = clock(seed, turn, Buyback);
        let l = clock(seed, turn, LpBurn);
        assert_eq!(
            (b.opens - start, l.opens - start),
            (buy_offset, burn_offset)
        );
        assert_eq!(state.buyback(&seed, b.opens, BUY, proceeds), Ok(buy));
        proceeds -= buy;
        // Exactly the same six-hour basis with a 5% drawdown.
        assert_eq!(
            state.lp_burn(&seed, l.opens, LP, 240_001_900, 1_000_000),
            Ok(burn)
        );
    }
}

#[test]
fn only_seed_window_and_action_select_the_draw() {
    let sample = |seed: Seed, action: Action, delay: u64| {
        let mut state = Schedule::default();
        let mut offsets = Vec::new();
        let mut amounts = Vec::new();
        for i in 0..24 {
            let now = clock(seed, i, action).opens + delay;
            let amount = match action {
                Buyback => state.buyback(&seed, now, BUY, 2_400_000 - state.spent),
                LpBurn => state.lp_burn(&seed, now, LP, 240_000_000, 1_000_000),
            }
            .unwrap();
            offsets.push(now % 900 - delay);
            amounts.push(amount);
        }
        (offsets, amounts)
    };
    let seed = fixture(42);
    let reference = sample(seed, Buyback, 0);
    assert_eq!(reference, sample(seed, Buyback, 59));
    for (time, amount) in [
        sample(Seed::from_verified_record(42, [8; 32]).unwrap(), Buyback, 0),
        sample(fixture(43), Buyback, 0),
        sample(seed, LpBurn, 0),
    ] {
        assert_ne!(time, reference.0);
        assert_ne!(amount, reference.1);
        assert!(amount.iter().all(|n| (75_000..=125_000).contains(n)));
        assert_eq!(amount.iter().sum::<u64>(), 2_400_000);
    }
}

#[test]
fn exact_sums_caps_and_continuous_rollovers() {
    assert_eq!((TURN_SECONDS, TURNS, WINDOW_SECONDS), (900, 24, 21_600));
    let mut state = Schedule::default();
    let mut previous = 0;
    for (window, budget) in (1..=512)
        .chain([2_400_019, u64::MAX - 1, u64::MAX])
        .enumerate()
    {
        let seed =
            Seed::from_verified_record(window as u64, [(window % 255 + 1) as u8; 32]).unwrap();
        let mut remaining = budget;
        for turn in 0..24 {
            let start = window as u64 * 21_600 + turn * 900;
            let b = clock(seed, turn, Buyback);
            assert!((300..=540).contains(&(b.opens - start)));
            assert_eq!(b.closes, b.opens + 60);
            assert!(b.closes <= start + 900);
            assert!(previous == 0 || b.opens - previous >= 601);
            previous = b.closes - 1;
            let amount = state.buyback(&seed, previous, BUY, remaining).unwrap();
            let x = u128::from(budget);
            assert!((x * 3 / 96..=(x * 5).div_ceil(96)).contains(&u128::from(amount)));
            remaining = remaining.checked_sub(amount).unwrap();
            assert_eq!(state.budget, budget);
            assert_eq!(state.spent, budget - remaining);
            assert_eq!(
                state.buyback(&seed, previous, BUY, remaining),
                Err(Error::AlreadyProcessed)
            );
        }
        assert_eq!(remaining, 0);
    }
}

#[test]
fn only_current_interval_once_per_lane() {
    let seed = fixture(42);
    let mut state = Schedule::default();
    let b = clock(seed, 4, Buyback);
    let l = clock(seed, 4, LpBurn);
    for now in [b.opens - 1, b.closes, b.closes + 1] {
        assert_eq!(
            state.buyback(&seed, now, BUY, 24_000),
            Err(Error::OutsideInterval)
        );
        assert_eq!(seed.timing(now, Buyback), Ok(b));
    }
    assert_eq!(
        state.lp_burn(&seed, l.opens - 1, LP, 1_000_000, 1000),
        Err(Error::OutsideInterval)
    );
    assert_eq!(state, Schedule::default());
    state.buyback(&seed, b.opens, BUY, 24_000).unwrap();
    let after = state;
    assert_eq!(
        state.buyback(&seed, b.closes - 1, BUY, 24_000),
        Err(Error::AlreadyProcessed)
    );
    assert_eq!(state, after);
    state
        .lp_burn(&seed, l.closes - 1, LP, 1_000_000, 1000)
        .unwrap();
    let after = state;
    assert_eq!(
        state.lp_burn(&seed, l.closes - 1, LP, 2_000_000, 1000),
        Err(Error::AlreadyProcessed)
    );
    assert_eq!(state, after);
    let later = clock(seed, 19, Buyback).opens;
    state.buyback(&seed, later, BUY, 24_000).unwrap();
    assert_eq!(
        state.lp_burn(&seed, clock(seed, 18, LpBurn).opens, LP, 1_000_000, 1000),
        Err(Error::AlreadyProcessed)
    );
}

#[test]
fn paused_and_late_buys_never_redivide_or_spend_new_receipts() {
    let seed = fixture(42);
    let mut state = Schedule::default();
    let mut full = Schedule::default();
    let budget = 123_457;
    let fresh = 70_001;
    let mut remaining = budget;
    for i in 0..24 {
        let now = clock(seed, i, Buyback).opens;
        let slice = full.buyback(&seed, now, BUY, budget - full.spent).unwrap();
        match i {
            0..=3 | 12..=22 => continue,
            5 => {
                let before = state;
                assert_eq!(
                    state.buyback(&seed, now, Market { price: 81, ..BUY }, remaining),
                    Err(Error::Ineligible)
                );
                assert_eq!(state, before);
            }
            _ => {
                let booked = remaining + if i > 4 { fresh } else { 0 };
                assert_eq!(state.buyback(&seed, now, BUY, booked), Ok(slice));
                remaining -= slice;
            }
        }
    }
    assert_eq!(state.budget, budget);
    assert_eq!(state.spent, budget - remaining);
    assert!(remaining > budget / 2);
    let next = fixture(43);
    let paid = state
        .buyback(&next, clock(next, 0, Buyback).opens, BUY, remaining + fresh)
        .unwrap();
    assert_eq!(state.budget, remaining + fresh);
    assert_eq!(state.spent, paid);
    assert!(paid < state.budget / 16);
}

#[test]
fn lp_tracks_current_supply_and_price_and_never_empties_inventory() {
    let seed = fixture(42);
    let mut state = Schedule::default();
    for (i, price, supply, basis) in [
        (0, 95, 240_000_000, 2_400_000),
        (1, 90, 120_000_000, 2_400_000),
        (2, 80, 120_000_000, 4_800_000),
        (22, 75, 12_000_000, 600_000),
    ] {
        let now = clock(seed, i, LpBurn).opens;
        let market = Market { price, ..LP };
        let mut reference = Schedule::default();
        let expected = reference
            .lp_burn(&seed, now, LP, basis * 100, 1_000_000)
            .unwrap();
        let before = state;
        for owned in [0, expected - 1, expected, supply + 1] {
            assert_eq!(
                state.lp_burn(&seed, now, market, supply, owned),
                Err(Error::InsufficientInventory)
            );
            assert_eq!(state, before);
        }
        assert_eq!(
            state.lp_burn(&seed, now, market, supply, expected + 1),
            Ok(expected)
        );
    }
    assert_eq!(state.burn_through, 23);
    assert_eq!(state.budget, 0);
}

#[test]
fn invalid_prices_thresholds_empty_and_underfunded_books() {
    let mut state = Schedule::default();
    let seed = fixture(42);
    let now = clock(seed, 0, Buyback).opens;
    let lp = clock(seed, 0, LpBurn).opens;
    for market in [
        Market { price: 0, high: 0 },
        Market { price: 0, ..LP },
        Market { price: 101, ..LP },
    ] {
        assert_eq!(
            state.buyback(&seed, now, market, 2400),
            Err(Error::InvalidMarket)
        );
        assert_eq!(
            state.lp_burn(&seed, lp, market, 2400, 200),
            Err(Error::InvalidMarket)
        );
    }
    assert_eq!(
        state.lp_burn(&seed, lp, Market { price: 96, ..LP }, 2400, 200),
        Err(Error::Ineligible)
    );
    assert_eq!(
        state.buyback(&seed, now, BUY, 0),
        Err(Error::InsufficientInventory)
    );
    assert_eq!(state, Schedule::default());
    let amount = state.buyback(&seed, now, BUY, 2400).unwrap();
    let before = state;
    assert_eq!(
        state.buyback(&seed, clock(seed, 1, Buyback).opens, BUY, 2399 - amount),
        Err(Error::InsufficientInventory)
    );
    assert_eq!(state, before);
}

#[test]
fn wrong_changed_and_replayed_seed_records_fail_closed() {
    assert_eq!(
        Seed::from_verified_record(1, [0; 32]),
        Err(Error::InvalidSeed)
    );
    assert_eq!(
        Seed::from_verified_record(u64::MAX, [1; 32]),
        Err(Error::InvalidSeed)
    );
    let seed = fixture(42);
    let mut state = Schedule::default();
    state
        .buyback(&seed, clock(seed, 0, Buyback).opens, BUY, 1)
        .unwrap();
    let before = state;
    let alternate = Seed::from_verified_record(42, [8; 32]).unwrap();
    assert_eq!(
        state.lp_burn(
            &alternate,
            clock(alternate, 1, LpBurn).opens,
            LP,
            1_000_000,
            1000
        ),
        Err(Error::SeedChanged)
    );
    for other in [fixture(41), fixture(43)] {
        assert_eq!(
            state.buyback(&seed, clock(other, 0, Buyback).opens, BUY, 100),
            Err(Error::WrongWindow)
        );
    }
    assert_eq!(
        state.buyback(&fixture(41), clock(fixture(41), 0, Buyback).opens, BUY, 1),
        Err(Error::WrongWindow)
    );
    assert_eq!(state, before);
}

#[test]
fn full_width_math_and_corrupt_state() {
    let mut state = Schedule::default();
    let seed = fixture(0);
    let extreme = Market {
        price: 1,
        high: u64::MAX,
    };
    let mut total = 0u64;
    for turn in 0..24 {
        let now = clock(seed, turn, LpBurn).opens;
        total += state
            .lp_burn(&seed, now, extreme, u64::MAX, u64::MAX)
            .unwrap();
    }
    assert_eq!(total, (u64::MAX - 1) / 5);
    let last = fixture(u64::MAX / WINDOW_SECONDS);
    assert_eq!(last.timing(u64::MAX, LpBurn), Err(Error::Arithmetic));
    for mut bad in [
        Schedule { spent: 1, ..state },
        Schedule {
            buy_through: 25,
            ..state
        },
        Schedule {
            seed: [0; 32],
            ..state
        },
        Schedule { budget: 1, ..state },
    ] {
        let before = bad;
        assert_eq!(
            bad.buyback(&seed, clock(seed, 23, Buyback).opens, BUY, 10),
            Err(Error::InvalidState)
        );
        assert_eq!(bad, before);
    }
}

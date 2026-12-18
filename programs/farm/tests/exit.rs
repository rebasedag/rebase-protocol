use farm_lab::stream::{split, Position, Stream, SCALE, START};
use solana_program_error::ProgramError;

const DAY: u64 = 86_400;
const DAILY: u64 = 5_200_000_000;

#[test]
fn fee_conserves_every_lamport_across_all_accepted_rates() {
    for bps in 0..=500 {
        assert_eq!(split(0, bps), Err(ProgramError::InvalidArgument));
        for gross in [1, 19, 20, 21, 9_999, 10_000, 10_001, u64::MAX] {
            let (net, fee) = split(gross, bps).unwrap();
            let scaled = u128::from(gross) * u128::from(bps);
            assert!(net > 0 && net + fee == gross && fee <= gross / 20);
            assert_eq!(scaled - u128::from(fee) * 10_000, scaled % 10_000);
        }
    }
    assert_eq!(split(1, u16::MAX), Err(ProgramError::InvalidArgument));
}

#[test]
fn all_representable_market_doublings_survive_burn_and_payout() {
    for tier in 1..=27 {
        let threshold = START << tier;
        for (peak, rate) in [
            (threshold - 1, DAILY >> (tier - 1)),
            (threshold, DAILY >> tier),
        ] {
            let mut f = Stream {
                total: 1,
                ..Stream::default()
            };
            let mut p = Position {
                balance: 1,
                ..Position::default()
            };
            f.market(peak - START, 0).unwrap();
            f.market(0, peak - START).unwrap();
            f.advance(DAY).unwrap();
            p.settle(f.index).unwrap();
            assert_eq!(f.exit(&mut p, START), Ok((1, rate)));
            assert_eq!((f.supply, f.issued, f.peak), (START + rate, rate, peak));
            f.advance(2 * DAY).unwrap();
            assert_eq!(f.issued, rate);
        }
    }
}

#[cfg(feature = "integrated")]
#[test]
fn market_halving_keeps_earned_fraction_and_exit_books_holder_burn_once() {
    let mut f = Stream {
        total: 1,
        ..Stream::default()
    };
    let mut p = Position {
        balance: 1,
        ..Position::default()
    };
    f.advance(3).unwrap();
    let minted = 2 * START - f.supply;
    f.market(minted, 0).unwrap();
    assert_eq!(f.peak, 2 * START);
    // Three seconds at the first rate plus one at half rate earn one
    // more unit than flooring each interval independently.
    f.advance(4).unwrap();
    let payout = (3 * DAILY + DAILY / 2) / DAY;
    assert_eq!(payout, 3 * DAILY / DAY + (DAILY / 2) / DAY + 1);
    p.settle(f.index).unwrap();
    let peak = f.peak;
    let physical = START + minted - 1_000_000;
    assert_eq!(f.exit(&mut p, physical), Ok((1, payout)));
    assert_eq!((f.claimed, f.issued, f.remainder), (payout, payout, 0));
    let after = physical + payout;
    f.observe_mint(after).unwrap();
    assert_eq!((f.supply, f.peak), (after, peak));
    f.market(0, 20).unwrap();
    f.observe_mint(after - 20).unwrap();
    assert_eq!((f.supply, f.peak), (after - 20, peak));
}

#[test]
fn all_stake_and_whole_rewards_leave_together() {
    let mut f = Stream {
        total: 10,
        ..Stream::default()
    };
    let mut p = Position {
        balance: 7,
        ..Position::default()
    };
    f.advance(DAY).unwrap();
    assert_eq!(f.exit(&mut p, START), Err(ProgramError::InvalidAccountData));
    p.settle(f.index).unwrap();
    let earned = DAILY * 7 / 10;
    let before = (f.supply, f.peak, f.issued);
    assert_eq!(f.exit(&mut p, START).unwrap(), (7, earned));
    assert_eq!((p.balance, p.unpaid, f.total), (0, 0, 3));
    assert_eq!((f.supply, f.peak, f.issued), before);
    assert_eq!(
        f.exit(&mut p, START + earned),
        Err(ProgramError::InsufficientFunds)
    );
    // The remaining staker owns the next day's accrual.
    f.advance(2 * DAY).unwrap();
    p.settle(f.index).unwrap();
    assert_eq!(p.unpaid, 0);
    p.balance = 3;
    f.total += 3;
    f.advance(3 * DAY).unwrap();
    p.settle(f.index).unwrap();
    assert_eq!(f.exit(&mut p, START + earned).unwrap(), (3, DAILY / 2 - 1));
    assert_eq!(p.unpaid, SCALE - 2);
}

#[test]
fn zero_whole_rewards_and_subsequent_reentry_preserve_fraction() {
    let mut f = Stream {
        total: 1_000_000_000,
        ..Stream::default()
    };
    let mut p = Position {
        balance: 1,
        ..Position::default()
    };
    f.advance(1).unwrap();
    p.settle(f.index).unwrap();
    let fraction = u128::from(DAILY / DAY) * SCALE / 1_000_000_000;
    assert_eq!(f.exit(&mut p, START).unwrap(), (1, 0));
    assert_eq!(p.unpaid, fraction);
    f.advance(DAY).unwrap();
    p.settle(f.index).unwrap();
    assert_eq!(p.unpaid, fraction);
    f.total += 1;
    p.balance = 1;
    f.advance(2 * DAY).unwrap();
    p.settle(f.index).unwrap();
    assert_eq!(f.exit(&mut p, START).unwrap(), (1, 5));
    assert_eq!(p.unpaid, fraction + SCALE / 5);
}

#[test]
fn last_exit_clears_time_remainder_and_empty_interval_cannot_earn() {
    let mut f = Stream {
        total: 1,
        ..Stream::default()
    };
    let mut p = Position {
        balance: 1,
        ..Position::default()
    };
    f.advance(1).unwrap();
    assert_ne!(f.remainder, 0);
    p.settle(f.index).unwrap();
    assert_eq!(f.exit(&mut p, START).unwrap(), (1, DAILY / DAY));
    assert_eq!((f.total, f.remainder), (0, 0));
    f.advance(365 * DAY).unwrap();
    assert_eq!(f.issued, DAILY / DAY);
    assert_eq!(f.index, p.checkpoint);
}

#[cfg(feature = "integrated")]
#[test]
fn zero_reward_exit_reconciles_an_external_burn_without_issuing() {
    let mut f = Stream {
        total: 1,
        ..Stream::default()
    };
    let mut p = Position {
        balance: 1,
        ..Position::default()
    };
    assert_eq!(
        f.exit(&mut p, START + 1),
        Err(ProgramError::InvalidAccountData)
    );
    assert_eq!((p.balance, f.total), (1, 1));
    assert_eq!(f.exit(&mut p, START - 100).unwrap(), (1, 0));
    assert_eq!((f.supply, f.peak, f.claimed), (START - 100, START, 0));
}

//! Deterministic scheduling for one market. Read the trust contract in README.md
//! before using this library. All inputs must come from validated program state.
#![no_std]
#![forbid(unsafe_code)]

use solana_sha256_hasher::hashv;

#[cfg(feature = "orao-v2")]
pub mod orao;

pub const TURN_SECONDS: u64 = 900;
pub const TURNS: u64 = 24;
pub const WINDOW_SECONDS: u64 = TURN_SECONDS * TURNS;
pub const OPEN_SECONDS: u64 = 60;
const FIRST_OFFSET: u64 = 300;
const LAST_OFFSET: u64 = 540;
const MIN_SHIFT_BPS: u64 = 500;
const MAX_SHIFT_BPS: u64 = 2500;

#[derive(Clone, Copy, Debug, Eq, PartialEq)]
pub enum Error {
    InvalidSeed,
    WrongWindow,
    SeedChanged,
    InvalidState,
    InvalidMarket,
    Ineligible,
    OutsideInterval,
    AlreadyProcessed,
    InsufficientInventory,
    Arithmetic,
}

#[derive(Clone, Copy, Debug, Eq, PartialEq)]
pub enum Action {
    Buyback,
    LpBurn,
}

#[derive(Clone, Copy, Debug, Eq, PartialEq)]
pub struct Market {
    pub price: u64,
    pub high: u64,
}

#[derive(Clone, Copy, Debug, Eq, PartialEq)]
pub struct Timing {
    pub opens: u64,
    pub closes: u64,
}

/// A previously authenticated record for exactly one Unix window.
/// Private fields prevent passing raw instruction bytes by accident.
#[derive(Clone, Copy, Debug, Eq, PartialEq)]
pub struct AuthenticatedWindowSeed {
    window: u64,
    bytes: [u8; 32],
}

impl AuthenticatedWindowSeed {
    /// Trust boundary. Only load the unique, pre-window, immutable result from
    /// a verified provider or the program's authenticated cache. No proof here.
    pub fn from_verified_record(window: u64, bytes: [u8; 32]) -> Result<Self, Error> {
        if bytes == [0; 32] || window > u64::MAX / WINDOW_SECONDS {
            return Err(Error::InvalidSeed);
        }
        Ok(Self { window, bytes })
    }

    pub fn record(&self) -> (u64, [u8; 32]) {
        (self.window, self.bytes)
    }

    /// Current turn only. Repeated calls within a turn cannot reroll it.
    pub fn timing(&self, now: u64, action: Action) -> Result<Timing, Error> {
        Ok(self.draw(now, action)?.timing)
    }

    fn draw(&self, now: u64, action: Action) -> Result<Draw, Error> {
        if self.window != now / WINDOW_SECONDS {
            return Err(Error::WrongWindow);
        }
        let turn = (now % WINDOW_SECONDS) / TURN_SECONDS;
        let domain: &[u8] = match action {
            Action::Buyback => b"bungeefi/schedule/v1/buy",
            Action::LpBurn => b"bungeefi/schedule/v1/burn",
        };
        // Two independent timing words and one signed size shift per pair.
        let hash = hashv(&[
            domain,
            &self.window.to_le_bytes(),
            &(turn / 2).to_le_bytes(),
            &self.bytes,
        ]);
        let mut words = hash.as_ref().chunks_exact(8);
        let mut word = || -> Result<u64, Error> {
            Ok(u64::from_le_bytes(
                words
                    .next()
                    .ok_or(Error::Arithmetic)?
                    .try_into()
                    .map_err(|_| Error::Arithmetic)?,
            ))
        };
        let (first, second, size) = (word()?, word()?, word()?);
        let even = turn % 2 == 0;
        let time = if even { first } else { second };
        let offset = FIRST_OFFSET + time % (LAST_OFFSET - FIRST_OFFSET + 1);
        let opens = (now / TURN_SECONDS * TURN_SECONDS)
            .checked_add(offset)
            .ok_or(Error::Arithmetic)?;
        let closes = opens.checked_add(OPEN_SECONDS).ok_or(Error::Arithmetic)?;
        Ok(Draw {
            turn,
            timing: Timing { opens, closes },
            increase: even == (size & 1 == 0),
            shift_bps: MIN_SHIFT_BPS + (size >> 1) % (MAX_SHIFT_BPS - MIN_SHIFT_BPS + 1),
        })
    }
}

struct Draw {
    turn: u64,
    timing: Timing,
    increase: bool,
    shift_bps: u64,
}

impl Draw {
    fn amount(&self, basis: u64) -> Result<u64, Error> {
        let whole = basis / TURNS;
        let share = whole + u64::from(self.turn < basis % TURNS);
        let shift = u64::try_from(u128::from(whole) * u128::from(self.shift_bps) / 10_000)
            .map_err(|_| Error::Arithmetic)?;
        if self.increase {
            share.checked_add(shift)
        } else {
            share.checked_sub(shift)
        }
        .ok_or(Error::Arithmetic)
    }
}

/// One shared state per market. Persist fields explicitly with settlement.
/// Cursors are one-based within the window. A zero seed is only valid at genesis.
#[derive(Clone, Copy, Debug, Default, Eq, PartialEq)]
pub struct Schedule {
    pub window: u64,
    pub seed: [u8; 32],
    pub buy_through: u64,
    pub burn_through: u64,
    pub budget: u64,
    pub spent: u64,
}

impl Schedule {
    /// Return exact input in booked proceeds units. Never include donations.
    /// Ok(0) still consumes a dust turn. Every Err leaves the state unchanged.
    pub fn buyback(
        &mut self,
        seed: &AuthenticatedWindowSeed,
        now: u64,
        market: Market,
        accounted: u64,
    ) -> Result<u64, Error> {
        let (mut next, draw) = self.prepare(seed, now, market, Action::Buyback)?;
        if next.buy_through == 0 {
            if accounted == 0 {
                return Err(Error::InsufficientInventory);
            }
            next.budget = accounted;
        }
        let remaining = next
            .budget
            .checked_sub(next.spent)
            .ok_or(Error::InvalidState)?;
        if accounted < remaining {
            return Err(Error::InsufficientInventory);
        }
        let amount = draw.amount(next.budget)?;
        if amount > remaining {
            return Err(Error::InvalidState);
        }
        next.spent = next.spent.checked_add(amount).ok_or(Error::Arithmetic)?;
        next.buy_through = draw.turn.checked_add(1).ok_or(Error::Arithmetic)?;
        *self = next;
        Ok(amount)
    }

    /// Return exact LP token inventory to burn. Recompute from current economic
    /// supply and drawdown each time. Leave terminal-bin policy to the protocol.
    pub fn lp_burn(
        &mut self,
        seed: &AuthenticatedWindowSeed,
        now: u64,
        market: Market,
        supply: u64,
        owned_x: u64,
    ) -> Result<u64, Error> {
        let (mut next, draw) = self.prepare(seed, now, market, Action::LpBurn)?;
        if owned_x == 0 || owned_x > supply {
            return Err(Error::InsufficientInventory);
        }
        // Both products of u64 factors fit u128, including at full supply.
        let loss = market
            .high
            .checked_sub(market.price)
            .ok_or(Error::InvalidMarket)?;
        let basis = (u128::from(supply) * u128::from(loss))
            .checked_div(5 * u128::from(market.high))
            .ok_or(Error::InvalidMarket)?;
        let amount = draw.amount(u64::try_from(basis).map_err(|_| Error::Arithmetic)?)?;
        if amount >= owned_x {
            return Err(Error::InsufficientInventory);
        }
        next.burn_through = draw.turn.checked_add(1).ok_or(Error::Arithmetic)?;
        *self = next;
        Ok(amount)
    }

    fn prepare(
        &self,
        seed: &AuthenticatedWindowSeed,
        now: u64,
        market: Market,
        action: Action,
    ) -> Result<(Self, Draw), Error> {
        let draw = seed.draw(now, action)?;
        let latest = self.buy_through.max(self.burn_through);
        if (self.seed == [0; 32] && *self != Self::default())
            || (self.seed != [0; 32] && latest == 0)
            || latest > TURNS
            || self.spent > self.budget
            || (self.buy_through == 0) != (self.budget == 0)
        {
            return Err(Error::InvalidState);
        }
        if seed.window < self.window {
            return Err(Error::WrongWindow);
        }
        let next = if seed.window > self.window || latest == 0 {
            Self {
                window: seed.window,
                seed: seed.bytes,
                ..Self::default()
            }
        } else {
            if self.seed != seed.bytes {
                return Err(Error::SeedChanged);
            }
            let cursor = match action {
                Action::Buyback => self.buy_through,
                Action::LpBurn => self.burn_through,
            };
            if draw.turn < cursor || draw.turn + 1 < latest {
                return Err(Error::AlreadyProcessed);
            }
            *self
        };
        if !(draw.timing.opens..draw.timing.closes).contains(&now) {
            return Err(Error::OutsideInterval);
        }
        if market.price == 0 || market.price > market.high {
            return Err(Error::InvalidMarket);
        }
        let threshold = match action {
            Action::Buyback => 80,
            Action::LpBurn => 95,
        };
        if u128::from(market.price) * 100 > u128::from(market.high) * threshold {
            return Err(Error::Ineligible);
        }
        Ok((next, draw))
    }
}

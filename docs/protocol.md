# Protocol rules

[Overview](../README.md) · [Farm ledger](../programs/farm/README.md) · [Instruction accounts](../keeper/README.md#damm-v2-instructions)

## Two prices to track

The [observer](../programs/observation/src/filter.rs) samples the DAMM v2 pool and publishes the lower time-weighted median. It takes the most recent complete sampling intervals that cover at least 15 minutes. With samples 30–90 seconds apart, the window spans 900–989 seconds. The **running high** follows the highest published price. The **confirmed high** starts at the first filtered price and updates to the running high after a drawdown of at least 15%.

During a rally from 1 to 1.30, the mint reference stays at 1. At 1.17 the drawdown is 10% and burning takes priority. At 1.105 the drawdown reaches 15% and the confirmed reference becomes 1.30. A recovery to 1.27 then puts the price inside the near-high mint band.

## Supply changes

The [rate calculation](../programs/treasury/src/live.rs) checks the rows in order. The percentages are rates on economic supply, which includes accrued, unpaid farm rewards.

| Filtered price | Action | Rate |
| --- | --- | --- |
| At least 10% below the running high | Burn | One tenth of the full drawdown per 6 hours |
| Above the confirmed high | Mint | One tenth of the gain over the confirmed high per 3 hours |
| Between 95% and 100% of the confirmed high, inclusive | Mint | 0.1% per 6 hours |
| Otherwise | Hold | No supply adjustment |

Settlement is permissionless after 120 seconds. Each call accounts for up to 300 seconds of eligible exposure and requires a feed no more than 90 seconds old. The rate can change during the window. If spot falls below one lamport per whole token, the observer cannot record it. Once the feed goes stale, rebases and treasury swaps wait for fresh data. After a gap longer than 90 seconds the observer needs a new full window.

**Example.** With economic supply of 100,000 and a steady 30% drawdown, the burn rate is 3% per six hours. A 120-second interval at that rate calls for about 16.67 tokens. Each new interval uses the updated supply and price history.

## Liquidity and repricing

The [handover](../programs/treasury/src/bootstrap.rs) expects 100,000 initial tokens. Contributors receive 51,280 and the pool receives 48,720. The launch allocates 95% of accepted SOL to the pool and 5% to the launch fee, subject to integer rounding. The router’s `mint` PDA receives mint authority and the original position NFT. It keeps 1% of inherited liquidity in that position, rounded down, and puts the remaining liquidity into a working position controlled by its `lp` PDA, subject to rounding. Both positions are unlocked.

During [settlement](../programs/treasury/src/damm.rs), the router removes working liquidity, adjusts token inventory, uses the pool’s swap mechanism to reprice and redeposits in one transaction. A failed transaction rolls back the changes. A change in token supply does not by itself set the exchange price.

- The router skips a burn if either inventory check would leave less than 0.1% of pre-burn economic supply in the working position. Ordinary trades can still take inventory below that level.
- If withdrawable working SOL and tracked SOL dust round down to zero, the router skips adjustments except at the token-only endpoint.
- A skip advances the settlement clock. The missed adjustment is never queued. A large adjustment relative to available inventory can cause a large price move.

## Treasury

Ten percent of each gross rebase mint accrues to the treasury. Fractional tenths of a base unit carry across mints. The remaining 90% goes to working liquidity.

Sales require a filtered price strictly above 95% of the running high. The router tries the booked inventory within the depth limit, then reduces the amount or waits if the quote fails. The unsold balance stays booked. At or below 80% of the running high, eligible buybacks spend accounted sale proceeds and burn the purchased tokens. Neither operation spends farm deposits.

Sales and buybacks have separate 15-minute cooldowns. Output cannot exceed 1% of the available output reserve and must reach at least 99% of the filtered quote. The sale search can skip a valid whole-token fill because quotes round to integers. A buyback checks one size per call. If that quote repeatedly misses the minimum, proceeds can remain unspent even when a smaller purchase would fit.

## Farming

The [farm](../programs/farm/src/stream.rs) starts at 5,200 tokens per day, shared by net SOL stake and time. With no stake, emissions pause. Each doubling of the highest economic supply halves the daily rate. A halving discards excess issuance in the second that crosses the threshold. The farm records the high before reconciling external burns, so a burn cannot undo a tier. At a constant 1% share, a full day in the first tier earns about 52 tokens.

Depositors choose a fee from 0 to 500 basis points, payable only to the fixed fee recipient. The web integration uses 5%. Before enabling that fee, verify the recipient has enough SOL for rent exemption. Otherwise small deposits can fail.

A withdrawal closes the earning position and collects principal and whole earned token units together. Deposit again to resume earning.

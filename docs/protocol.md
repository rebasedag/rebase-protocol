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

Settlement is permissionless after 120 seconds. Each call accounts for up to 300 seconds of eligible exposure and requires a feed no more than 90 seconds old. The rate can change during the window. The [router](../programs/treasury/README.md) applies the full calculated amount or skips the interval. The spot checks below leave the rates unchanged.

**Example.** With economic supply of 100,000 and a steady 30% drawdown, the burn rate is 3% per six hours. A 120-second interval at that rate calls for about 16.67 tokens. Each new interval uses the updated supply and price history.

## Liquidity and repricing

The [handover](../programs/treasury/src/bootstrap.rs) expects 100,000 initial tokens. Contributors receive 10,000 and the pool receives 90,000. The launch allocates 95% of accepted SOL to the pool and 5% to the launch fee, subject to integer rounding. The router’s `mint` PDA receives mint authority and the original position NFT. It keeps 1% of inherited liquidity in that position, rounded down, and puts the remaining liquidity into a working position controlled by its `lp` PDA, subject to rounding. Both positions are unlocked.

**Opening price.** For 100 SOL accepted, contributors pay 0.01 SOL per token on average. The pool opens with 95 SOL and 90,000 tokens, or about 0.001056 SOL per token. That is **89.44% below** the contribution price before trades, fees on swaps or slippage. The ratio is the same for other raise sizes apart from rounding. The 10/90 split applies only at settlement. Trades and rebases change pool inventory afterward.

[Tag 2](../keeper/README.md#damm-v2-instructions) requires 21 accounts. Pass the observer’s read-only `observations` PDA (303 bytes, `DAMMOBS1`) immediately before writable `farm`. Its latest sample timestamp must match the publication time. Missing or invalid history fails the transaction.

- **Mint only.** The median can still signal a mint after a sell-off. Skip the entire mint if current pool spot and the two latest raw samples are **all at or below 90% of the filtered running high**. Use the head and the left endpoint of the most recent complete interval. A single low reading is insufficient. The router cannot turn that mint into a burn.
- The router skips a burn if either inventory check would leave less than 0.1% of pre-burn economic supply in the working position. Ordinary trades can still take inventory below that level.
- If withdrawable working SOL and tracked SOL dust round down to zero, the router skips adjustments except at the token-only endpoint.
- **Mint or burn.** Before moving liquidity or changing supply, the router computes the spot price at the solved post-swap root. Skip the entire rebase if that price, rounded down in lamports per whole X, falls outside `1..=u64::MAX` in the pool’s token order.

A skip records the current chain time and processed high. It preserves liquidity, SPL supply, dust and treasury carry. There is no catch-up. A failed transaction leaves the clock unchanged.

On execution, withdrawal, the full adjustment, any corrective swap and redeposit are atomic. Spot can still move sharply. Other trades can put spot outside the observer’s range. A stale feed blocks rebases and treasury swaps. A gap over 90 seconds requires a new full window.

## Treasury

Ten percent of each gross rebase mint accrues to the treasury. Fractional tenths of a base unit carry across mints. The remaining 90% goes to working liquidity.

Sales require a filtered price strictly above 95% of the running high. At or below 80% of that high, buybacks can spend accounted sale proceeds and burn the measured purchase. Each action has its own 15-minute cooldown. Neither uses farm deposits.

Both actions try the full eligible input within the depth limit, then search smaller inputs if the quote fails. Net output must reach 99% of the filtered quote and stay within 1% of active output inventory. Integer rounding can hide valid amounts, including whole-token sales. If no probe passes, the trade fails without consuming its cooldown.

The first successful buy sets a six-hour budget split into 24 quarter-hour turns. A smaller buy consumes its turn and charges only the actual spend. Later shares stay fixed. Missed turns never stack, and unused proceeds remain booked for the next budget.

## Farming

The [farm](../programs/farm/src/stream.rs) starts at 5,200 tokens per day, shared by net SOL stake and time. With no stake, emissions pause. Each doubling of the highest economic supply halves the daily rate. A halving discards excess issuance in the second that crosses the threshold. The farm records the high before reconciling external burns, so a burn cannot undo a tier. At a constant 1% share, a full day in the first tier earns about 52 tokens.

Depositors choose a fee from 0 to 500 basis points, payable only to the fixed fee recipient. The web integration uses 5%. Before enabling that fee, verify the recipient has enough SOL for rent exemption. Otherwise small deposits can fail.

A withdrawal closes the earning position and collects principal and whole earned token units together. Deposit again to resume earning.

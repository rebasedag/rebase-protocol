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

## Launch and handover

The [public bindings](../config/README.md) select one router, observer, mint and DAMM v2 pool. The [keeper](../keeper/README.md#lean-launch-and-custody) and [handover helper](../programs/handover.py) support the following Lean SOL launchers. A launcher ID identifies software. Only a separately verified sale account identifies a launch.

| Launcher | Opening | Fill policy |
| --- | --- | --- |
| Split | Scheduled with notice | Pro rata or first come until the cap |
| Instant | Immediate or scheduled | Pro rata or first come until the cap |

Lean controls timing, caps, allocation, contributions, refunds, claims and distribution of proceeds. In an immediate Instant announcement, a zero start means the sale opens at execution and the second time field is a duration. The [offline review](../programs/handover.py) checks the final SPL mint authority transfer and adjacent announcement against the router, mint, payload hash and destinations. It reports differences from optional expected terms for review. It cannot authenticate an export or approve earlier instructions.

**Original position.** After validating the venue, [`original_nft`](../programs/treasury/src/damm.rs#L384) derives a PDA from `[b"auth", sale.key]` under the sale account’s owner. It must equal the pool creator at bytes `648..680`. The non-executable, 744-byte `LLAUNCH1` record must be finalized (byte 11 equals 2) and name the bound mint and pool. Bytes `712..744` identify the original position NFT. Both [adoption](../programs/treasury/src/damm.rs#L403) and [fee collection](../programs/treasury/src/lp_fees.rs) check that mint against the DAMM position and the issuer’s Token-2022 associated account.

The router pins no launcher ID or sale economics. It does not require a particular fill mode, token split, SOL share or match between the announcement’s fee settings and live fees. The keeper additionally pins the launcher executable and checks the recorded router digest and handover destinations. The former router’s pro rata, two-allocation and 95% pool-share checks do not apply here.

**Activation.** Tag 6 prepares empty custody. Tag 3 requires mint authority and the unlocked original NFT at the router’s `mint` PDA. Physical supply must be between 1 and 100,000,000,000 base units inclusive (at most 100,000 reBase), allowing prior holder burns. The router retains `floor(inherited liquidity / 100)` in the original position and redeposits the supported remainder into a working position held by its `lp` PDA. It records rounding dust, activates the farm once and starts the settlement clock. The handover itself issues no tokens.

### Trading fees

The [shared decoder](../programs/observation/src/venue_fees.rs) reads the authenticated pool. A linear schedule subtracts one reduction per elapsed period, stopping at the final period. DAMM adds the variable component using the stored volatility accumulator. For a 50% starting fee falling to 2% over eight minutes, the base decreases by six percentage points a minute. A fixed fee has zero periods.

When Lean selects SOL only, wSOL must be token B. Buys pay fees on input. Sales pay fees on output. In both-token mode the fee always applies to output. The pool charges its fee before splitting revenue between the venue and LPs.

Anyone can [request payment](../programs/lp_fees.py) of both protocol positions' LP fees to `Ei5R9iiaRryKPpGzXt4ZJUjZq6Bc6WfyPEG64nya4KLZ`. This address has no authority over either LP. The deposit fee and the treasury’s share of issuance remain separate.

## Liquidity and repricing

[Tag 2](../keeper/README.md#damm-v2-instructions) requires 21 accounts. Pass the observer’s read-only `observations` PDA (303 bytes, `DAMMOBS1`) immediately before writable `farm`. Its latest sample timestamp must match the publication time. Missing or invalid history fails the transaction.

- **Mint only.** The median can still signal a mint after a sell-off. Skip the entire mint if current pool spot and the two latest raw samples are **all at or below 90% of the filtered running high**. Use the head and the left endpoint of the most recent complete interval. A single low reading is insufficient. The router cannot turn that mint into a burn.
- The router skips a burn if either inventory check would leave less than 0.1% of pre-burn economic supply in the working position. Ordinary trades can still take inventory below that level.
- If withdrawable working SOL and tracked SOL dust round down to zero, the router skips adjustments except at the token-only endpoint.
- **Mint or burn.** Before moving liquidity or changing supply, the router computes the spot price at the solved post-swap root. Skip the entire rebase if that price, rounded down in lamports per whole X, falls outside `1..=u64::MAX` in the pool’s token order.

A skip records the current chain time and processed high. It preserves liquidity, SPL supply, dust and treasury carry. There is no catch-up. A failed transaction leaves the clock unchanged.

On execution, withdrawal, the full adjustment, any corrective swap and redeposit are atomic. Spot can still move sharply. Other trades can put spot outside the observer’s range. A stale feed blocks rebases and treasury swaps. A gap over 90 seconds requires a new full window.

## Treasury

Later rebase mints follow a separate rule. Ten percent of each gross rebase mint accrues to the treasury. Fractional tenths of a base unit carry across mints. The remaining 90% goes to working liquidity.

Sales require a filtered price strictly above 95% of the running high. At or below 80% of that high, buybacks can spend accounted sale proceeds and burn the measured purchase. Each action has its own 15-minute cooldown. Neither uses farm deposits.

Both actions try the full eligible input within the depth limit, then search smaller inputs if the quote fails. Net output must reach 99% of the fee-adjusted filtered quote and stay within 1% of active output inventory. Integer rounding can hide valid amounts, including whole-token sales. If no probe passes, the trade fails without consuming its cooldown.

The first successful buy sets a six-hour budget split into 24 quarter-hour turns. A smaller buy consumes its turn and charges only the actual spend. Later shares stay fixed. Missed turns never stack, and unused proceeds remain booked for the next budget.

## Farming

The [farm](../programs/farm/src/stream.rs) starts at 5,200 tokens per day, shared by net SOL stake and time. With no stake, emissions pause. Each doubling of the highest economic supply halves the daily rate. A halving discards excess issuance in the second that crosses the threshold. The farm records the high before reconciling external burns, so a burn cannot undo a tier. At a constant 1% share, a full day in the first tier earns about 52 tokens.

Depositors choose a fee from 0 to 500 basis points, payable only to the fixed fee recipient. The web integration uses 5%. Before enabling that fee, verify the recipient has enough SOL for rent exemption. Otherwise small deposits can fail.

A withdrawal closes the earning position and collects principal and whole earned token units together. Deposit again to resume earning.

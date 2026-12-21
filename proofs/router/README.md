# reBase router settlement and treasury accounting

> **Superseded release.** This receipt belongs to the [previous program pair](../../config/superseded/dbff8e7/README.md#historical-lean-model-proofs). It does not cover the [replacement build](../../config/build.json).

[Accepted Lean model proof](https://leanclient.app/proofs/bf153d2d63757a933aaa00c32fe82acfce4193d06bfe41bb75c6d1288e50bdca) · [Source revision](https://github.com/rebasedag/rebase-protocol/tree/c02745ef64a1030e026459c6c11d026976f3283a/proofs/router)

`Solution.target` proves the eight properties in `Bounty.Target` for a natural-number model of the DAMM v2 router using Lean 4.36.0 and Std. This revision covers the current fee in the treasury quote and minimum.

The [prior signed receipt](https://leanclient.app/proofs/2d6ce2c972956797a5b5beb47da6990fdceecbf8d9eb1888274a41d9e1458fc7) covers the earlier seven-property model with a fixed 0.30% output fee and a minimum based on the gross filtered quote. Its statement SHA-256 is `fddfa11bce1260934fe5b7e7296d802d770346c88b6813de3744d7093a13c2ef`. The [archived sources](https://github.com/rebasedag/rebase-protocol/tree/fce23f5125724722886595f4cf98d7917b827567/proofs/router) reference rebase-protocol commit `642a6f068af41d5c1de9b2c8954f464806707e62` under `programs/treasury/src/`.

X amounts are six-decimal base units. SOL amounts are lamports of wSOL. Prices are lamports per whole X. The pool root is Q64.64. In reverse order wSOL is token A. Economic supply sizes the rebase and sets both inventory floors. Physical supply tracks issuance and burns.

## Settlement (tag 2)

- `SpotLaw` maps to `price_guard.rs` functions `spot` and `readable`. It derives the two integer price formulas, including the retained remainder in reverse order, and characterizes a readable root by product inequalities for a positive u64 price inside the pool range.
- `DecisionLaw` maps to `live.rs` function `integrate`, `price_guard.rs` functions `check_samples` and `conflict`, and `damm.rs` functions `permissible` and `tick`. The final exposure gives one floor after multiplication by economic supply. A positive mint takes the stale branch exactly when current spot and **both** latest raw spots are each at most 90% of the filtered running high. The raw values are the history head and the preceding interval's left endpoint. They can veto issuance without changing its size.
- The same law characterizes when the model proceeds with the full adjustment. It requires nonzero size, usable SOL including tracked dust or the X-only endpoint, and a readable projected root. A burn ignores the mint veto. Working X less the burn and independently rounded post-deposit X must each cover 0.1% of pre-burn economic supply. Equality passes. Dust does not count toward either floor.
- `TickLaw` maps to `RateState::commit` and `tick`. Committed skips advance time and high while preserving every other modeled field. The next eligible interval starts no earlier than that commit, waits at least 120 seconds and counts at most 300 seconds. Execution records the solved dust, applies the full amount and allocates one tenth of issuance to pending treasury X with base-ten carry.

## Treasury (tags 0 and 1)

- `ScheduleLaw` maps to the buy branch of `lib.rs::process`. The first k slices sum to `k * (cap / 24) + min(k, cap % 24)` with integer division. All 24 scheduled slices sum to the budget. Execution can spend less.
- `MinimumLaw` maps to `Venue::ratio`, `Venue::at_least` and `Venue::minimum` in `damm.rs`. For positive filtered price `P`, full input `a`, fee numerator `F` and `D = 1,000,000,000`, the exact filtered quote is `a × P / 1,000,000` for sales and `a × 1,000,000 / P` for buys. Both directions use `ceil(99 × filtered_quote × (D − F) / (100 × D))`. A single division rounds up only when the full product has a remainder. The proof shows that meeting this minimum is equivalent to the exact cross-multiplied inequality, including equality.
- `SearchLaw` maps to `Venue::trade_amount`, `curve.rs` functions `depth` and `swap_output`, and `router.rs` function `depth_limits`. The curve uses `floor(amount × (D − F) / D)` on B input in OnlyB mode and on output otherwise. OnlyB requires wSOL as token B. The search tries the capped input, then bisects with 64 steps for a u64 interval. A positive selection meets the minimum and the 1% inventory cap. Below the limit the next integer fails. No monotonicity is assumed. A larger passing amount may exist even when the search returns zero.
- `TradeLaw` maps to `lib.rs::process` and `router.rs::elapsed`. A zero result preserves the entire state. Successful trades check measured output independently of the quote and exclude a second trade on the same side for 900 seconds. Sales require price strictly above 95% of high. Buys require price at or below 80%, roll the window on an empty or expired budget, debit only the selected spend, consume the turn once, retain unspent proceeds and burn the measured X.
- `HistoryLaw` composes ticks and trades in any finite order without intervening external balance changes. It accounts for physical supply, LP burns, buyback burns, pending X including carry and sold X, and proceeds net of buy spend. Starting with funded accounts and carry below ten, each account remains funded and the excess above each booked balance stays constant.

## Assumptions and limits

`Trade.feeNumerator` and `Trade.onlyB` represent the decoded pool fee and collection mode for one trade. The same fee applies to all search probes and the independent measured-output check. The model checks the V1 ceiling of 990,000,000 and the OnlyB mint order. It assumes the router has already validated the pool and computed the current scheduled and dynamic fee. It does not prove the decoder, activation timing or volatility calculation.

Inputs represent decoded, authenticated observations, accepted timestamps and highs, reconciled supply, the final integrated exposure and direction, and valid pool and ledger data. The solver supplies the projected root and liquidity when reached. Successful effects assume the checked arithmetic, measured token and vault deltas, mint and burn operations, and dust readings required by Rust. The model uses exact wide products and integer division. It omits general machine-width and serialization checks.

A committed tick includes a successful skip. A rejected trade is modeled as an unchanged state. This assumes atomic execution. The result does not establish feed validation, exposure accumulation, LP solver correctness, CPI behavior, account identity, rollback, deployment or correspondence between Lean, Rust and an executable. Farm accounting and launch handover are outside scope.

## Local check

Run in this directory with Lean 4.36.0 on PATH. The replay compiles the model, sanity checks, examples and solution in a temporary directory and checks axiom dependencies.

```sh
python3 -B ../replay.py "$(lean --print-prefix)/bin/lean" router
```

## Prior release scope

The deployment associated with the prior receipt included flexible launch allocations. Its settlement and rate rules were unchanged from the cited revision. The allocation check is covered by a separate farm and handover model.

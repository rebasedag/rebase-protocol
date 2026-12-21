# reBase router settlement and treasury accounting

`Bounty.Target` is a conjunction of seven properties of a natural-number model of the integrated DAMM v2 router. `Solution.target` proves it using Lean 4.36.0 and Std. The source reference is rebase-protocol commit `642a6f068af41d5c1de9b2c8954f464806707e62`, under `programs/treasury/src/`.

X amounts are six-decimal base units. SOL amounts are lamports of wSOL. Prices are lamports per whole X. The pool root is Q64.64. In reverse order wSOL is token A. Economic supply sizes the rebase and sets both inventory floors. Physical supply tracks issuance and burns.

## Settlement (tag 2)

- `SpotLaw` maps to `price_guard.rs` functions `spot` and `readable`. It derives the two integer price formulas, including the retained remainder in reverse order, and characterizes a readable root by product inequalities for a positive u64 price inside the pool range.
- `DecisionLaw` maps to `live.rs` function `integrate`, `price_guard.rs` functions `check_samples` and `conflict`, and `damm.rs` functions `permissible` and `tick`. The final exposure gives one floor after multiplication by economic supply. A positive mint takes the stale branch exactly when current spot and **both** latest raw spots are each at most 90% of the filtered running high. The raw values are the history head and the preceding interval's left endpoint. They can veto issuance without changing its size.
- The same law characterizes when the model proceeds with the full adjustment. It requires nonzero size, usable SOL including tracked dust or the X-only endpoint, and a readable projected root. A burn ignores the mint veto. Working X less the burn and independently rounded post-deposit X must each cover 0.1% of pre-burn economic supply. Equality passes. Dust does not count toward either floor.
- `TickLaw` maps to `RateState::commit` and `tick`. Committed skips advance time and high while preserving every other modeled field. The next eligible interval starts no earlier than that commit, waits at least 120 seconds and counts at most 300 seconds. Execution records the solved dust, applies the full amount and allocates one tenth of issuance to pending treasury X with base-ten carry.

## Treasury (tags 0 and 1)

- `ScheduleLaw` maps to the buy branch of `lib.rs::process`. The first k slices sum to `k * (cap / 24) + min(k, cap % 24)` with integer division. All 24 scheduled slices sum to the budget. Execution can spend less.
- `SearchLaw` maps to `damm.rs` function `Venue::trade_amount`, `curve.rs` functions `depth` and `swap_output`, `router.rs` function `depth_limits` and `lib.rs` function `min_receive`. Both directions try the capped input, then bisect with 64 steps for a u64 interval. A positive selection passes the quote checks, including the 99% price minimum and 1% output cap. Below the limit the next integer fails. No monotonicity is assumed. A larger passing amount may exist even when the search returns zero.
- `TradeLaw` maps to `lib.rs::process` and `router.rs::elapsed`. A zero result preserves the entire state. Successful trades check measured output independently of the quote and exclude a second trade on the same side for 900 seconds. Sales require price strictly above 95% of high. Buys require price at or below 80%, roll the window on an empty or expired budget, debit only the selected spend, consume the turn once, retain unspent proceeds and burn the measured X.
- `HistoryLaw` composes ticks and trades in any finite order without intervening external balance changes. It accounts for physical supply, LP burns, buyback burns, pending X including carry and sold X, and proceeds net of buy spend. Starting with funded accounts and carry below ten, each account remains funded and the excess above each booked balance stays constant.

## Assumptions and limits

Inputs represent decoded, authenticated observations, accepted timestamps and highs, reconciled supply, the final integrated exposure and direction, and valid pool and ledger data. The solver supplies the projected root and liquidity when reached. Successful effects assume the checked arithmetic, measured token and vault deltas, mint and burn operations, and dust readings required by Rust. The model uses exact wide products and integer division. It omits general machine-width and serialization checks.

A committed tick includes a successful skip. A rejected trade is modeled as an unchanged state. This assumes atomic execution. The result does not establish feed validation, exposure accumulation, LP solver correctness, CPI behavior, account identity, rollback, deployment or correspondence between Lean, Rust and an executable. Farm accounting and launch handover are outside scope.

## Local check

Run in this directory with Lean 4.36.0 on PATH.

```sh
lean -DwarningAsError=true -o Bounty.olean Bounty.lean
LEAN_PATH=. lean -DwarningAsError=true Solution.lean
```

## Release scope

The deployment includes flexible launch allocations. The settlement and rate rules described above remain unchanged from the cited revision. The allocation check is covered by a separate farm and handover model.

# reBase router rates and elapsed exposure

`Solution.target` proves `Bounty.Target` with Lean 4.36.0 and Std. The result concerns the gross amount requested by the rate calculation, before the treasury split and any execution checks.

## Claims

For filtered price P, running all-time high H and confirmed mint reference R, the first applicable row determines the rate.

| Condition | Direction | Rate before rounding |
| --- | --- | --- |
| P at or below 90% of H | Burn | One tenth of the full drop (H - P) / H per 6 hours |
| P above R | Mint | One tenth of the gain (P - R) / R per 3 hours |
| P from 95% through 100% of R | Mint | 0.1% per 6 hours |
| Otherwise | Idle | Zero |

- `rateLaw` includes both band endpoints and gives the burn threshold priority even when P exceeds R. For each proportional rate, the router floors the price fraction scaled by 10^12 before multiplying by seconds. The proof gives the exact single-segment amount and bounds it by the unrounded amount. The band yields exactly `floor(seconds * supply / (1000 * 21600))`.
- `runLaw` identifies exposure with the sum of rate times seconds over the latest uninterrupted run of one direction. Band and gain segments accumulate together. A reversal or pause clears earlier exposure, even if the newest retained row has zero duration.
- `tickLaw` proves that covered time is the minimum of 300 seconds, time since the last tick and time since the oldest retained sample. For exposure E and divisor D, the quotient/remainder computation equals `floor(E * supply / D)`, with exact lower and strict upper rounding inequalities. A pause yields zero. A burn requests at most 1/720 of supply. Exposure is below 2^113, and the remainder product and gross amount are below 2^128.

## Rust mapping

Public source revision `642a6f068af41d5c1de9b2c8954f464806707e62`, `programs/treasury/src/live.rs`, DAMM v2 path.

| Lean | Rust in `RateState::integrate` |
| --- | --- |
| `Sample`, `startTime`, `clip` | Decoded rows, `start`, skip when `end <= start`, then `end - max(at, start)`. Each row ends at the next timestamp or the clock for the newest row. |
| `Segment.side`, `Segment.rate` | Selection of `CONTRACT`, `EXPAND` or `PAUSE` and the multiplier for that row. The band uses `SCALE / 200` with the mint divisor. |
| `step`, `integrate` | Reset on a side change, then add exposure. Lists store newest first and recursion processes oldest first. |
| `divisor`, `units`, `gross` | Select the burn or mint time basis and compute `units` before conversion to u64. |

## Scope and assumptions

Inputs are natural numbers in common price units, whole seconds and token base units. The segment theorem assumes positive H and R. The run theorem holds for arbitrary segment lists. The tick theorem assumes u64-bounded supply and prices, positive H and R, and timestamps in newest-first order no later than the clock. It allows shorter histories, with zero coverage for an empty list. Timestamp subtraction saturates at zero.

Applying the model assumes decoded and accepted observations, a reconciled supply and a tick admitted by the router. Feed validation, reference publication, the 120-second eligibility check, final u64 conversion, treasury accounting, execution guards and balance changes are outside the claim. The proof establishes the arithmetic model only. It does not verify Rust compilation or deployed bytecode.

## Release scope

The deployment includes flexible launch allocations. The settlement and rate rules described above remain unchanged from the cited revision. The allocation check is covered by a separate farm and handover model.

# reBase observer price publication, all-time highs and 15% confirmation

> **Superseded release.** This receipt belongs to the [previous program pair](../../config/superseded/dbff8e7/README.md#historical-lean-model-proofs). It does not cover the [replacement build](../../config/build.json).

[Accepted Lean model proof](https://leanclient.app/proofs/6dda65e7af11f17ecc4a7d5c77422d16bad445d09c58ff5ab015e2c56c1f4635) · [Source revision](https://github.com/rebasedag/rebase-protocol/tree/c02745ef64a1030e026459c6c11d026976f3283a/proofs/observer)

This Lean 4.36.0 statement models the reBase mainnet observer
`3afQXVZFfYapdw8wvbC8ueHZJFJZnJEf9md6jFhmM8cs` at public source revision
`c02745ef64a1030e026459c6c11d026976f3283a`. The source paths below are
relative to `programs/observation/src/`. The mainnet feature selects
`damm-v2` and `live-rate`.

`Bounty.lean` defines the model and the closed proposition `Bounty.Target`.
`Solution.lean` proves it as `Solution.target`. Both use only Lean and Std.

## What the proposition establishes

- **PriceMath** maps to `damm.rs` functions `spot`, `reciprocal_spot` and
  `checked_price`. For a Q64.64 root s, the X-first result is
  floor(s² × 10⁶ / 2¹²⁸). With wSOL first it is floor(2¹²⁸ × 10⁶ / s²).
  Both give lamports per whole X. The proof bounds the split-square and
  quotient intermediates and characterizes exactly which roots and results
  pass the range and positive u64 checks. The arithmetic proofs adapt
  `web/public/verification/Phase3.lean`.
- **FilterMath** maps to `filter.rs` function `append`. From newest to oldest,
  retain whole intervals until the first crossing of 900 seconds, or keep
  all available intervals if short. Each lasts 30–90 seconds. A complete
  window contains 10–30 intervals and spans 900–989 seconds. The insertion
  sort preserves the observations. For every price q, the selected median
  is at most q exactly when prices at or below q account for at least half
  the retained seconds. An exact tie therefore selects the lower price.
- **PublicationLaw** maps to the feed write in `filter.rs` and `reference`,
  `publish` and the decoded row conditions of `validate` in `live_rate.rs`.
  The first price sets the prior high, all-time high (ATH) and reference.
  Later prices update the ATH by maximum. A price at or below 85% of the
  prior ATH confirms that ATH, including equality. A strict reference
  increase also requires the old reference to be below that ATH. A new
  high alone leaves the reference unchanged. The proof covers the u128
  comparison products, positive bounded values, row continuity, the
  oldest row's reset condition and retention of up to 11 older snapshots.
- **StepLaw** maps to `filter.rs` functions `anchor`, `observe` and the
  decoded window conditions of `validate_window`, with `Head::mean` in
  `damm.rs`. Initialization gives a valid state. Validity is preserved.
  Under 30 seconds the state is unchanged. Over 90 seconds the observer
  reanchors and preserves the feed. At 30–90 seconds it credits the
  previous spot. Changing the incoming spot cannot change this step's
  buckets or feed. Publication occurs exactly on such an interval when
  at least 900 seconds have elapsed since the anchor. The first complete
  window after warm-up writes a single snapshot.
- **ThresholdLaw** connects the two feed decisions to the retained
  intervals at each publication. A new ATH requires and follows from
  strictly more than half the seconds above the prior ATH. For a
  nonempty prior feed, at least half the seconds at or below
  floor(85 × prior ATH / 100) set the reference to the prior ATH.
  Otherwise it stays unchanged.
- **TraceLaw** composes these updates for any finite sequence of accepted
  observations. The feed timestamp and reference never decrease. The
  final ATH is the maximum of the initial ATH and all published medians.
  Replaying just these publications with the independent percentage rule
  reproduces the final ATH and reference, including across gaps and
  snapshot evictions.

## Assumptions and limits

The model uses natural numbers. Shifts and masks use division and remainder
by powers of two. Disjoint quotient digits are joined by addition. The
price conversion theorem is separate from the transition theorem, which
accepts any positive u64 spot. Times are positive u64 seconds, nondecreasing
relative to the saved head. In the DAMM path the source time equals the
clock at each save. Initialization and valid decoded starting states are
covered. For an arbitrary initial state, its ATH and reference summarize
the unknown earlier history.

The lists stand for the counted intervals and nonzero snapshots, newest
first. An empty feed represents the all-zero feed. The header agrees with
the newest row by construction. The window proof derives the 30-slot bound
before storage. The scan's fallback value is excluded by the positive
weight theorem. The model assumes successful account checks and decoding,
the pinned pool and token order, correct clock and spot inputs, and faithful
integer operations within the stated bounds.

This is a functional proof of the model. It does not establish Rust or SBF
correspondence, account or byte layout validation, behavior on rejected
instructions, market accuracy, downstream minting or economic outcomes.

## Local check

Run in this directory with Lean 4.36.0. The object file is a local build
product.

```sh
lean -DwarningAsError=true -o Bounty.olean Bounty.lean
LEAN_PATH=. lean -DwarningAsError=true Solution.lean
```

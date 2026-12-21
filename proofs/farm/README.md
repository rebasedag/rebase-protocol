# reBase flexible launch allocations, LP handover and farm withdrawals

> **Superseded release.** This receipt belongs to the [previous program pair](../../config/superseded/dbff8e7/README.md#historical-lean-model-proofs). It does not cover the [replacement build](../../config/build.json). The replacement authenticates the original LP through the pool creator. The allocation and sale checks below describe the previous router.

[Accepted Lean model proof](https://leanclient.app/proofs/54213d851d0f1af9c178c24c033fb54014feb36127a1b575e6920dc7ccc357fb) · [Source revision](https://github.com/rebasedag/rebase-protocol/tree/c02745ef64a1030e026459c6c11d026976f3283a/proofs/farm)

This model covers the flexible launch allocation check, handover and farm withdrawals. Bounty.lean defines the closed proposition
`Bounty.Target`. Solution.lean proves it as `Solution.target`.
X uses six decimal places. SOL amounts are lamports.

## What the proof covers

- `Allocation` maps to the numeric terms in `programs/treasury/src/damm.rs`
  (`valid_allocations` and `sale_nft`). The proof shows that the checked u64
  sum accepts exactly two positive amounts totaling the genesis supply.
  With valid SOL terms and zero team and protocol rows, it admits every split
  where buyers receive 1 through 99,999,999,999 raw units and LP receives
  the rest of 100,000,000,000 units (100,000 X). Both rows are positive.
  The buyer and LP amounts come from offsets 224 and 232. The 9,500 bps
  field fixes the pool offer at 95% of accepted SOL, rounded down.
  For the modeled upstream distribution,
  each receipt gets a floored share of X and excess SOL using total raised
  as denominator. A subset within the raise cannot exceed either budget.
  After all receipts, each residual is smaller than the receipt count in
  base units. The SOL identity includes the possible one-lamport remainder.
- `Handover` maps to `adopt` in that file and `inventory`, `x_liq`, `y_liq`
  and `supported` in `programs/treasury/src/curve.rs`. The original position
  retains floor(L / 100) units of inherited liquidity. The withdrawal is
  ceil(99 L / 100). At the same Q64.64 root, the computed capacity is the
  largest u128 liquidity affordable from both rounded withdrawal amounts.
  It cannot exceed the withdrawal. The proof covers both endpoints,
  outside liquidity, saturated limits and dust on each pool leg. Capacity
  can be zero in the model. Rust requires a positive result for adoption.
- `Accrual` and `ProRata` model `Stream::advance`, `advance_position` and
  `Position::settle` in `programs/farm/src/stream.rs`. Every valid clock
  state and elapsed time admits a finite emission calculation. It respects
  supply and issuance limits, pays nothing during idle time and consumes
  the first whole second reaching each crossing. The index updates once
  for the total emitted. Each balance earns its share of the index change.
- `Deposit`, `Reconciliation` and `Withdrawal` map to `split`, `observe_mint`
  and `Stream::exit`. A top-up earns only from its checkpoint forward.
  Observing unchanged mint supply twice deducts a burn once. Full exit
  returns the position's net principal, pays whole X base units and retains
  fractional credit. The last exit clears the time remainder. Payout moves
  units from debt into circulating supply without increasing economic supply.
- `History` connects activation in `programs/treasury/src/damm.rs` (tag 3)
  to `activate`, `reconcile` and `process` in `programs/farm/src/fixture.rs`.
  Router tags 10 and 11 in `programs/treasury/src/lib.rs` select farm deposit
  and full withdrawal. `Reach` permits any finite sequence of the modeled
  actions, with any position selected by reordering the list.

## Accounting and assumptions

For every reachable state, outstanding stake plus returned principal and
fees equals gross deposits. At scale 10^18, claimed rewards plus all
positions' settled and pending credits plus accumulated index rounding
equal cumulative issuance. Economic supply plus observed burns equals
genesis plus issuance. `Totals` tracks these historical sums for the proof.
The on-chain program does not store this extra record.

Inputs represent authenticated, distinct accounts, a finalized sale,
unique receipts and a complete list of farm positions. The receipt and
SOL offer formulas model launch terms external to the router. The LP token
row is an allocation, independent of live pool balances. Pool legs use
DAMM's A/B order, exact wide arithmetic, floor credits and ceiling debits.
Assume representable token amounts, successful transfers and minting,
and the measured physical supply. Farm elapsed seconds are supplied after
clock handling. Time advancement and the following position action are
separate steps. The history excludes market supply changes.

The results concern natural-number models. They exclude account decoding,
custody and authorization, CPI execution, rent, rollback, machine arithmetic
beyond the explicit bounds, swaps, rebases, and correspondence to Rust or
deployed bytecode.

## Boundary checks

`Bounty/Sanity.lean` checks both one-unit extremes, the previous 10/90
split and an interior split with fractional X. It rejects a zero row, a
one-unit shortfall or surplus, a sum that would wrap to the genesis supply,
nonzero team or protocol rows and a changed SOL rate. It also checks a
reachable farm deposit and a day of emissions,
then shows that dropping one decimal place breaks the index identity.

## Local check

Run in this directory with Lean 4.36.0 and Std.

```sh
lean -DwarningAsError=true -o Bounty.olean Bounty.lean
LEAN_PATH=. lean -DwarningAsError=true Solution.lean
LEAN_PATH=. lean -DwarningAsError=true Bounty/Sanity.lean
```

# reBase original LP selection, farm accounting and withdrawals

Lean 4.36 model for frozen mainnet program `3KJ6NJxvb9oWT5xQ4XnNhnYfXVZ6QiMqztf1KV3nxfZN`. [Rust release](https://github.com/rebasedag/rebase-protocol/tree/323b66a877754f4ef07bc56340f92bf0aa044d6f/programs). The attached 231,864-byte executable has SHA-256 `b1f1d4a73818cefc3f3e37883ce57bebaf3a663b507b8603230fb86083da5a48`. The executable identifies the deployment. The proof covers the mathematical properties below under the stated assumptions. Equivalence to the executable remains unproved.

The model covers the mainnet router's original position checks and farm accounting. Token amounts use six decimal places. SOL amounts use lamports.

## What the proof covers

- `Binding` models the decoded fields used by `original_nft`, `adopt` and `verify_position` in `programs/treasury/src/damm.rs`. It characterizes which mint the modeled checks select. The launch receipt must have the expected format, finalized status, token, pair and derived creator. The position and token account must agree on the receipt's NFT mint, with one token held by the issuer, initialized and free of delegate and close authority. Every choice of sale terms leaves the selection unchanged when these fields stay fixed. The model rejects a nonfresh farm. Two successful selections for the same position agree on the mint.
- `Handover` maps to `adopt` in the same file and `inventory`, `x_liq`, `y_liq`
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

The model assumes correctly decoded accounts, authentic address derivations, a validated pool, correct account layouts, an accurate freshness flag and a complete list of positions. It abstracts public keys as labels and unrelated launch fields as a list. It makes no claim about sale terms, proceeds, address derivation itself or the full set of acceptance checks. Pool legs use
DAMM's A/B order, exact wide arithmetic, floor credits and ceiling debits.
Assume representable token amounts, successful transfers and minting,
and the measured physical supply. Farm elapsed seconds are supplied after
clock handling. Time advancement and the following position action are
separate steps. The history excludes market supply changes.

The results concern natural-number models. They exclude account decoding,
runtime authorization, CPI execution, rent, rollback, machine arithmetic
beyond the explicit bounds, swaps, rebases, and correspondence to Rust or
deployed bytecode.

## Boundary checks

The examples cover two different sale allocations, mismatched creator, token, pool, mint and owner, incomplete finalization, delegation, close authority, repeat adoption, and one day of accrual. A deliberately mis-scaled index fails the accounting identity.

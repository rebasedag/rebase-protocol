# reBase LP farming · Fee accounting and withdrawal authorization

This Lean 4.36 model describes the settlement rules for the separate reBase / wSOL community pool on Meteora DAMM v2. The [Solana program](https://explorer.solana.com/address/H5vY6NAKZkAqwdyFPXZB5VGkYJEwHBw5DymQn6QYcnjQ) had upgrade authority at submission. The reviewed sBPF v3 image has SHA-256 `f26e1b6e8ed86a1fbea5abbedeef1350136d706fe5dc6ec19fc85f501e8851d6`. [Public source and replay](https://github.com/rebasedag/rebase-protocol/tree/main/programs/community-lp).

## Scope of the proof

Each position earns from its active liquidity and the growth of the net LP fee index. The position records the latest checkpoint and any unpaid whole lamports. A change in size settles the old liquidity first. New liquidity receives no historical fees. Full withdrawal preserves outstanding fees without requiring a claim first.

The claim model pays only the provider and only when the amount is positive. At least 300 seconds must elapse after opening or the last positive claim. Changing size requires the owner, and an alternate payout account requires the owner's signature and ownership of the token accounts. The full-exit property concerns the model's authorization and accounting.

For any modeled history starting empty, total claims paid plus whole lamports still owed cannot exceed cumulative net LP fees. The arithmetic includes wrapped 256-bit index subtraction, Q128 rounding down, and u64 saturation. The single-interval distribution bound and cumulative bound permit rounding dust.

## Assumptions

Solana authenticates signers and account ownership and transactions execute atomically. The venue supplies the specified fee index increments and sufficient total active liquidity including external providers. Payment execution assumes valid funded accounts. This proof does not establish compiled-code equivalence, runtime or CPI behavior, unconditional withdrawal availability, principal valuation, or protection against changes to either program.

## Reproduce

Using Lean 4.36.0 in this directory, compile Bounty.lean with `lean -o Bounty.olean Bounty.lean`, then run `LEAN_PATH=. lean Bounty/Sanity.lean` and `LEAN_PATH=. lean Solution.lean`. The complete statement is Bounty.Target and the proof is Solution.target.

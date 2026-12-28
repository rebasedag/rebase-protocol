# Mainnet model proofs

## Stake reBase for SOL

[Accounting model](../programs/revenue-stake/proofs/Revenue.lean) | [Assumptions and replay](../programs/revenue-stake/proofs/directory/README.md) | [Immutable deployment](../config/revenue-stake.json)

Lean 4.36.0 checks conservation of funded SOL, checkpoint ordering, claims, exits and the two 24-hour reward windows. The model was checked locally. It assumes correct runtime signer and transfer behavior. The Rust and LiteSVM tests exercise the implementation separately.

## LP farming

[Lean Client receipt](https://leanclient.app/proofs/e07335841e5d0b16b43883b7f13b8b82b7d9998d4e252bd2b3b8b19802d28d13) | [Statement and proof](../programs/community-lp/proofs/directory) | [Local replay](../programs/community-lp/SPEC.md#reproduce-locally)

The LP model covers fees accrued before a position changes size, withdrawal authorization and the 300-second claim interval. It assumes Solana signer checks and the specified DAMM fee index behavior. Five runtime calls are outside the model. The receipt pins the submitted build. It does not establish equivalence between the model and every execution of that build.

## Router and price observer

Lean Client accepted four model proofs for the frozen [router and farm](https://leanclient.app/p/3KJ6NJxvb9oWT5xQ4XnNhnYfXVZ6QiMqztf1KV3nxfZN/mainnet-beta) and [price observer](https://leanclient.app/p/9r6KKsvm1iubwQgDKstKQqyZJxXr7KYA9MvAPBvAb1R/mainnet-beta). Each preflight matched the attached program bytes to the [mainnet release](../config/deployment.json).

| Lean Client receipt | Scope and assumptions | Local evidence |
| --- | --- | --- |
| [Farm and LP handover](https://leanclient.app/proofs/1d3e84be0220594d68e8a37bfb3564180778c5630cfee70fd01674a0656a602e) | [Original position selection, reward accrual, net deposits and withdrawals](farm/README.md) | [Signed records](farm/receipt.json) |
| [Rebase rates](https://leanclient.app/proofs/ccc278afee6c72d3f6fb096f6bb44b2d9c7aa0687f2be88c31ef006dfee72fbc) | [Mint and burn thresholds, elapsed time and rounding](rates/README.md) | [Signed records](rates/receipt.json) |
| [Settlement and treasury](https://leanclient.app/proofs/0da549c5998b4f60a2710e98ccf038516f66afd1630be5c13daead12b9d5c02c) | [Skipped intervals, inventory checks, sales and buybacks](router/README.md) | [Signed records](router/receipt.json) |
| [Price observer](https://leanclient.app/proofs/968ab79a38f1217d6c73d3e61c068c6f60471e876ce39afbe596e2b3e644ed14) | [Price conversion, time-weighted median and high confirmation](observer/README.md) | [Signed records](observer/receipt.json) |

A proof establishes its Lean statement under the listed assumptions. The deployment hash identifies which executable was attached. Equivalence between the model and the Rust or compiled program remains unproved. The checker flagged unmodelled Solana system calls in every preflight. External programs, network availability and price outcomes also remain outside these claims.

## Reproduce the checks

From the repository root, use Lean 4.36.0 with its standard library and Python 3.12.

```sh
python3 -B proofs/replay.py "$(lean --print-prefix)/bin/lean" observer rates router farm
```

The replay compiles each statement, its positive and negative checks, and the solution. It checks that the proof has the required type and inspects its axiom dependencies.

With [solders](../keeper/requirements.txt) installed, verify the checker signatures, statement manifests, program IDs and release hashes locally. The optional online check downloads the signed solution archives and compares each with the local `Solution.lean`.

```sh
python3 -B proofs/verify_receipts.py
python3 -B proofs/verify_receipts.py --online
```

The verifier uses checker key `9k2DGopvP37JuN5BEhZgzR6j19QH2xPW8ENJi1LPLiRC`. It uses the hashes recorded in the deployment file. For an independent program comparison, follow the [build instructions](../docs/testing.md#reproduce-the-mainnet-binaries). The statement manifest includes the exact model README and the Lean Client metadata file `bounty.json`. These were free submissions.

The [historical proofs](../config/superseded/dbff8e7/README.md#historical-lean-model-proofs) refer to different addresses. This release replaces the old sale allocation model with checks on the receipt, pool creator and original position NFT.

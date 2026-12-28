<p align="center">
  <img src="docs/weight.svg" width="96" height="96" alt="">
</p>

<h1 align="center">reBase</h1>

<p align="center"><strong>Elastic supply and permissionless SOL farming on Solana.</strong></p>
<p align="center">
  <a href="https://rebase.ag">Website</a> &nbsp;·&nbsp;
  <a href="https://x.com/reBasedefi">X</a> &nbsp;·&nbsp;
  <a href="#how-it-works">How it works</a> &nbsp;·&nbsp;
  <a href="docs/protocol.md">Protocol rules</a> &nbsp;·&nbsp;
  <a href="config/README.md">Mainnet addresses</a> &nbsp;·&nbsp;
  <a href="keeper/README.md">Keeper guide</a> &nbsp;·&nbsp;
  <a href="docs/testing.md">Build and test</a>
  &nbsp;·&nbsp; <a href="proofs/README.md">Lean proofs</a>
</p>

## Mainnet release

[Stake reBase to earn SOL](programs/revenue-stake/README.md). A separate [immutable program](config/revenue-stake.json) streams funded SOL over 24 active hours in proportion to stake. Each position keeps earned credit on exit. See the [Lean model](programs/revenue-stake/proofs/Revenue.lean) and [finalization transaction](https://explorer.solana.com/tx/4jRtmMrwVv9psL5uLU7wN9mNARa1bpMDiesga2mMig1ywXsPgpQT4Y2bHWjQXuyosidES6Hv7ZX8kQHLoYh2MGzM).

The separate [LP farming program](programs/community-lp/SPEC.md) manages individual reBase / wSOL positions in a [2% Meteora pool](https://explorer.solana.com/address/3Pu6Nb3ZxKgngsVP5kuTbpjy48WuBQAKwBgdMVdAG6uG). Providers can withdraw independently of the five-minute fee claim interval. The [finalization transaction](https://explorer.solana.com/tx/4HwyohSc7uwQWwgYAo7nxoDxAYvnTBbrEX2ZB9NrPkK8HmrQGEYNUYPUzxtPNj76RJQi3u2z6qWuSTonVvLWEutm) removed its upgrade authority at slot 486,970,033. The [release record](config/community-lp.json) matches the build hash in the [Lean model proof](https://leanclient.app/proofs/e07335841e5d0b16b43883b7f13b8b82b7d9998d4e252bd2b3b8b19802d28d13).

**The original router and price observer are immutable.** The [finalization transaction](https://explorer.solana.com/tx/2cfM5RSsDra2FDm3voGEGjZ7nJuEcnyk579G4RwWGRTgHN5GBM5XC3JQPC3FZzCQgCtsKHZYe7MdhLSXYVdGXa8m) removed both upgrade authorities at slot 484,348,360. The [deployment record](config/deployment.json) confirms unchanged payloads and null authorities at slot 484,348,367. Both hashes match the [reproducible build](docs/testing.md#expected-build-outputs).

| Role | Mainnet address | Transaction slot |
| --- | --- | ---: |
| Router and farm | [`3KJ6NJxvb9oWT5xQ4XnNhnYfXVZ6QiMqztf1KV3nxfZN`](https://explorer.solana.com/address/3KJ6NJxvb9oWT5xQ4XnNhnYfXVZ6QiMqztf1KV3nxfZN) | [484347611](https://explorer.solana.com/tx/3aUSj34ikp6ib41JR5NmwH9DWks2MJHMUC6hgG5jPU7ssmVmzKHpX5hpUHiWLuWCF9Pj3wQWYBtR8ZWxvdD4FwJo) |
| Observer | [`9r6KKsvm1iubwQgDKstKQqyZJxXr7KYA9MvAPBvAb1R`](https://explorer.solana.com/address/9r6KKsvm1iubwQgDKstKQqyZJxXr7KYA9MvAPBvAb1R) | [484346565](https://explorer.solana.com/tx/45KFyeFocEeeU6cecoriHY6aM3utnow8TyoNcTbZVWjnRDF9B3nK1fMmmrzbviXiQnubyKi9dFMhxBkNoVDwJ41Q) |
| reBase mint | [`5tConchMtiR35zP76Vbz1uv8xoG5APhwchX36Cj8base`](https://explorer.solana.com/address/5tConchMtiR35zP76Vbz1uv8xoG5APhwchX36Cj8base) | [484347710](https://explorer.solana.com/tx/44pNhsLofgwH8RZW9ejEKfzTYpizxUVs7t9NvDVYsgLxjWB3TGu1Da9S6cMWWFLzG5KrCh6sjCaEABqvM14B9ZbD) |

The [mint metadata](config/README.md#token-metadata) remains mutable. Program finalization is separate from mint authority, the [destination setup](https://explorer.solana.com/tx/2TCZZjhpFMqKF8PgLLtD9Y6QVYYXadAJasK2NwibHkZbCoXPm2J8QhwSv3C9LETkbEBTa3p68pXxT4w9uvT74tVm) and farm activation. Meteora DAMM v2 is an external program with its own authority.

The [handover](docs/protocol.md#launch-and-handover) supports Lean Split and Instant SOL launches into DAMM v2. The router authenticates the original position through the pool creator. The keeper verifies the selected launcher and handover. Lean controls the sale terms. **This release identifies no sale or contribution address.** A sale tied to the previous router or mint cannot activate this pair.

## How it works

After adoption activates the farm, SOL deposits earn a share of daily reBase issuance. A full withdrawal collects the stake and accrued tokens together. Separately, the protocol adjusts the supply of reBase in a Meteora DAMM v2 pool as the market moves.

| When the price moves | What the protocol does |
| --- | --- |
| **Near or above the confirmed high** | Mints reBase. Working liquidity receives 90% and the treasury receives 10%. |
| **10% or more below the running high** | Burns reBase from working liquidity when the position can support the full burn. This rule takes priority. |
| **20% or more below the running high** | The treasury can also spend proceeds from previous sales to buy and burn reBase. |

A [settlement](programs/treasury/README.md#lp-settlement) applies the full adjustment or skips the interval. For example, a mint is skipped when both recent samples and live spot are already in the burn zone. Buybacks can spend less than a full installment to meet the minimum output. Price can still move sharply.

### What a keeper does

Anyone can request a price observation, settle a rebase, or trigger an eligible treasury trade. The programs calculate the amounts and check the accounts on-chain. The public client builds and simulates unsigned transactions. For reprice transactions, include the read-only `observations` account immediately before `farm` in the [21-account instruction](keeper/README.md#damm-v2-instructions).

| Component | Responsibility |
| --- | --- |
| [Observer](programs/observation/src/filter.rs) | Reads the pool, filters prices and tracks the running and confirmed highs. |
| [Router](programs/treasury/src/lib.rs) | Handles pool adoption, minting, burning, repricing and treasury swaps. |
| [SOL farm](programs/farm/README.md) | Tracks stakes, distributes emissions and settles withdrawals inside the router. |
| [Keeper](keeper/README.md) | Validates the pool and program addresses, screens eligible calls and simulates each instruction. |

## Run the tests

Use Python 3.12 and a recent Rust toolchain. These checks run locally without a wallet or RPC endpoint.

```sh
python -m venv .venv
source .venv/bin/activate
python -m pip install -r keeper/requirements.txt
python -B -m unittest discover -s keeper -t .
python -B -m unittest programs.test_handover
cargo test --locked --manifest-path programs/treasury/Cargo.toml --features local-fixture,damm-v2
```

On Windows, activate the environment with `.venv\Scripts\Activate.ps1`. The [build guide](docs/testing.md) covers the observer, farm and full LiteSVM tests in both token orders.

## Verification

The [offline builder](docs/testing.md#reproduce-the-mainnet-binaries) pins the compiler and builds both programs twice. The [mainnet build inputs](config/mainnet.json) identify the router, observer, mint and deposit fee recipient. The [derived accounts](config/accounts.json) include the pool, vaults, farm, treasury and price feed. These addresses identify build targets. They do not establish that an account exists or is ready to receive funds.

Lean Client accepted four model proofs for this release. They cover [farming and LP handover](https://leanclient.app/proofs/1d3e84be0220594d68e8a37bfb3564180778c5630cfee70fd01674a0656a602e), [rebase rates](https://leanclient.app/proofs/ccc278afee6c72d3f6fb096f6bb44b2d9c7aa0687f2be88c31ef006dfee72fbc), [settlement and treasury accounting](https://leanclient.app/proofs/0da549c5998b4f60a2710e98ccf038516f66afd1630be5c13daead12b9d5c02c) and the [price observer](https://leanclient.app/proofs/968ab79a38f1217d6c73d3e61c068c6f60471e876ce39afbe596e2b3e644ed14). Each attached executable matched mainnet. The proofs establish specific properties of the mathematical models. Equivalence to the compiled code remains unproved. [Check the signed receipts and replay the proofs](proofs/README.md).

The [superseded release](config/superseded/dbff8e7/README.md) preserves earlier program addresses and receipts.

Review the [keeper manifest](keeper/README.md#release-contract) and verify each executable and its upgrade authority independently before using a deployment.

[MIT license](LICENSE)

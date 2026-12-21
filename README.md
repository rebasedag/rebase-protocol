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
</p>

## Mainnet deployment

[Router](https://explorer.solana.com/tx/5sUbYUx3BUqeJFa3oqiXwzHhFXfjDnfDd7B2zhMoTzu432BzHvzxrLzcCGmebR98iYQnWSsUkLoePFqjBwsvsyrn) and [observer](https://explorer.solana.com/tx/EXWAQYDkn6YqWq1uWzjHmGW79KeCGYHT37mMoNk95frwGvbhNvtdhaZf7rLRemTBKsBrXcux9USprLdLD1vwmMP) now read the fee settings selected at launch. The router supports SOL-only collection and permissionless [LP fee claims](programs/lp_fees.py).

The [mainnet mint transaction](https://explorer.solana.com/tx/yZbq86VpoUdv3CP2KnjhvrAaXaG3facbpGdt8Ps7EKPgJaKuZDHJHU1LJYGtPYyPPgQmsVWp76xTaxxX1jSktQW) issued **100,000 reBase** to the launching wallet. Both reBase programs are **immutable**. [One transaction](https://explorer.solana.com/tx/2L1n2JWvNTSEsWyKchnX5o9VRjesB8YXyoX4WdWCXBVLf3KQNGT3NcrpoLPNqx16J7taWCfHM3xJLRqLUZwUUXfH) permanently removed both upgrade authorities at slot 484,337,082. The program hashes stayed the same. The external DAMM v2 program has its own upgrade authority. Farm activation requires a separate sale and pool handover. See the [deployment record](config/deployment.json) for the latest recorded router and observer status.

The [launch terms](docs/protocol.md#launch-and-handover) divide the full supply between contributors and the pool. Both allocations must be positive. The sale sets their proportions. The pool also receives 95% of accepted SOL, rounded down.

## How it works

Deposit SOL to earn a share of daily reBase issuance. Withdraw your full stake to collect SOL and accrued tokens together. Separately, the protocol adjusts the supply of reBase in a Meteora DAMM v2 pool as the market moves.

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
cargo test --locked --manifest-path programs/treasury/Cargo.toml --features local-fixture,damm-v2
```

On Windows, activate the environment with `.venv\Scripts\Activate.ps1`. The [build guide](docs/testing.md) covers the observer, farm and full LiteSVM tests in both token orders.

## Verification

The [offline builder](docs/testing.md#reproduce-the-mainnet-binaries) pins the compiler and builds both programs twice. The [mainnet build inputs](config/mainnet.json) identify the router, observer, mint and deposit fee recipient. The [derived accounts](config/accounts.json) include the pool, vaults, farm, treasury and price feed. These addresses identify build targets. They do not establish that an account exists or is ready to receive funds.

Lean Directory lists the [router](https://leanclient.app/p/HxfTvwGHNXTeZL91YRoJ13LseDE5M4bHdxZSK7s7V2Ya/mainnet-beta) and [observer](https://leanclient.app/p/3afQXVZFfYapdw8wvbC8ueHZJFJZnJEf9md6jFhmM8cs/mainnet-beta). The [four accepted model proofs](docs/testing.md#lean-model-proofs) cover pricing, rates, settlement, treasury accounting, flexible launch allocations and farming. Each signed receipt matched the [deployed payload](config/deployment.json) at check time. The proofs cover mathematical models. They do not establish that every Rust or compiled instruction implements those models.

Review the [keeper manifest](keeper/README.md#release-contract) and verify each executable and its upgrade authority independently before using a deployment.

[MIT license](LICENSE)

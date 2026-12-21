# Build and test

[Overview](../README.md) · [Protocol rules](protocol.md) · [Keeper](../keeper/README.md)

Use Python 3.12 and Rust with Cargo. Run these commands at the repository root. The Rust crates have separate lockfiles. The two active on-chain entrypoints are the treasury router and the price observer. The farm links into the router.

## Local tests

```sh
python -m venv .venv
source .venv/bin/activate
python -m pip install -r keeper/requirements.txt
python -B -m unittest discover -s keeper -t .
python -B -m keeper --help

cargo test --locked --manifest-path programs/farm/Cargo.toml --features local-fixture,integrated
cargo test --locked --manifest-path programs/treasury/Cargo.toml --features local-fixture,damm-v2
cargo test --locked --manifest-path programs/observation/Cargo.toml --features local-fixture,damm-v2
```

The keeper tests use synthetic account data and mocked RPC responses. The `local-fixture` feature selects disposable addresses for program tests. Never deploy a fixture binary.

The [schedule crate](../programs/schedule/src/lib.rs) and earlier DLMM paths are retained for historical comparisons. The v5 protocol uses the Solana clock and DAMM v2. It has no randomness service dependency.

```sh
cargo test --locked --manifest-path programs/schedule/Cargo.toml --all-features
```

## Build the Solana programs

The example below uses Solana platform tools v1.57 with Rust 1.95.0, Bash and a rustup toolchain registered as `1.95.0-sbpf-solana-v1.57`. Point `TOOLS` at the corresponding platform-tools directory. For a cold cache, fetch dependencies before using Cargo offline.

```sh
export CARGO_TARGET_DIR="$PWD/target"
export TEMP="$PWD/target/vm"
mkdir -p "$TEMP"
TOOLS="$HOME/.cache/solana/v1.57/platform-tools"

build_sbf() {
  cargo +1.95.0-sbpf-solana-v1.57 build --locked --release \
    --manifest-path "programs/$1/Cargo.toml" --target sbpfv3-solana-solana --features "$2" &&
  "$TOOLS/llvm/bin/llvm-objcopy" --strip-all \
    "$CARGO_TARGET_DIR/sbpfv3-solana-solana/release/${1}_lab.so" "$TEMP/$3"
}

build_sbf treasury local-fixture,damm-v2 rebase-damm-v2.so
build_sbf observation local-fixture,damm-v2 rebase-damm-observation.so
```

## Exercise both pool orientations

Place the two independently obtained venue binaries in `$TEMP` using the [fixture filenames and SHA-256 hashes](../programs/treasury/tests/lean_sale.md#reproduce-locally). Check the hashes before running. The tests exercise real SBF instructions in LiteSVM with a simulated clock. No funded wallet or network transaction is required.

```sh
for suite in lean_sale handover_checks damm_vm phase3_invariants adaptive_buy price_continuity; do
  python -B "programs/treasury/tests/$suite.py" || exit 1
  python -B "programs/treasury/tests/$suite.py" --quote-first || exit 1
done
```

These suites cover escrow handover, claims, refunds, farm deposits and exits, price filtering, supply changes, treasury accounting and corrective swaps.

- [Handover checks](../programs/treasury/tests/handover_checks.py) exercise positive allocations that sum to 100,000 reBase and reject zero allocations, totals off by one base unit and nonzero team or protocol allocations. The [pool tests](../programs/treasury/tests/damm_vm.py) exercise multiple contributor shares. The fixture’s default split is one example.
- [Price continuity](../programs/treasury/tests/price_continuity.py) exercises a rally with and without treasury activity, checks successive publications and verifies that skipped adjustments preserve balances and fractional carry.
- [Adaptive buybacks](../programs/treasury/tests/adaptive_buy.py) checks a rejected quote, a smaller qualifying purchase, the actual token burn and the remaining budget.

Passing them cannot predict trading volume, pool liquidity or returns.

## Rehearse the mainnet feature

For an offline build with disposable public addresses, keep the same shell and load the output of [bindings.py](../programs/bindings.py). This exercises production code paths while keeping the build separate from any real deployment.

```sh
python -B programs/bindings.py --rehearse > "$TEMP/rehearsal.bindings"
while IFS= read -r binding; do export "$binding"; done < "$TEMP/rehearsal.bindings"
build_sbf treasury mainnet rebase-rehearsal-treasury.so
build_sbf observation mainnet rebase-rehearsal-observation.so
python -B programs/treasury/tests/damm_vm.py --rehearse
python -B programs/treasury/tests/damm_vm.py --rehearse --quote-first
```

## Reproduce the mainnet binaries

Run the [offline builder](../programs/release/build_sbf.py) from the repository root on x86-64 Linux or WSL. Use Python 3.11+, a host linker, an executable `/tmp`, the pinned v1.57 tools at `~/.cache/solana/v1.57/platform-tools` and the locked archives and sparse index in `~/.cargo/registry`. The worker uses only the Python standard library. The first command uses the keeper test dependencies to verify the [account map](../config/accounts.json) against the [mainnet inputs](../config/mainnet.json).

```sh
review=review-lean-fees
python -B -m unittest keeper.test_mainnet &&
python3 -I -B programs/release/build_sbf.py "$review" --published
```

Choose a fresh run name each time. Recipe `rebase-v5-sbf-3` builds the `mainnet` feature for `sbpfv3-solana-solana`. It remaps source and Cargo paths and fixes Rust metadata for `farm_lab`, `treasury_lab` and `observation_lab`.

After stripping each ELF, the builder checks for sBPF v3 and zero-fills unused space to the existing ProgramData payload capacity. Both clean builds must match byte for byte, including the trailing zeros. The builder never truncates a larger file. Check the lengths as well as the hashes.

### Expected build outputs

The [finalized deployment](../config/deployment.json) matches both outputs below. The router takes 231,864 bytes. The observer uses 86,272 bytes plus 8,336 trailing zero bytes because the loader increased its allocation by 10,240 bytes. Lean checks the entire payload.

| File | Bytes | SHA-256 |
| --- | ---: | --- |
| `market.so` | 231,864 | `31b44792676757b718ce5644d5a30668eb42a3750eda071477617e6f80a0eebd` |
| `observer.so` | 94,608 | `53ef56079f57c06502e882eb6b03b5fb3709cd665c6971a9388c8cd2baa98588` |
| `build.json` | 5,120 | `e0a114c73fb696097749988187c20b4df451e20b6426caab35e417e354f28e53` |

`build.json` records the seven address bindings, recipe, tool and source hashes, and both payload hashes. For an on-chain comparison, hash the full ProgramData payload starting at byte 45. Check the [deployment record](../config/deployment.json) for the latest recorded status. The table describes the build outputs only.

## Test with the published addresses

Use the same Bash session and venue binaries as above. Compare the lengths and hashes with the table before running the suites.

```sh
set -e
run=$(find programs/release -type d -name "$review" -print -quit)
test -n "$run"
(cd "$run" && wc -c market.so observer.so build.json && sha256sum market.so observer.so build.json)
```

Run both token orders with output fees. Lean requires wSOL in the second position for SOL-only collection.

```sh
cp "$run/market.so" "$TEMP/rebase-bound-treasury.so"
cp "$run/observer.so" "$TEMP/rebase-bound-observation.so"
for suite in lean_sale handover_checks damm_vm phase3_invariants adaptive_buy price_continuity lp_fees; do
  python -B "programs/treasury/tests/$suite.py" --bound
  python -B "programs/treasury/tests/$suite.py" --bound --quote-first
done
```

Repeat the bound checks with the SOL-only example and exercise twelve other combinations.

```sh
for suite in lean_sale handover_checks damm_vm phase3_invariants adaptive_buy price_continuity lp_fees; do
  REBASE_FEE_CASE=lean python -B "programs/treasury/tests/$suite.py" --bound
done
python -B programs/treasury/tests/fee_matrix.py --bound
python -B programs/treasury/tests/fee_matrix.py --bound --quote-first
python -B programs/treasury/tests/launch_matrix.py --bound
```

The [launch matrix](../programs/treasury/tests/launch_matrix.py) exercises four allocations at 40 SOL, each with no trade, a buy, a sale or both trades before adoption. The example uses a 2% trading fee, 50% starting fee, eight-minute linear reduction, dynamic fees and wSOL-only claims. It is a test input. Production obtains the values from the launch record and DAMM pool. The observer takes 15 minutes to warm up. A separate stress case injects a publication during the first eight minutes to test high-fee quotes. The [matrix](../programs/treasury/tests/fee_matrix.py) also uses real observations with longer schedules still active.

The [keeper manifest](../keeper/README.md#release-contract) separately identifies the finalized launch accounts and the hashes of deployed programs.

## Lean model proofs

The [router](https://explorer.solana.com/tx/5sUbYUx3BUqeJFa3oqiXwzHhFXfjDnfDd7B2zhMoTzu432BzHvzxrLzcCGmebR98iYQnWSsUkLoePFqjBwsvsyrn) and [observer](https://explorer.solana.com/tx/EXWAQYDkn6YqWq1uWzjHmGW79KeCGYHT37mMoNk95frwGvbhNvtdhaZf7rLRemTBKsBrXcux9USprLdLD1vwmMP) were upgraded, then [permanently finalized together](https://explorer.solana.com/tx/2L1n2JWvNTSEsWyKchnX5o9VRjesB8YXyoX4WdWCXBVLf3KQNGT3NcrpoLPNqx16J7taWCfHM3xJLRqLUZwUUXfH). Both accounts had no upgrade authority at slot 484,337,087. Their complete program bytes matched the public builds before and after finalization. Lean Client matched each attached payload to its mainnet program. The packages use the [public sources](https://github.com/rebasedag/rebase-protocol/tree/c02745ef64a1030e026459c6c11d026976f3283a) with the observer padded to its on-chain allocation. The current builder applies that padding automatically.

| Lean Client receipt | Statements, solutions and assumptions |
| --- | --- |
| [Observer](https://leanclient.app/proofs/6dda65e7af11f17ecc4a7d5c77422d16bad445d09c58ff5ab015e2c56c1f4635) | [Price conversion, time-weighted median and ATH confirmation](../proofs/observer/README.md) |
| [Rates](https://leanclient.app/proofs/2bfc90ee016438762383f08e9cd5c801d2c556d609e6d6f4df07596574f4997f) | [Expansion, contraction, elapsed time and rounding](../proofs/rates/README.md) |
| [Settlement and treasury](https://leanclient.app/proofs/bf153d2d63757a933aaa00c32fe82acfce4193d06bfe41bb75c6d1288e50bdca) | [Price checks, skipped settlements, inventory, sales and buybacks](../proofs/router/README.md) |
| [Farm and handover](https://leanclient.app/proofs/54213d851d0f1af9c178c24c033fb54014feb36127a1b575e6920dc7ccc357fb) | [Flexible allocations, original LP handover, accrual and withdrawals](../proofs/farm/README.md) |

Recheck using Lean 4.36.0 with the standard library from the repository root.

```sh
python3 -B proofs/replay.py "$(lean --print-prefix)/bin/lean" observer rates router farm
```

Each proof applies to its mathematical model under the listed assumptions. Matching program bytes identify the release. The receipts do not establish equivalence to the Rust or sBPF implementation. Solana runtime calls, external venues and economic outcomes require separate review.

The final padded binaries passed 16 adoption scenarios with SOL-only fees and 12 additional fee configurations. The handover matrix used 40 SOL and four contributor allocations (10%, 51.28%, 58%, 60%). Each allocation covered no trade, a buy, a sale and both trades before adoption.

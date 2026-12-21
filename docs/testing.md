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
python -B -m unittest keeper.test_mainnet &&
python3 -I -B programs/release/build_sbf.py review-v5-r2 --published
```

Choose a fresh run name each time. Recipe `rebase-v5-sbf-2` targets `sbpfv3-solana-solana` and checks the executable version after stripping. Mainnet rejects legacy deployment targets under [SIMD-0500](https://github.com/solana-foundation/solana-improvement-documents/blob/main/proposals/0500-disable-deployment-of-sbpf-v0-v1-v2.md).

The builder remaps source and Cargo paths to `/src/rebase` and `/cargo`. Its temporary compiler wrapper fixes only the Rust metadata for `farm_lab`, `treasury_lab` and `observation_lab`. Two clean builds must match after stripping. Compare `market.so`, `observer.so` and `build.json` under `programs/release/.local/review-v5-r2/` across checkouts. The record includes the seven bindings, tool and source pins, recipe and both ELF hashes.

## Test with the published addresses

Test the output of the pinned builder directly. Use the same Bash session and venue binaries as above. If you chose a different run name, change only the first line.

```sh
run=programs/release/.local/review-v5-r2
set -e
cp "$run/market.so" "$TEMP/rebase-bound-treasury.so"
cp "$run/observer.so" "$TEMP/rebase-bound-observation.so"
for suite in lean_sale handover_checks damm_vm phase3_invariants adaptive_buy price_continuity; do
  python -B "programs/treasury/tests/$suite.py" --bound
  python -B "programs/treasury/tests/$suite.py" --bound --quote-first
done
```

Run the same recipe in an independent checkout. Compare both binaries and the build record before relying on a digest. The [keeper manifest](../keeper/README.md#release-contract) separately identifies the finalized launch accounts and the hashes of deployed programs.

## Local verification · 20 December 2026

The pinned recipe produced the same bytes in two checkouts, with two clean builds in each. The two executable hashes also match the [ProgramData payloads at initial deployment](../config/deployment.json). Check the current authority and bytes independently.

| File | SHA-256 |
| --- | --- |
| `market.so` | `69117f3751144e77b2de207e50481c063ef33e9982f07ed595adb1590b3b9a3a` |
| `observer.so` | `28ba4f391a6f42c8a793bbcd30a0e32a8c112b8343167d80cc523e189d842e62` |
| `build.json` | `314160a1a0f85768f76fdc4c77730a4ec7286f3a47b5754e4699e6aecc2376ec` |

All six VM suites passed in both token orders for the address-bound v3 binaries. The price test kept publishing after a rapid reversal. In the 3 SOL buyback test, the full 0.025 SOL installment failed the minimum output check. The smaller 0.020091083 SOL trade burned 628.123924 reBase.

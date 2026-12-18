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

cargo test --locked --manifest-path programs/farm/Cargo.toml --features integrated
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
    --manifest-path "programs/$1/Cargo.toml" --target sbpf-solana-solana --features "$2" &&
  "$TOOLS/llvm/bin/llvm-objcopy" --strip-all \
    "$CARGO_TARGET_DIR/sbpf-solana-solana/release/${1}_lab.so" "$TEMP/$3"
}

build_sbf treasury local-fixture,damm-v2 rebase-damm-v2.so
build_sbf observation local-fixture,damm-v2 rebase-damm-observation.so
```

## Exercise both pool orientations

Place the two independently obtained venue binaries in `$TEMP` using the [fixture filenames and SHA-256 hashes](../programs/treasury/tests/lean_sale.md#reproduce-locally). Check the hashes before running. The tests exercise real SBF instructions in LiteSVM with a simulated clock. No funded wallet or network transaction is required.

```sh
for suite in lean_sale handover_checks damm_vm phase3_invariants; do
  python -B "programs/treasury/tests/$suite.py" || exit 1
  python -B "programs/treasury/tests/$suite.py" --quote-first || exit 1
done
```

These suites cover escrow handover, claims, refunds, farm deposits and exits, price filtering, supply changes, treasury accounting and corrective swaps. Passing them cannot predict trading volume, pool liquidity or returns.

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

A build for a specific deployment uses `programs/bindings.py --addresses <path>` with a JSON object containing only `cluster` (set to `mainnet-beta`), `market`, `observer`, `x` and `fee_wallet`. The latter four are public keys. Changing an address changes the compiled program. The [keeper release manifest](../keeper/README.md#release-contract) is a separate file that also identifies finalized pool and launch accounts. No deployed addresses or signing material are needed to run the local tests.

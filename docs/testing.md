# Build and test

[Overview](../README.md) · [Protocol rules](protocol.md) · [Keeper](../keeper/README.md)

Use Python 3.12 and Rust with Cargo. Run these commands at the repository root. The Rust crates have separate lockfiles. The two release entrypoints are the treasury router and the price observer. The farm links into the router.

## Local tests

```sh
python -m venv .venv
source .venv/bin/activate
python -m pip install -r keeper/requirements.txt
python -B -m unittest discover -s keeper -t .
python -B -m unittest programs.test_handover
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

Place the Split and DAMM binaries in `$TEMP` using the [fixture filenames and SHA-256 hashes](../programs/treasury/tests/lean_sale.md#reproduce-locally). The replacement launch suite also requires Instant. Check the hashes before running. The tests exercise real SBF instructions in LiteSVM with a simulated clock. No funded wallet or network transaction is required.

```sh
for suite in lean_sale handover_checks damm_vm phase3_invariants adaptive_buy price_continuity; do
  python -B "programs/treasury/tests/$suite.py" || exit 1
  python -B "programs/treasury/tests/$suite.py" --quote-first || exit 1
done
```

These suites cover escrow handover, claims, refunds, farm deposits and exits, price filtering, supply changes, treasury accounting and corrective swaps.

- [Handover checks](../programs/treasury/tests/handover_checks.py) and [offline tests](../programs/test_handover.py) check the program digest, authority transfer, launch account and NFT custody. Sale terms are advisory comparisons. Legacy digest checks apply only to earlier routers.
- [Pool tests](../programs/treasury/tests/damm_vm.py) check the receipt owner, sale address, creator, asset, pool and NFT. They also cover pre-adoption trades, holder burns and a second adoption attempt.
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
review=replacement-public-01
python -B -m unittest keeper.test_mainnet &&
python3 -I -B programs/release/build_sbf.py "$review" --published
```

Choose a fresh run name each time. Recipe `rebase-v5-sbf-3` builds the `mainnet` feature for `sbpfv3-solana-solana`. It remaps source and Cargo paths and fixes Rust metadata for `farm_lab`, `treasury_lab` and `observation_lab`.

After stripping each ELF, the builder checks for sBPF v3 and pads to the recipe’s minimum payload lengths with zeros. It never truncates a larger file. Both clean passes must agree byte for byte.

### Expected build outputs

The [build record](../config/build.json) pins the seven bindings, recipe, tools, source hashes and both payload hashes. The [finalized deployment](../config/deployment.json) records both lengths and hashes unchanged after the [authority removal](https://explorer.solana.com/tx/2cfM5RSsDra2FDm3voGEGjZ7nJuEcnyk579G4RwWGRTgHN5GBM5XC3JQPC3FZzCQgCtsKHZYe7MdhLSXYVdGXa8m). To verify independently, compare the entire ProgramData payload from byte 45, including any padding, and check the deployment slot and null authority for each program.

| File | Bytes | SHA-256 |
| --- | ---: | --- |
| `market.so` | 231,864 | `b1f1d4a73818cefc3f3e37883ce57bebaf3a663b507b8603230fb86083da5a48` |
| `observer.so` | 94,608 | `2acfcf8035ee2ba94db171f149a125d365e8810d7c229ca270ae13d6cd4c1ae6` |
| `build.json` | 5,119 | `0bda00cb4f9fbcb5788b7432dc6b37e98082090bc8ee11343e83494831b7f10c` |

```sh
set -e
export REBASE_VM_DIR="$PWD/programs/release/.local/$review"
cmp "$REBASE_VM_DIR/build.json" config/build.json
(cd "$REBASE_VM_DIR" && wc -c market.so observer.so build.json && sha256sum market.so observer.so build.json)
```

## Test with the published addresses

Use the same Bash session with `REBASE_VM_DIR` and `TEMP` set as above. The [bound fixture](../programs/treasury/tests/damm_vm.py) checks both payload hashes and the bindings before loading LiteSVM. The tests create disposable sales, positions and receipts locally.

Run both token orders with output fees. Lean requires wSOL in the second position for SOL-only collection.

```sh
export REBASE_FEE_CASE=legacy
for suite in lean_sale handover_checks damm_vm phase3_invariants adaptive_buy price_continuity lp_fees; do
  python -B "programs/treasury/tests/$suite.py" --bound
  python -B "programs/treasury/tests/$suite.py" --bound --quote-first
done
```

Repeat the bound checks with SOL-only fees, then run the fee and launch matrices.

```sh
for suite in lean_sale handover_checks damm_vm phase3_invariants adaptive_buy price_continuity lp_fees; do
  REBASE_FEE_CASE=lean python -B "programs/treasury/tests/$suite.py" --bound
done
python -B programs/treasury/tests/fee_matrix.py --bound
python -B programs/treasury/tests/fee_matrix.py --bound --quote-first
python -B programs/treasury/tests/launch_matrix.py --bound
python -B programs/treasury/tests/replacement_launch.py --bound
```

The [replacement suite](../programs/treasury/tests/replacement_launch.py) covers seven SOL launch scenarios. Instant opens immediately or on a schedule. Split uses notice and rejects immediate opening. Both exercise pro rata and stop-at-cap fills. The cases cover a wallet limit, excess contributions, claims, adoption, keeper observations, repricing, withdrawal and LP fee collection. The [Split matrix](../programs/treasury/tests/launch_matrix.py) combines four allocations with four pre-adoption trading histories.

The [fee matrix](../programs/treasury/tests/fee_matrix.py) covers twelve combinations across both token orders. Three additional [synthetic pool cases](../keeper/test_fees.py) fall outside Lean announcement limits. The announcement validator rejects those terms. The live pool decoder checks DAMM’s separate limits. These cases do not describe supported Lean launch settings.

All caps, allocations, timing and fees in these tests are fixture inputs. The [keeper manifest](../keeper/README.md#release-contract) requires an independently reviewed launch and inherited NFT.

## Lean model proofs

The [four current proofs](../proofs/README.md) include signed preflights, signed verdicts and replay instructions. Each preflight matched the attached executable to mainnet. The farm model checks original LP selection independently of sale allocations and proceeds. All four results are model-level. Equivalence to the compiled programs remains unproved.

The [historical receipts](../config/superseded/dbff8e7/README.md#historical-lean-model-proofs) identify the previous program pair.

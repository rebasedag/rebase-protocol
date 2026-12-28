#!/usr/bin/env bash
# Offline only. Run from any directory with solders available to PYTHON.
# For Windows Python under WSL, export PYTHONPATH via WSLENV=PYTHONPATH/lp
# in PowerShell, then use wsl.exe --exec env PYTHON=python.exe bash programs/revenue-stake/verify.sh
set -euo pipefail
cd "$(dirname "$0")"
if (( $# > 1 )) || [[ $# == 1 && $1 != --runtime-only ]]; then
    echo "Usage: bash verify.sh [--runtime-only]" >&2
    exit 2
fi
export PATH="$HOME/.cargo/bin:$PATH"
export CARGO_NET_OFFLINE=true RUSTUP_AUTO_INSTALL=0
export CARGO_TARGET_DIR="${REVENUE_STAKE_TARGET_DIR:-$HOME/.cache/rebase-revenue-stake-target}"
tool="${OBJCOPY:-$HOME/.cache/solana/v1.57/platform-tools/llvm/bin/llvm-objcopy}"
python="${PYTHON:-python3}"
binary=../../.local/revenue_stake.so

cargo fmt --check
cargo clippy --locked --offline --all-targets --quiet -- -D warnings
cargo test --locked --offline --quiet
cargo +1.95.0-sbpf-solana-v1.57 build --locked --offline --release --target sbpfv3-solana-solana --quiet
mkdir -p ../../.local
"$tool" --strip-all "$CARGO_TARGET_DIR/sbpfv3-solana-solana/release/rebase_revenue_stake.so" "$binary"
"$python" -B tests/vm.py "$binary"
if [[ ${1:-} == --runtime-only ]]; then
    echo "Runtime checks passed. Lean proofs skipped by request."
else
    # Keep the Linux Lean subprocess in WSL even when solders uses python.exe.
    python3 -B proofs/check.py
fi

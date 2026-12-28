#!/usr/bin/env bash
# Run in Bash, from any working directory. No RPC, wallets or broadcast.
set -euo pipefail
cd "$(dirname "$0")"
mkdir -p ../../.local
export CARGO_TARGET_DIR="${CARGO_TARGET_DIR:-$HOME/.cache/rebase-v5-target}"
tool="${OBJCOPY:-$HOME/.cache/solana/v1.57/platform-tools/llvm/bin/llvm-objcopy}"
lean="${LEAN:-$HOME/.cache/bungeefi-lean/lean-4.36.0-linux/bin/lean}"
python="${PYTHON:-python3}"
binary=../../.local/community_lp.so
cp=../../.local/damm-current-readonly.so
trace=../../.local/CommunityReplay.lean
cargo fmt --check
cargo clippy --locked --offline --all-targets --quiet -- -D warnings
cargo test --locked --offline --quiet
cargo +1.95.0-sbpf-solana-v1.57 build --locked --offline --release --target sbpfv3-solana-solana --quiet
"$tool" --strip-all "$CARGO_TARGET_DIR/sbpfv3-solana-solana/release/rebase_community_lp.so" "$binary"
"$python" -B - "$binary" <<'PY'
from hashlib import sha256
from pathlib import Path
import sys
from mainnet import IMAGE

binary = Path(sys.argv[1]).read_bytes()
if binary[16:20] != bytes([3, 0, 247, 0]) or binary[48:52] != bytes([3, 0, 0, 0]):
    raise SystemExit("mainnet requires sBPF v3")
digest = sha256(binary).hexdigest()
if digest != IMAGE:
    raise SystemExit(f"Wrapper SHA-256 mismatch: built {digest}, mainnet.IMAGE {IMAGE}")
print(f"Verified wrapper SHA-256 {digest}")
PY
"$lean" --version | grep 'version 4.36.0'
"$lean" -j1 -DwarningAsError=true proofs/Community.lean
axioms="$({
  cat proofs/Community.lean
  echo
  sed -nE 's/^(@\[simp\] )?theorem ([a-z_]+).*/#print axioms CommunityLP.\2/p' proofs/Community.lean
} | "$lean" --stdin -j1 -DwarningAsError=true)"
echo "$axioms" | grep -c "^'CommunityLP\."
if echo "$axioms" | grep -Ev "^'CommunityLP\.[a-z_]+' (depends on axioms: \[(Classical.choice|Quot.sound|propext)(, (Classical.choice|Quot.sound|propext))*\]|does not depend on any axioms)$"; then
  echo 'Unexpected Lean dependencies' >&2
  exit 1
fi
echo 'Lean theorem checks passed with standard axioms only'
"$python" -B tests/vm.py "$binary" "$cp" "$trace" ../../.local/community-lp-snapshot.json
"$lean" -j1 -DwarningAsError=true "$trace"
echo 'SBF transition replay passed'
"$python" -B tests/budget.py

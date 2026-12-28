# reBase native SOL revenue sharing

Lean 4.36.0 model for program `124S3Ya1vhymNkh7xbqxcp8cFrxC9PzpNppx9usdDLT7`. The pool PDA is `BnbdL2LYy8gBbjidQ8V39pvQcC1SECyxt4vZ9Pfne9kg`, derived from the seed `pool`. The reviewed local sBPF image has SHA-256 `49a783999ae6156564b807f8753ed5a19fe5b91870bb1407de1e5c95bf4d9b2f`. This identifies the build referenced by the model. It makes no deployment or immutability claim.

## Claim

For any finite modeled history starting with the empty pool, the sum of raw reBase stake units equals recorded principal. Paid plus accounted lamports equals lifetime funding. More precisely, in units of 1 / 2^64 lamport, paid rewards plus all outstanding whole and fractional credits, unallocated index rounding and unreleased funding exactly equal lifetime funding. Thus paid plus payable plus unreleased SOL cannot exceed funding. The lifetime u64 cap bounds each reachable Q64 index and settlement product including the carried fraction within u128.

Before each successful action the clock advances to the maximum of the last and current nonnegative Unix timestamps. No active stake means no vesting. The active tranche and at most one queued tranche each vest linearly over 86,400 active seconds, using differences of cumulative floors. The model uses a closed form for the two iterations in `Pool::advance`. Both releases feed a single floored index increment. Fresh funding enlarges an unstarted window or joins the queue. It gives no immediate credit.

Resizing settles old units first. New stake gets no historical rewards. The owner can exit without waiting and keeps whole and fractional credits. A successful claim pays all whole lamports to the signing owner, preserves the fraction and cannot be repeated at the same index. Principal transfers conserve the wallet and vault sum given the checked deltas. SOL payout preserves rent and any surplus given sufficient backing.

## Correspondence and assumptions

[ABI](../../ABI.md) and [Rust state transitions](../../src/state.rs) describe the 88-byte pool and 48-byte stake. `Pool.stream` groups window, elapsed and queued. Position owner denotes the authenticated signer bound by the stake PDA. The position list represents the tracked stake records. The history's loss parameter is a mathematical sum of division residues. Neither owner nor loss is an additional stored field.

Assume authenticated signers, correct PDA and account decoding, one canonical record per owner, an initially backed pool and vault, successful checked native and SPL transfers, representable balances and atomic rollback on failure. Rent and direct gifts do not contribute to lifetime funding. This is a mathematical accounting proof. It excludes compiled-code equivalence, syscall and CPI correctness, clock accuracy, transaction availability, market value and historical reporting. Splitting release checkpoints can increase unallocated index dust. Per-position carry preserves credits for a given index path.

## Reproduce

From the repository root, run `python3 -I -S -B programs/revenue-stake/proofs/check.py` under Linux or `python -I -S -B programs/revenue-stake/proofs/check.py` under Windows. The Windows default is `.local/lean-4.36.0-windows/bin/lean.exe`. Set `LEAN` to an absolute path to override the default.

The script compiles the standalone [Revenue.lean](../Revenue.lean), verifies that the split matches it, compiles the statement, sanity examples and solution, and checks axiom dependencies. Use `--sync` after editing the standalone file to regenerate Bounty.lean and Solution.lean. Keep the sanity examples independently maintained.

The directory statement is `Bounty.Target` and the proof is `Solution.target`. The examples are `Bounty.Sanity.satisfiable` and `Bounty.Sanity.discriminates`.

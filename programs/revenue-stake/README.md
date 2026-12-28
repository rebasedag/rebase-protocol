# Stake reBase to earn SOL

[Staking page](https://rebase.ag/stake) · [Accounts and instructions](ABI.md) · [Unsigned client](client.py) · [Lean model](proofs/Revenue.lean) · [Deployment](../../config/revenue-stake.json)

Stake classic SPL reBase from your own wallet. Withdraw any amount and claim earned native SOL separately, including after a full withdrawal. The program has no administrator, withdrawal delay or reward mint. First stake creates a persistent record that retains its rent.

## What pays the rewards

The current website SOL farm deposit transaction allocates its 5% fee between the referrer, if any, and this pool. For example, a 1 SOL deposit with a 1% referral credits 0.95 SOL to the original SOL farm, 0.01 SOL to the referrer and 0.04 SOL here. All instructions succeed or roll back together.

The website can change where future fees go. The staking program accounts only for successful `Fund` instructions, which anyone can submit. Existing treasury balances, direct transfers to the pool, withdrawal fees and a wallet's other income do not enter the reward schedule automatically.

## When you earn

A funded batch releases SOL over 86,400 seconds of active staking. Your share at each interval is your stake divided by total stake. Holding 10% for half of a 1 SOL batch earns about 0.05 SOL. A new stake receives no credit from before it joined. Withdrawals stop future accrual on the withdrawn amount.

- Funding can grow a batch until its clock starts. Later funding joins the following batch. A contribution may wait almost 24 active hours before its own 24-hour payout begins.
- With no stakers, the clock pauses. The next interaction accounts for elapsed time on chain, with no scheduled payout transaction or operator required.
- Each position keeps fractional credits across stake changes and claims. Whole lamports can be claimed. Fixed-point division can leave a small unallocated remainder in the pool.
- The page shows rolling 24-hour funding separately from the next 24 hours of scheduled releases. Estimates assume an unchanged share. A gap in funding history does not prevent withdrawals.

## Reproduce

Use the pinned Cargo dependencies, Solana platform-tools v1.57 (`1.95.0-sbpf-solana-v1.57`), Lean 4.36.0 and Python with solders 0.29.0. With dependencies cached, run `bash programs/revenue-stake/verify.sh` from the repository root. The script builds the stripped program, runs Rust and LiteSVM cases, then checks the model and its split directory files. See [the proof statement and assumptions](proofs/directory/README.md) for a standalone replay.

The model covers principal accounting, time-weighted release, rounding, claims and conservation of funded SOL. The runtime tests exercise the compiled program. The model assumes the documented signer, account, clock and transfer behavior. It does not establish equivalence to every bytecode path.

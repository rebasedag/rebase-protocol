# SOL farm · v5 router

The [router](../treasury/src/lib.rs) links `farm-lab` with `integrated`. The farm has no separate entrypoint in this build. Router tag 6 allocates a zeroed `farm` PDA. Tag 3 activates it once after [checking custody and adopting the original DAMM v2 position](../../docs/protocol.md#launch-and-handover). Deposits require activation. Market settlement works with zero farmers.

## Wallet instructions

All amounts and basis points are little-endian. Accounts are ordered, distinct and read-only unless marked `+`. Only `wallet` signs. Derive `farm`, `stake` and `mint` under the router using `[b"farm"]`, `[b"stake", wallet]` and `[b"mint"]`.

| Operation | Data | Accounts |
|---|---|---|
| Deposit or top up | `10`, gross lamports u64, fee bp u16 | `wallet+ farm+ stake+ fee_wallet+ system` |
| Withdraw and collect | `11` only | `wallet+ farm+ stake+ X+ destination+ mint token` |

- Deposit from a system wallet. Gross must be positive. The [split](src/stream.rs) pays `floor(gross × bp / 10000)` to the fixed fee wallet. Allowed fees are 0–500 bp. The site uses 500 bp. Only the net deposit earns rewards. A top-up accrues at the old balance first.
- Withdraw the entire tracked SOL balance and mint whole X base units in one transaction. The [account checks](src/fixture.rs) require an initialized, unfrozen classic SPL X account owned by the wallet even for zero rewards. Create the associated token account first if needed. The wallet funds fees and any required rent.
- A failed payout rolls back the withdrawal. Success leaves rent, unsolicited lamports and fractional reward credit in the stake PDA. Earning resumes on redeposit. There is no partial withdrawal or separate claim.

## Shared supply

The stream starts at 5,200 X per day across all stakers, weighted by net lamports and elapsed time. It pauses at zero stake. Each doubling of peak economic supply from 100,000 X halves the rate. Burns cannot undo a tier.

At reconciliation, economic supply equals SPL mint supply plus accrued issuance minus claimed units. This includes unpaid rewards and index dust. Withdrawal converts debt into minted tokens without counting it twice. Exit, LP settlement and buyback reconcile holder burns against the mint. Farm principal stays in the wallet's stake PDA and never funds market operations.

Both accounts use version byte 2. Offsets below are byte offsets. Integers are little-endian u64 except the scaled u128 fields, which use `10^18`.

| PDA | Size | Fields after version |
|---|---|---|
| `farm` | 73 | net stake @1, timestamp @9, reward index u128 @17, issued @33, emission remainder @41, economic supply @49, peak @57, claimed @65 |
| `stake` | 49 | net stake @1, index checkpoint u128 @9, unpaid scaled credit u128 @25, eight zero bytes @41 |

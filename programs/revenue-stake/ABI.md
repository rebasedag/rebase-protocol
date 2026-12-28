# reBase revenue stake v1

All integers are little-endian and unsigned. Amounts are raw units of the
classic SPL mint `5tConchMtiR35zP76Vbz1uv8xoG5APhwchX36Cj8base` (6 decimals)
for stake and unstake, native SOL lamports for fund and claim.

Derive the canonical pool PDA from [`b"pool"`] and the stake PDA from
[`b"stake"`, owner public key bytes] under the staking program ID. The vault
is the pool's canonical legacy SPL associated token account for reBase.

## Instructions

Accounts are in exact order. S means signer, W means writable. Other accounts
are read-only. The opcode is one byte. Each amount is a nonzero u64. No extra
instruction bytes or accounts are accepted.

| Instruction | Data | Accounts |
|---|---|---|
| Init | `00` | payer SW, pool W, vault W, mint, SPL Token, System, Associated Token |
| Stake | `01` + amount | owner SW, pool W, stake PDA W, vault W, owner ATA W, mint, SPL Token, System |
| Unstake | `02` + amount | owner SW, pool W, stake PDA W, vault W, owner destination W, mint, SPL Token |
| Claim | `03` | owner SW, pool W, stake PDA W |
| Fund | `04` + lamports | payer SW, pool W, System |

Init creates the pool and uses idempotent vault creation. First stake creates
the stake record. Provide initialized reBase accounts for stake and unstake.
Unstake can use any clean reBase account controlled by the signing owner.
No delegates or separate close authorities. Claim pays all whole lamports to
the signing owner. A full unstake keeps the record, pending rewards and fraction.

## Pool (88 bytes)

| Offset | Type | Meaning |
|---:|---|---|
| 0 | bytes[8] | ASCII `RBSTAKE1` |
| 8 | u64 | totalStake |
| 16 | u64 | fundedMinusClaimed |
| 24 | u128 | indexQ64 |
| 40 | u64 | lifetimeFunded |
| 48 | u64 | lastUnix (seconds) |
| 56 | u64 | windowAmount (original active tranche) |
| 64 | u64 | activeSeconds (0 through 86399) |
| 72 | u64 | queued (next tranche) |
| 80 | u64 | lifetimePaid |

Verify `lifetimeFunded - lifetimePaid == fundedMinusClaimed`,
`pool.lamports >= rentExemptMinimum(88) + fundedMinusClaimed` and
`vault.amount >= totalStake`. Direct gifts and prefunding create no credit.

## Stake (48 bytes)

| Offset | Type | Meaning |
|---:|---|---|
| 0 | bytes[8] | ASCII `RBSTPOS1` |
| 8 | u64 | amount |
| 16 | u128 | checkpointQ64 |
| 32 | u64 | pending (whole lamports) |
| 40 | u64 | fractionQ64 |

## Preview and settlement

Use integer arithmetic and the on-chain clock. Before any change, advance
by `max(0, now - lastUnix)` and set `lastUnix = max(lastUnix, now)`. Discard
elapsed time if totalStake is zero. Otherwise advance through at most two
tranches. Each releases the difference between the new and old values of
`floor(windowAmount * activeSeconds / 86400)`. At 86400 replace windowAmount
with queued, zero queued and activeSeconds, then consume any time left.
Increase indexQ64 once by `floor((sumReleased << 64) / totalStake)`.
Fund adds to windowAmount if activeSeconds is zero, otherwise to queued.

On stake, unstake or claim, settle the old amount first. Compute
`credit = amount * (indexQ64 - checkpointQ64) + fractionQ64`. Add
`credit >> 64` to pending, keep the low 64 bits and set checkpointQ64 to
indexQ64. Claim clears pending only. Pool division dust remains accounted.

Custom errors are 1 insufficient stake, 2 no whole lamports to claim,
3 lifetime funding cap, 4 balance mismatch. Standard Solana and CPI errors
can also be returned.

# DAMM v2 router

The v5 router links the [farm](../farm/README.md), controls the working position and accounts for treasury inventory. Tag 6 prepares custody without issuing tokens. Tag 3 adopts the finalized launch position and sets the first settlement timestamp. The [handover](../../docs/protocol.md#launch-and-handover) checks the live mint authority, pool, vaults, original NFT and unlocked liquidity. Tags 3 and 7 both use [`original_nft`](src/damm.rs#L384) to tie the finalized receipt to the pool creator. Neither instruction enforces a sale allocation, fill policy or SOL split.

## Collect trading fees

[Instruction 7](src/lp_fees.rs) collects both protocol-held positions' accrued trading fees into the reBase and wrapped SOL token accounts of `Ei5R9iiaRryKPpGzXt4ZJUjZq6Bc6WfyPEG64nya4KLZ`. Anyone can request collection after adoption. This wallet has no LP authority. The optional farm deposit fee goes to the [configured fee wallet](../../config/mainnet.json). The treasury's 10% issuance share and Lean's raise fee are separate.

Use [claim_instructions](../lp_fees.py) with the actual finalized sale bindings. The caller funds missing associated token accounts and signs as fee payer. Run collection separately from rebasing. The router validates both LP receipts, destination addresses and account owners, and checks the vault deltas, price and liquidity after collection. No swap or unwrap is performed. In SOL-only mode, the LP receives wrapped SOL from both swap directions. With output fees, either asset can accrue.

For an offline unsigned transaction use `python -m programs.lp_fees --config MANIFEST --pin SHA256 --payer PUBLIC_KEY --blockhash RECENT_HASH` from the project root. Only use a verified deployment supporting tag 7. The [local VM test](tests/lp_fees.py) covers both mint orders, receipt accounting and repeated claims.

## LP settlement

Tag 2 takes one byte, `[2]`, and 21 distinct accounts. A `+` marks a writable account. No instruction account signs. The order is the same for either DAMM token order.

```text
tick+ price lp working-x+ working-y+ pool+ rx+ ry+ pool_authority event
x+ y token cp workPosition+ workNFTAccount mint asset+ book+ observations farm+
```

The observer owns both `price` (520 bytes, `ATHREF02` after publication) and `observations` (303 bytes, `DAMMOBS1`). Supply both read-only. The history PDA immediately before `farm` is required even for a burn or zero change. Its head timestamp must match the latest publication. The old 20-account instruction is incompatible.

Anyone can settle at or after `last + 120` chain seconds with a publication at most 90 seconds old. The [rate calculation](src/live.rs) integrates at most 300 seconds on reconciled economic supply. The [router](src/damm.rs) applies the full calculated amount or skips it.

| Scope | Skip the entire adjustment when |
| --- | --- |
| Mint | Current pool spot, the raw head at byte 16 and the left endpoint of the latest complete interval at byte 33 are **all ≤ 90% of the filtered running high**. This catches sustained disagreement while the median lags. |
| Burn | Subtracting the full burn from redeemable working X or rounding the projected redeposit would leave less than `ceil(pre-burn economic supply / 1000)` base units. Equality passes. |
| Either | Withdrawable working SOL plus tracked SOL dust is zero, unless the pool is exactly at the X-only endpoint. |
| Either | The solved post-swap spot rounds down outside `1..=u64::MAX` lamports per whole X in the pool's token order. Check before withdrawing liquidity or changing supply. |

A skip commits chain time and the processed high without changing working liquidity, dust, SPL supply or treasury carry. Farm accrual and reconciliation still apply. The next interval starts at the committed time without catch-up. An invalid account or failed transaction leaves the tick unchanged. Other trades can still put spot outside the observer's range.

For a gross mint of `g` base units and prior carry `r`, credit `floor((g + r) / 10)` to the treasury and keep `(g + r) % 10` as the next carry. Working liquidity receives the rest.

## Treasury trades

Tag 0 sells pending X above 95% of the filtered running high. Tag 1 buys X at or below 80% of that high and burns the measured output. Each requires a fresh publication and has a separate 900-second cooldown. The [keeper](../../keeper/README.md#damm-v2-instructions) supplies no amount.

The first successful buy fixes a budget of accounted proceeds for 24 quarter-hour turns. Distribute remainder lamports to the earliest turns. Try the minimum of this turn's share, accounted proceeds, unspent budget and depth. Sales start at the lesser of pending X and depth.

For either trade, try the capped input first. If it fails, bisect between zero and the rejected input. A passing quote keeps the root in range and returns positive output after fees, at least 99% of the fee-adjusted filtered quote rounded up and at most 1% of active output inventory. Rounding can hide valid fills. If no probe passes, the instruction returns `Custom(4)` without consuming a turn or cooldown.

A successful smaller buy consumes the turn and charges only the measured spend. Future shares stay fixed. Missed turns do not stack. Unspent proceeds remain booked for the next budget.

## Verification

Use the [offline builder](../release/build_sbf.py) with the [published inputs](../../docs/testing.md#reproduce-the-mainnet-binaries). Recipe `rebase-v5-sbf-3` includes zero padding in the 231,864-byte router and 94,608-byte observer payloads. Compare both payloads and `build.json` across independent builds. The [finalization record](../../config/deployment.json) confirms both upgrade authorities were removed without changing the payloads.

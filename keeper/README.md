# Permissionless keeper

[Protocol rules](../docs/protocol.md) · [Release manifest](#release-contract) · [Instruction layout](#damm-v2-instructions) · [Tests](../docs/testing.md)

The keeper reads Solana state, checks the eligible actions and simulates an unsigned transaction. A separate operator can sign the verified transaction with an ordinary fee payer. No team key, stake or pool position is needed to call the four maintenance instructions.

| Call | What the program checks |
| --- | --- |
| `observe` | Pool state, observation timing and the history used to publish a filtered price |
| `reprice` | Settlement clock, price history, working inventory and the resulting liquidity |
| `sale` | Price, pending treasury tokens, cooldown, quote and depth |
| `buy` | Drawdown, accounted SOL proceeds, burn budget, cooldown, quote and depth |

The router and observer enforce their own rules on-chain. If all keepers stop submitting transactions, no new observations or settlements happen until another caller resumes. A stale window needs fresh observations before settlement can resume.

## Operating guide

Use Python 3.12 with [solders 0.29.0](requirements.txt) from the repository root. For a reviewed release, set `KEEPER_RPC_URL` to a trusted HTTPS mainnet endpoint and `KEEPER_MANIFEST_SHA256` to the independently authenticated SHA-256 of the exact manifest bytes. The examples use `$Manifest` for the path and `$PayerAddress` for a funded on-curve public address. Supply no signing material.

```powershell
python -B -m keeper --config $Manifest --payer $PayerAddress --once --dry-run
python -B -m keeper --config $Manifest --payer $PayerAddress --watch --dry-run
python -B -m keeper --config $Manifest --payer $PayerAddress --watch --polls 10 --dry-run
python -B -m keeper --config $Manifest --payer $PayerAddress --action observe --prepare
python -B -m keeper --config $Manifest --payer $PayerAddress --action reprice --prepare
```

**Watch.** V5 polls immediately. `--watch` runs until interrupted with Ctrl+C. Add `--polls N` for exactly N attempts, including the first poll and any failures. Without `--watch`, the keeper polls once. Each gap uses a fresh uniform integer draw from **50 through 70 seconds inclusive**. The local monotonic clock measures the interval from the previous poll's start, so RPC time counts toward the delay. If a poll misses its deadline, the keeper waits a full interval from completion and skips the missed wake. There is no fixed interval override for v5.

**Checks on each wake.** The default `--action auto` reads one confirmed bank, checks whether an observation is due and screens settlement, sale and buyback independently. An explicit action selects only that candidate. The randomness only schedules local wakeups. Any payer can settle when **chain Clock ≥ last committed tick + 120 seconds**, subject to feed and account checks. A delayed settlement accrues at most 300 seconds. Sale and buyback have independent cooldowns.

**Warmup and gaps.** Auto can simulate `observe` on initialized accounts once 30 seconds have elapsed since the last sample, including during the first 15 minutes. A gap over 90 seconds restarts the window on the next confirmed observation. An empty or stale publication blocks price-dependent actions while sampling continues. Polling and simulation alone never advance the on-chain sampler or tick.

**External signer sequence.** When observation and settlement are both due, confirm `observe` first. Then read a fresh bank, check the new publication, raw observations and tick, and re-simulate `reprice` before signing it. Discard the earlier settlement bytes. The unsigned CLI builds candidates from the same snapshot and simulates them independently. Simulations can run at later slots. A watch can repeat candidates. Verify program IDs, writable accounts, tag, costs, state and expiry independently.

Each poll prints JSON with the ABI, slot, Clock time, filtered price and peak, prior peak, mint reference, `eligibleAt`, candidates, failures and any idle reason. `eligibleAt` is the earliest chain timestamp for settlement. It can pass during warmup. Observation candidates include `signerGuidance` in the report. `--prepare` adds `unsignedTransactionBase64` only to successful simulations. Snapshot errors go to stderr. A watch starts a fresh poll after a failure. Exit codes are 0 for success, 1 for any failed poll or simulation, 2 for invalid options or configuration and 130 for Ctrl+C.

Treat integers as exact. Prices are lamports per whole X. X balances use millionths of a token and Y balances use lamports. For v5, `spot` is the current pool price, `activeX/Y` the full active inventory and `workingX/Y` the working position's withdrawable principal. `dustX/Y` are the tick's reinvestable balances. `untrackedX/Y` are extra working-account deposits. `economicSupply` includes accrued unpaid rewards and holder-burn reconciliation at bank time. `burnFloorX` is that supply divided by 1,000 and rounded up in base units. Fields appear only when the corresponding accounts were checked.

## Release contract

The v5 manifest is one JSON object with exactly these fields. The CLI requires `--version v5` by default. An explicit historical version must agree with its pinned manifest. There is no fallback. Loader pins and independent review of the compiled bindings are necessary because the public client cannot establish which addresses a custom program embeds from its ID alone.

| Field | Value |
|---|---|
| `cluster`, `abi` | `mainnet-beta`, `integrated-price520-v5` |
| `market`, `observer` | Router and observer program IDs. The keeper requires both programs to have no upgrade authority. |
| `x`, `pool` | Six-decimal classic SPL mint and customizable DAMM v2 X/wSOL pool |
| `launch`, `lpKey` | Reviewed Lean launch account and the inherited position NFT mint at bytes 712–743 of its finalized record. Both are required base58 public keys. |
| `fee_wallet` | Deposit fee recipient for collision checks only. Never queried or included in the transaction |
| `code` | Object with exactly `market`, `observer`, `cp`. Values are lowercase SHA-256 hex of loader-v3 ProgramData from byte 45 to the end, including padding |
| `cp_authority` | DAMM upgrade authority public key, or JSON null for immutable code |

The CLI rejects local fixture addresses. Check the [deployment record](../config/deployment.json) and verify the current ProgramData bytes and authorities on-chain before preparing a manifest.

The [transport](rpc.py) verifies mainnet genesis, reads programs, ProgramData and accounts in one confirmed batch and checks Clock against the context slot. The two sale pins let the keeper fetch the inherited accounts in that same batch. Each subsequent poll enforces a nonregressing minimum slot. The endpoint sees the payer and simulated bytes and can fabricate responses. Program hashes, upgrade authorities and simulation are point-in-time checks.

Each transaction must fit the legacy 1,232-byte limit and contains one zero signature, a compute limit and one keeper instruction. The runner simulates twice with signature verification and blockhash replacement disabled, checks block height against expiry and exports only the final simulated bytes. V5 settlement keeps **1,400,000 CU** because a simulated skip can become a full rebalance. Treasury sales and buys retain 600,000 CU so a new quote can use a longer search. Other operations use measured CU plus 20% rounded up within the ceiling. No priority fee is added. Routine observation expects no CPI. First-time account creation requires the System Program and is separate from polling.

## Lean launch and custody

The keeper pins the [SOL custom split release](https://github.com/Lean-Client/lean-launch/blob/main/SPLIT.md) at `9NEgTJH6AD3deyLiWstiSPJ81whV5FArjpXXmkV83fbs` in code. It requires a frozen loader-v3 program and checks the [registered](https://github.com/Lean-Client/lean-launch/blob/main/scripts/fair-launch-releases.json) 68,152-byte ELF against SHA-256 `2e1c6ebdf14be80d924cc9d1a64f765898ba0b77d45dd5bee89496a3b53661ab`. Any remaining loader padding must be zero. The router hash in the manifest must match the protocol digest at offset 504 of the sale record.

Every poll, including observation during warmup, checks the [744-byte Lean record](https://github.com/Lean-Client/lean-launch/blob/main/web/INTERFACE.md#3-accounts) against the manifest. [Sale validation](launch.py) requires the Lean owner, `LLAUNCH1`, SOL quote, DAMM venue, finalized state 2, decimals 6/9, the reviewed X, pool and `lpKey`, a pro rata close, valid timing, accepted raise and claim totals, the router program and its canonical `mint` destination for both authority handovers. The keeper checks the unlocked NFT and selected fee terms in the record and validates the corresponding DAMM accounts.

- The contributor and pool amounts at offsets 224 and 232 must each be positive and sum to **100,000 X** (100,000,000,000 base units). The keeper sums the six allocation entries by kind and checks them against those amounts. Team and protocol token totals must be zero. The router creates empty custody at tag 6 and adopts the position at tag 3. It never mints the genesis supply.
- The report shows `launch`, `lpKey` and `acceptedLamports = min(raised, hard)`, which must reach the positive soft cap. Caps come from the sale. For the pinned protocol handover, `poolQuoteLamports = floor(accepted × 9500 / 10000)` and `leanFeeLamports = floor(accepted / 20)`. Separate floors can leave one lamport at the protocol PDA, shown in `protocolRoundingLamports`. Lean may route up to 16 lamports of venue remainder to buyback.
- [Bindings](protocol.py) derive the pool under `cpamdpZCGKUy5JxQXB4dcpGPiikHawvSWAd6mEn1sGG` from `cpool` and the mints sorted by descending bytes. The vault seeds are `token_vault`, mint, pool. Pool authority and event use `pool_authority` and `__event_authority`. Each 408-byte DAMM position derives from `position` and its own NFT mint.

| Role | NFT mint | Token-2022 holding account | Holder |
|---|---|---|---|
| Working | Router `position` PDA | DAMM `position_nft_account` PDA for that mint, 165 bytes | Router `lp` PDA |
| Passive | Lean `lpKey`, called `passive` in the role map | Associated token account derived from holder, Token-2022 and `lpKey`, 170 bytes with ImmutableOwner | Router `mint` PDA |

Both positions must be unlocked. Tag 3 leaves `floor(inherited L / 100)` passive and redeposits the rest into the working position subject to rounding. Lean does not record original L. The keeper checks whether the observed `passiveLiquidity` is consistent with the opening square root and the two original deposits. It inverts DAMM's rounded-up deposit equations allowing [Lean's settlement dust](https://github.com/Lean-Client/lean-launch/blob/ceab4d03d48d27b50e239faac96bb4fb71572347/LeanLaunch/Program.lean) of up to `floor(pool_x / 100000)` X base units and 16 lamports. Here `pool_x` is the pool allocation in base units from the finalized sale. Exact historical L requires the finalization transaction. Current working liquidity can change and unrelated LPs may join.

## DAMM v2 instructions

The observer's `price` and `observations` PDAs hold the feed and history. Other market PDA names below are their literal seeds.

The [builders](damm.py) use one byte of instruction data. Ordered account names below use `+` for writable. The only required signer is the fee payer. Only observation includes `payer` in its instruction metas. No passive position, depositor, transfer destination, bin, liquidity hint or caller-selected amount enters settlement.

| Action | Program and tag | Ordered metas |
|---|---|---|
| observe | Observer 0 | `payer+ price+ observations+ pool system` |
| sale | Market 0 | `book+ price treasury asset+ proceeds+ pool+ rx+ ry+ pool_authority event x+ y token cp` |
| buy | Market 1 | Sale metas followed by `farm+` |
| reprice | Market 2 | `tick+ price lp working-x+ working-y+ pool+ rx+ ry+ pool_authority event x+ y token cp workPosition+ workNFTAccount mint asset+ book+ observations farm+` |

**Tag 2 requires 21 accounts.** Include the observer's read-only `observations` PDA (303 bytes, `DAMMOBS1`) immediately before writable `farm` for every reprice, including burns and zero changes. Only `observe` writes history. Rebuild old 20-account transactions. The router rejects missing or invalid history, including a head timestamp that differs from the latest publication.

Both Lean finalization orders derive the same pool PDA. In SOL-only mode wSOL must be token B. The keeper accepts only matching mint and vault pairs at offsets 168–295, either `x y rx ry` or `y x ry rx`. The report sets `quoteFirst` to true for wSOL first. The instruction accounts above always stay in X/Y order. The keeper maps opening deposits, live inventory, recorded amounts and protocol fees into X/Y before checking custody and backing.

For the native Q64.64 square root `s`, the observer price in lamports per whole X is `floor(10^6 × s² / 2^128)` with X first or `floor(10^6 × 2^128 / s²)` with wSOL first. Both round once. Depth and swap screening follow the router's native A/B arithmetic. Selling X inputs A when X is first and B when wSOL is first. Buying X uses the opposite direction.

The [snapshot checks](accounts.py) cover executable pins, ownership, SPL mint authority, decimals, token state, wrapped backing and recorded balances. [DAMM checks](damm_state.py) require the enabled 1,112-byte layout 1 pool, a supported fixed or linear schedule, matching dynamic fee parameters, the selected collection mode and no compounding. Timestamp activation (byte 480 = 1) must equal Lean finalization time and be at or before the bank's Unix time. The opening square root at 152 must lie strictly between `4295048016` and `79226673521066979257578248091`. The live square root at 456 can move independently. The keeper uses the full range for inventory, depth and swap screening. It accepts positive observer samples below one million lamports per X. A spot below one lamport cannot produce a valid sample. Third-party liquidity counts toward trade depth. Fees and unsolicited transfers do not.

### Observations and settlement

`observe` requires initialized accounts. History stores the last sample timestamp at byte 8, raw head price at 16, window start at 24, count at 32 and up to thirty newest-first (u64 price, u8 seconds) records starting at 33. Each 30–90 second interval weights its left endpoint. The observer publishes the lower time-weighted median of the shortest suffix of complete intervals covering 900 seconds (900–989 seconds total). A gap over 90 seconds restarts the window and preserves the previous high and reference.

`reprice`, `sale` and `buy` require a publication at most 90 seconds old. The [filtered rates](../docs/protocol.md#supply-changes) give burns priority at a drawdown of at least 10% from the running high. Burn one tenth of the drawdown per six hours. At a 15% drawdown or deeper, the running high becomes the mint reference. Outside the burn region, mint one tenth of the gain above that reference per three hours, or 0.1% per six hours from 95% through 100% of the reference. Otherwise pause.

Tag 2 applies the full calculated mint or burn unless a check below skips it. Gross issuance goes 90% to working liquidity and 10% to the treasury, with fractional tenths carried between mints.

- **Mint only.** While the median lags a sell-off, skip the entire mint if current pool spot, the raw head (offset 16) and the left endpoint of the latest complete interval (offset 33) are **all ≤ 90% of the filtered running high**. One reading above the threshold clears this check. Raw samples cannot trigger a burn.
- **Burn only.** Skip if subtracting the full burn from redeemable working X or rounding the projected redeposit leaves less than `ceil(pre-burn economic supply / 1000)` base units. Equality passes. Dust and donations cannot rescue a short position.
- **Either direction.** Skip if `workingY + dustY` is zero except at the X-only endpoint (minimum root with X first, maximum with wSOL first). Separately, before moving liquidity or supply, skip the whole rebase if the solved post-swap spot rounds down outside `1..=u64::MAX` lamports per whole X.

**A skip still needs tag 2.** A committed skip records chain time and the processed high while preserving LP balances, SPL supply, dust and treasury carry. Farm accrual and reconciliation still apply. Recheck from the new timestamp without catch-up. A failed instruction leaves the tick unchanged. Trades can still take spot outside the observer's range.

### Treasury quotes

Sales and buys have independent 900-second cooldowns. The [polling checks](damm_state.py) use the native pool order. Depth caps input at the spot equivalent of 1% of active output inventory. For filtered price `P` in lamports per X and input `n` in the smallest input units, use the following limits. Let `r = (10⁹ − current fee numerator) / 10⁹`. Keep the fraction exact until the final rounding.

| Action | Price gate | First input `hi` | Minimum net output |
| --- | --- | --- | --- |
| Sell X | Above 95% of filtered high | `min(pending X, depth)` | `ceil(n × P × 99 × r / 100,000,000)` lamports |
| Buy X | At or below 80% of filtered high | `min(turn share, accounted proceeds, budget − spent, depth)` | `ceil(n × 1,000,000 × 99 × r / (P × 100))` X base units |

For SOL-only buys the curve receives `floor(n × r)`. For all output-fee trades the user receives `floor(gross × r)`. The keeper reads the timestamp schedule and DAMM volatility accumulator from the same snapshot as spot. Try `hi` first. A passing quote keeps the root in range and returns positive net output between the minimum and `floor(active output / 100)`, inclusive. On a miss, start at `lo = 0`. While `hi − lo > 1`, test `lo + floor((hi − lo) / 2)`. Raise `lo` on a pass and lower `hi` on a miss. Use the final `lo`. Rounding can hide valid fills, including whole-token sales. Zero suppresses the candidate. If the router finds no passing quote, it returns `Custom(4)` without consuming a turn or cooldown.

The router repeats the search at execution. The first successful buy snapshots proceeds for 24 quarter-hour turns, assigning extra lamports to the earliest turns. A smaller buy consumes that turn, debits only the actual spend and burns the measured X receipt. Later shares stay fixed. Missed turns do not stack. Unspent proceeds stay booked for the next budget.

### Offline v5 API

Use a single authenticated bank and a map from public keys to `solders.account.Account`. The offline caller verifies the finalized launch against both pins, programs, custody, budget, pool and fee payer. Use `keeper.accounts.Bank` for the complete polling checks. The direct builders validate the role map, action-specific feed and timing. The four-argument address helper supplies prelaunch build bindings only. Use the bank Clock for `now`. Use a different payer for settlement if desired.

```python
from keeper import damm

keys = damm.addresses(market, observer, x, payer, launch, lp_key)
keys["fee_wallet"] = excluded_wallet
due = damm.eligible_at(keys, accounts, now)
if now >= due and damm.read_feed(keys, accounts, now):
    wire = damm.unsigned(keys, accounts, now, blockhash, action="reprice")
    tx = damm.verify_unsigned(wire, keys, accounts, now, blockhash, action="reprice")
```

Use `tick`, `price` and `observations` for a settlement snapshot. The offline tag 2 builder reads tick and feed data and includes the history address. The polling client checks the history bytes. The router decides whether to skip at execution. For observation, include `price`, `observations` and `pool`. For swaps, the offline builder checks the filtered price gate. Check cooldowns, available funds and quotes separately with the polling client.

`damm.read_feed` returns an empty tuple before the first publication and rejects stale data. Use `Bank.snapshot("auto")` during warmup or after a gap. A missing farm blocks buy and reprice, but auto mode can still report observations, sales or no work. Verify the farm separately after adoption. Invalid inputs and altered transactions raise `keeper.protocol.Refused`.

## Integrated account checks

The v5 and v4 observers publish a 520-byte feed. Bytes 0–31 repeat the newest record's first four fields. Bytes 32–511 hold up to twelve newest-first records of five little-endian u64 values for time, price, running peak, prior peak and mint reference. Bytes 512–519 contain `ATHREF02` after publication. Only the unpublished feed is all zero. Each rate accrues from its publication forward. Settlement integrates up to 300 seconds since the last tick, discarding earlier exposure on a change between mint, pause and burn.

The market owns the PDAs below. Farm and book retain version 2 at byte 0. The tick version must match the selected ABI. Numbers are little endian. Offsets are in bytes.

| PDA | Length | Fields |
|---|---:|---|
| `farm` | 73 | Staked lamports at 1, last accrual at 9, u128 index at 17, issued at 33, remainder at 41, economic supply at 49, peak at 57, claimed at 65. All except the index are u64. |
| `tick` v5 | 34 | Version 5 at 0, u64 last settlement at 1, u64 processed peak at 9, u8 sale remainder (0–9) at 17, u64 working X dust at 18 and u64 working Y dust at 26. The previous 74-byte v5 layout is rejected. |
| `tick` v4 | 74 | Last settlement, high, treasury remainder, archived commitment and sub-bin carry. |
| `tick` v3 | 106 | Last successful tick time at 1 and consumed high at 9, both u64. Eleven upcoming gross u64 slices occupy bytes 17–104, earliest first. Byte 105 holds the treasury remainder (0–9). |
| `book` | 65 | Eight u64 values starting at 1. Pending sale, accounted proceeds, window start, budget, last buy interval plus one, spent, last sale time and last buy time. |

The [farm ledger](../programs/farm/README.md) includes unpaid emissions in economic supply. For buy and reprice, the keeper checks `claimed <= issued` and `SPL supply + (issued - claimed) <= economic supply <= peak`. A shortfall can reflect a holder burn. The router accrues rewards and reconciles that burn before calculating the amount. Unpaid rewards and the historical peak survive reconciliation.

# Community liquidity contract

The fixed 2% reBase / wrapped SOL DAMM v2 venue is separate from the router and the 1% pool. Meteora owns the pool account. The community program controls the initial and subsequent managed position NFTs through separate per-provider authorities. Each holder owns the economic rights to their entire position. External DAMM positions may coexist and earn their own share. They never enter this program's accounting. There is no protocol performance fee, admin instruction, shared balance, emission, reward token, delegated keeper, rebase or lock.

The first provider created the pool with their own deposit and chose its starting price. No one can enroll a pre-existing venue. A program record stores the first position authority that must match the pool creator. For every wallet the canonical record PDA is both the sole position authority and the positive payout clock. A second PDA serves as mint signer only when the Token-2022 position is created. Check identities, owners, executable programs, initialized state, liquidity, delegates and destination accounts. The signer boundary includes Meteora, a separate upgradeable program.

| Tag | Signer and effect |
|---|---|
| 0 | First provider creates venue and deposits, with chosen square root price, liquidity, maximum input per asset and deadline. |
| 1 | Provider opens or adds to their position. Exact liquidity, two maximum inputs and deadline. |
| 2 | Provider removes exact liquidity. Two minimum outputs and deadline. No claim clock check. |
| 3 | Anyone can trigger payment to the provider’s associated token accounts. Only the provider can sign for alternate accounts that they also own. First positive claim 300 seconds after opening, then at least 300 seconds from the previous successful claim. Empty claims cannot move the clock. |
| 4 | Provider closes a fully emptied, fully paid position and recovers available position rent. |

On initialization and position creation the wrapper limits the native SOL debit to the missing rent for the required accounts. Any excess SOL already in the wSOL vault address is excluded from the deposit delta.

On addition or removal the owner's token deltas balance the pool vault deltas and the pool and position change together by exactly the requested liquidity. Before resizing, book earned wSOL according to the pre-change position and pool checkpoint. Whole lamport fees owed equal pending plus floor of the wrapped fee-growth delta times the provider's liquidity divided by 2^128, saturated at the venue's u64 limit. After a successful claim only that amount leaves the vault. New liquidity cannot take previous fees. A failed postcondition reverts all instructions in the transaction.

## Build and verification

The [mainnet deployment](https://explorer.solana.com/tx/3cHU4kL3DrhwVRUuwRySK6LGywFN4rWQdymXTNQXZBRy215SgCNj8Bhdq5NyFW5nr6gZuhjSPm1z12XR1nLK6HWq) finalized at slot 486963688. The [first position](https://explorer.solana.com/tx/2159ZMunokSuYDXF4U7NsX3EaEYcXkcY7Uv3AZDcDgX65ydtuqoKqsG1wGtUzgFexNkYJzZEfcgbwnpKrcvsyTKK) opened at slot 486963776 with 1 SOL and 28.418371 reBase. Its owner can withdraw. The position is unlocked. The new program retained its upgrade authority at deployment. Web transactions stay disabled pending independent on-chain verification of immutability.

| Item | Value |
|---|---|
| reBase mint | `5tConchMtiR35zP76Vbz1uv8xoG5APhwchX36Cj8base` |
| DAMM v2 program | `cpamdpZCGKUy5JxQXB4dcpGPiikHawvSWAd6mEn1sGG` |
| Fixed fee configuration | `HQ6vW45Kug23h2A4LkyUqB4UFfGx4LqY1uZLLfQemEjU` |
| Community program | `H5vY6NAKZkAqwdyFPXZB5VGkYJEwHBw5DymQn6QYcnjQ` |
| Mainnet pool PDA | `3Pu6Nb3ZxKgngsVP5kuTbpjy48WuBQAKwBgdMVdAG6uG` |
| DAMM executable SHA-256 | `d4fc8fcaab6d71d1515be7350324d5b767ccc3a68d16fd272809503b79e3c72f` |
| Deployed wrapper SHA-256 | `f26e1b6e8ed86a1fbea5abbedeef1350136d706fe5dc6ec19fc85f501e8851d6` |

Run `python -B programs/community-lp/mainnet.py` to verify the finalized wrapper, DAMM, configuration, venue and vaults. Add `--require-frozen` to require that the wrapper has no upgrade authority. Use `preflight.py` only before pool creation.

The sBPF v3 deployment used 0.268750175 SOL of account rent and 0.0013984 SOL of transaction fees. A prior incompatible upload and buffer closure cost 0.0014734 SOL in fees. The buffer returned 0.288083275 SOL to its payer. Pool and position creation, the wSOL associated account and the seed transaction fee totaled 0.009930275 SOL beyond the seed. These figures describe this deployment only.

### Reproduce locally

The Rust workspace is standalone. Use Rust 1.100.1, the registered Solana toolchain `1.95.0-sbpf-solana-v1.57` targeting `sbpfv3-solana-solana` with its LLVM objcopy, Lean 4.36.0 and Python 3.12 with `solders==0.29.0`. Set `LEAN`, `OBJCOPY` and `PYTHON` to override tool paths. Populate the Cargo cache with `cargo fetch --locked --manifest-path programs/community-lp/Cargo.toml` on a fresh machine. The VM uses public config, authority and mint snapshots under tests, synthetic user balances and an exact binary digest. Supply the verified DAMM binary at `.local/damm-current-readonly.so` in the project root. For a fresh mainnet copy, dump the DAMM program account with the Solana CLI and check the hash before testing. The script refuses changed bytes.

```sh
bash programs/community-lp/verify.sh
```

No wallet connection, mainnet execution, network requests or signing outside the in-memory VM occur in the verification script.

The final step rehearses a loader-v3 deployment in a clean local bank with throwaway signers, 800-byte writes and an exact-size program account. Reprice with `python -B tests/budget.py RATE BALANCE` from this directory. RATE is the current rent-exempt minimum for a zero-byte account divided by 128, and BALANCE is the payer's available lamports. The output separates the deploy debit, first-position setup, and provider wSOL account. Budget additionally for the pool initialization transaction fee and seed assets. The website's /lp route cannot prepare transactions until a matching immutable deployment is pinned and the pool exists. The initial deposit used the same instruction layout as the unsigned Python client.

The script checks format, Clippy, arithmetic tests and a locked SBF build. It checks every theorem with warnings as errors, checks axiom dependencies, executes signed transactions in LiteSVM and runs Lean on the resulting account transitions. Generated artifacts are `.local/community_lp.so` and `.local/CommunityReplay.lean`. The generated `.local/community-lp-snapshot.json` also lets the web tests check the two simulated provider balances and fee previews against DAMM account bytes. The trace and snapshot contain public test wallet identities and observed amounts only. The test suite also checks rejects for each substituted account and compares pre/post account contents on failures, excluding transaction fees.

### Payout and client behavior

The 2% is the swap fee. DAMM takes its protocol allocation first. The pinned configuration allocated 20% of that fee to Meteora on a test buy. A 1 SOL buy produced 0.016 SOL for LPs before rounding. With two positions providing 25% and 75% of total liquidity, the payouts were 0.003999999 and 0.011999999 wSOL. Fee shares follow active liquidity at each swap, including positions managed directly through DAMM. There is no guaranteed yield or minimum volume.

Each wallet has one managed position. The caller pays transaction costs. A public claim settles all accrued fees to the provider’s associated wrapped SOL account, with no caller bounty. Claims do not run on a timer. Anyone may submit a claim once eligible. Unclaimed fees persist. Adding or removing liquidity preserves already earned fees and the timer. A full withdrawal preserves the clock until closure. Reopening starts a new five-minute wait. Principal can be withdrawn independently of that timer. Removal returns the token mix at execution, subject to the owner's limits. It can return less value than holding the assets separately.

Use [client.py](client.py) with a verified deployment address. The builder never signs or sends. Deposits use the user's two SPL accounts, with reBase in millionths and wSOL in lamports. Prepare wrapped SOL before depositing. Use idempotent ATA setup before a claim if either account is missing, including after unwrapping. The payer covers any new rent. Accounts with an existing delegate or separate close authority must be cleared by their owner before use. If an associated token account has changed owners, the provider can use `owner_exit` with two separate, initialized token accounts they control for reBase and wSOL. This requires their signature for both withdrawal and claim. The website uses associated accounts only. The beneficiary can unwrap the proceeds after settlement. No keeper or backend holds withdrawal rights.

The deposit quote rounds token requirements up. Withdrawal rounds down. Use bounded maximum deposits, minimum withdrawals and short Unix deadlines. Every opening, increase and nonzero remainder must be at least 2 × 2^64 raw liquidity units. This keeps at least one asset above DAMM's zero-output rejection at every valid price. A withdrawal of the entire position may leave zero liquidity. Call close only after withdrawing and settling outstanding fees. DAMM rules on any future external incentives may also affect closure.

| Custom error | Meaning |
|---|---|
| 1 | Less than 300 seconds elapsed |
| 2 | No payable lamports |
| 3 | Limit, liquidity or close condition failed |
| 4 | Post-transfer accounting mismatch |
| 5 | Expired quote |
| 6 | Unwithdrawable dust remainder |

### What the checks establish

[Lean Client accepted the fee accounting and withdrawal authorization proof](https://leanclient.app/proofs/e07335841e5d0b16b43883b7f13b8b82b7d9998d4e252bd2b3b8b19802d28d13) for the deployment hash above. The [submitted statement and solution](proofs/directory) cover the mathematical model. Five runtime calls remain unmodeled. The receipt does not certify the compiled program or constitute an external audit.

[Community.lean](proofs/Community.lean) verifies arithmetic, cumulative fee conservation across successive operations, timing and authorization rules of the model. The replay compares observed state transitions and payouts against the model for the exercised transactions. It assumes authentic accounts, the runtime's signer checks and the specified venue behavior. The conservation theorem assumes the venue updates its fee index according to the model and its total active liquidity covers the tracked positions.

The program has no privileged withdrawal, pause, recovery or fee-setting instruction. Deployment under an upgradeable loader would still give its upgrade authority control over future code. Verify the final on-chain bytes and remove that authority before representing the wrapper as immutable. The external DAMM program has its own upgrade authority. A change to its behavior, layout or availability can affect deposits, withdrawals and claims. Rehearse again if its binary changes. No change is made to the original rebase working position or its safeguards.

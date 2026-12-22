# Superseded mainnet release · dbff8e7

These records identify the previous router, observer and mint. They provide no evidence for the [replacement build](../../build.json) or any sale. Use the [archived source and build guide](https://github.com/rebasedag/rebase-protocol/tree/dbff8e75baaba3b23b3d6b83d494be7b979d7f0e) to reproduce this release.

The [build inputs](mainnet.json), [account map](accounts.json), [deployment record](deployment.json) and [token metadata](token-metadata.json) are unchanged from that revision. The old Lean Directory entries were for the [router](https://leanclient.app/p/HxfTvwGHNXTeZL91YRoJ13LseDE5M4bHdxZSK7s7V2Ya/mainnet-beta) and [observer](https://leanclient.app/p/3afQXVZFfYapdw8wvbC8ueHZJFJZnJEf9md6jFhmM8cs/mainnet-beta).

## Deployment and finalization

[Both programs were finalized](https://explorer.solana.com/tx/2L1n2JWvNTSEsWyKchnX5o9VRjesB8YXyoX4WdWCXBVLf3KQNGT3NcrpoLPNqx16J7taWCfHM3xJLRqLUZwUUXfH) at slot 484,337,082. The historical `upgrade_authority_at_deployment` field records the signer at the last code upgrade. The latest `finalization.upgrade_authorities` values are both null. This transaction left the token mint authority unchanged.

See [deployment.json](deployment.json) for the latest recorded program slots, hashes and authority information. The [mint transaction](https://explorer.solana.com/tx/yZbq86VpoUdv3CP2KnjhvrAaXaG3facbpGdt8Ps7EKPgJaKuZDHJHU1LJYGtPYyPPgQmsVWp76xTaxxX1jSktQW) issued 100,000 [reBase](https://explorer.solana.com/address/2ZBXLa8ystgZ6rzNR2RJYWyDXLWXGnxmfcbrjengbase) to the launching wallet. The [sale and handover](https://github.com/rebasedag/rebase-protocol/blob/dbff8e75baaba3b23b3d6b83d494be7b979d7f0e/docs/protocol.md#launch-and-handover) are separate steps.

| Program | Initial deployment slot | Program ID |
| --- | ---: | --- |
| Router and farm | [484065196](https://explorer.solana.com/tx/3Gh5qpSAmrjWzxS8g2RhDHKMeLEdBa2fCXwsUvGJRv7qkbnuNC8ozMVvFzB7C9e4Bo9Fk5cU34h81G5tKUcdUaw9) | [`HxfTvwGHNXTeZL91YRoJ13LseDE5M4bHdxZSK7s7V2Ya`](https://explorer.solana.com/address/HxfTvwGHNXTeZL91YRoJ13LseDE5M4bHdxZSK7s7V2Ya) |
| Observer | [484062342](https://explorer.solana.com/tx/2ibBzKsQGKKCfB2N18pB5iDXdVEJKk5g4vYEd69t27dJzuJRsdWmp4ZC8nQ6UdEMSPbPQiHJNWsRybhbDS51m2ZB) | [`3afQXVZFfYapdw8wvbC8ueHZJFJZnJEf9md6jFhmM8cs`](https://explorer.solana.com/address/3afQXVZFfYapdw8wvbC8ueHZJFJZnJEf9md6jFhmM8cs) |

To check a program, read its loader account, follow the ProgramData pointer and verify the deployment slot and authority. Hash every byte after the 45-byte header with SHA-256, including any trailing zeros. Compare the result with the deployment record and an [independent build](https://github.com/rebasedag/rebase-protocol/blob/dbff8e75baaba3b23b3d6b83d494be7b979d7f0e/docs/testing.md#reproduce-the-mainnet-binaries) of the corresponding release.

## Historical build outputs

The [finalized deployment](deployment.json) matches both outputs below. The router takes 231,864 bytes. The observer uses 86,272 bytes plus 8,336 trailing zero bytes because the loader increased its allocation by 10,240 bytes. Lean checks the entire payload.

| File | Bytes | SHA-256 |
| --- | ---: | --- |
| `market.so` | 231,864 | `31b44792676757b718ce5644d5a30668eb42a3750eda071477617e6f80a0eebd` |
| `observer.so` | 94,608 | `53ef56079f57c06502e882eb6b03b5fb3709cd665c6971a9388c8cd2baa98588` |
| `build.json` | 5,120 | `e0a114c73fb696097749988187c20b4df451e20b6426caab35e417e354f28e53` |

`build.json` records the seven address bindings, recipe, tool and source hashes, and both payload hashes. For an on-chain comparison, hash the full ProgramData payload starting at byte 45. Check the [deployment record](deployment.json) for the latest recorded status. The table describes the build outputs only.

## Historical Lean model proofs

The [router](https://explorer.solana.com/tx/5sUbYUx3BUqeJFa3oqiXwzHhFXfjDnfDd7B2zhMoTzu432BzHvzxrLzcCGmebR98iYQnWSsUkLoePFqjBwsvsyrn) and [observer](https://explorer.solana.com/tx/EXWAQYDkn6YqWq1uWzjHmGW79KeCGYHT37mMoNk95frwGvbhNvtdhaZf7rLRemTBKsBrXcux9USprLdLD1vwmMP) were upgraded, then [permanently finalized together](https://explorer.solana.com/tx/2L1n2JWvNTSEsWyKchnX5o9VRjesB8YXyoX4WdWCXBVLf3KQNGT3NcrpoLPNqx16J7taWCfHM3xJLRqLUZwUUXfH). Both accounts had no upgrade authority at slot 484,337,087. Their complete program bytes matched the public builds before and after finalization. Lean Client matched each attached payload to its mainnet program. The packages use the [public sources](https://github.com/rebasedag/rebase-protocol/tree/c02745ef64a1030e026459c6c11d026976f3283a) with the observer padded to its on-chain allocation. The builder at this revision applies that padding automatically.

| Lean Client receipt | Statements, solutions and assumptions |
| --- | --- |
| [Observer](https://leanclient.app/proofs/6dda65e7af11f17ecc4a7d5c77422d16bad445d09c58ff5ab015e2c56c1f4635) | [Price conversion, time-weighted median and ATH confirmation](https://github.com/rebasedag/rebase-protocol/tree/323b66a877754f4ef07bc56340f92bf0aa044d6f/proofs/observer) |
| [Rates](https://leanclient.app/proofs/2bfc90ee016438762383f08e9cd5c801d2c556d609e6d6f4df07596574f4997f) | [Expansion, contraction, elapsed time and rounding](https://github.com/rebasedag/rebase-protocol/tree/323b66a877754f4ef07bc56340f92bf0aa044d6f/proofs/rates) |
| [Settlement and treasury](https://leanclient.app/proofs/bf153d2d63757a933aaa00c32fe82acfce4193d06bfe41bb75c6d1288e50bdca) | [Price checks, skipped settlements, inventory, sales and buybacks](https://github.com/rebasedag/rebase-protocol/tree/323b66a877754f4ef07bc56340f92bf0aa044d6f/proofs/router) |
| [Farm and handover](https://leanclient.app/proofs/54213d851d0f1af9c178c24c033fb54014feb36127a1b575e6920dc7ccc357fb) | [Flexible allocations, original LP handover, accrual and withdrawals](https://github.com/rebasedag/rebase-protocol/tree/323b66a877754f4ef07bc56340f92bf0aa044d6f/proofs/farm) |

For a historical replay, run this command at [revision 323b66a](https://github.com/rebasedag/rebase-protocol/tree/323b66a877754f4ef07bc56340f92bf0aa044d6f) using Lean 4.36.0. The current branch contains the replacement models.

```sh
python3 -B proofs/replay.py "$(lean --print-prefix)/bin/lean" observer rates router farm
```

Each proof applies to its mathematical model under the listed assumptions. Matching program bytes identify the release. The receipts do not establish equivalence to the Rust or sBPF implementation. Solana runtime calls, external venues and economic outcomes require separate review.

The final padded binaries passed 16 adoption scenarios with SOL-only fees and 12 additional fee configurations. The handover matrix used 40 SOL and four contributor allocations (10%, 51.28%, 58%, 60%). Each allocation covered no trade, a buy, a sale and both trades before adoption.

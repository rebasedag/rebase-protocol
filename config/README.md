# Mainnet addresses

[Protocol](../docs/protocol.md) · [Build and test](../docs/testing.md#test-with-the-published-addresses) · [Keeper manifest](../keeper/README.md#release-contract)

The [mainnet config](mainnet.json) contains four public keys used at compile time. The [account map](accounts.json) shows where the programs expect to find the pool, custody accounts and price history. These files are for building and checking the programs. They are neither proof of deployment nor deposit instructions.

| Build input | Role |
| --- | --- |
| `market` | The router executable, including the farm and treasury logic |
| `observer` | The price observer executable |
| `x` | The six-decimal classic SPL reBase mint |
| `fee_wallet` | The fixed recipient for the optional deposit fee. It has no program authority. |

The [binding helper](../programs/bindings.py) also calculates the Meteora DAMM v2 pool and the vaults for reBase and wrapped SOL. These seven addresses feed the two program builds.

The router fixes the LP fee recipient in [the claim instruction](../programs/treasury/src/lp_fees.rs). The recipient can receive trading fees but cannot move the positions. Pool fee rates come from Lean and the live DAMM pool.

## Deployment record

[Both programs were finalized](https://explorer.solana.com/tx/2L1n2JWvNTSEsWyKchnX5o9VRjesB8YXyoX4WdWCXBVLf3KQNGT3NcrpoLPNqx16J7taWCfHM3xJLRqLUZwUUXfH) at slot 484,337,082. The historical `upgrade_authority_at_deployment` field records the signer at the last code upgrade. The latest `finalization.upgrade_authorities` values are both null. This transaction left the token mint authority unchanged.

See [deployment.json](deployment.json) for the latest recorded program slots, hashes and authority information. The [mint transaction](https://explorer.solana.com/tx/yZbq86VpoUdv3CP2KnjhvrAaXaG3facbpGdt8Ps7EKPgJaKuZDHJHU1LJYGtPYyPPgQmsVWp76xTaxxX1jSktQW) issued 100,000 [reBase](https://explorer.solana.com/address/2ZBXLa8ystgZ6rzNR2RJYWyDXLWXGnxmfcbrjengbase) to the launching wallet. The [sale and handover](../docs/protocol.md#launch-and-handover) are separate steps.

| Program | Initial deployment slot | Program ID |
| --- | ---: | --- |
| Router and farm | [484065196](https://explorer.solana.com/tx/3Gh5qpSAmrjWzxS8g2RhDHKMeLEdBa2fCXwsUvGJRv7qkbnuNC8ozMVvFzB7C9e4Bo9Fk5cU34h81G5tKUcdUaw9) | [`HxfTvwGHNXTeZL91YRoJ13LseDE5M4bHdxZSK7s7V2Ya`](https://explorer.solana.com/address/HxfTvwGHNXTeZL91YRoJ13LseDE5M4bHdxZSK7s7V2Ya) |
| Observer | [484062342](https://explorer.solana.com/tx/2ibBzKsQGKKCfB2N18pB5iDXdVEJKk5g4vYEd69t27dJzuJRsdWmp4ZC8nQ6UdEMSPbPQiHJNWsRybhbDS51m2ZB) | [`3afQXVZFfYapdw8wvbC8ueHZJFJZnJEf9md6jFhmM8cs`](https://explorer.solana.com/address/3afQXVZFfYapdw8wvbC8ueHZJFJZnJEf9md6jFhmM8cs) |

To check a program, read its loader account, follow the ProgramData pointer and verify the deployment slot and authority. Hash every byte after the 45-byte header with SHA-256, including any trailing zeros. Compare the result with the deployment record and an [independent build](../docs/testing.md#reproduce-the-mainnet-binaries) of the corresponding release.

## Which address holds the LP?

The [account map](accounts.json) distinguishes three roles.

| Field | Purpose |
| --- | --- |
| `authority_and_lp_recipient` | Router PDA with seed `mint`. On successful settlement it receives both mint authority and the original LP position NFT. |
| `lp` | Router PDA with seed `lp`. It holds the working position NFT after adoption. |
| `position` | Mint of the working position NFT. The inherited position has a different mint. |

The field `mint` in the account map identifies the reBase token itself. The literal seed `mint` derives its authority. No keeper needs the authority's private key. The router signs for its PDAs when executing the permitted instructions.

## Check the configuration

With the [Python requirements](../keeper/requirements.txt) installed, run from the repository root.

```sh
python -B programs/bindings.py --addresses config/mainnet.json
python -B programs/handover.py --addresses config/mainnet.json
python -B -m unittest keeper.test_mainnet
```

These commands derive addresses locally. They do not contact RPC or read wallet keys.

The launch account (`launch`) and the original position NFT mint (`lpKey`) are set by the actual sale and its finalization. A keeper also needs the verified executable hashes and DAMM upgrade authority in a separate [runtime manifest](../keeper/README.md#release-contract). Do not substitute the working NFT mint for `lpKey`.

## Token metadata

[Metadata JSON](token-metadata.json) matches the [IPFS object](https://gold-persistent-loon-459.mypinata.cloud/ipfs/bafkreih3byskyozzqlszpd7dsh5us5s3cznzlacjn5z2goulfdxk7qcrte) linked from the classic SPL mint through Metaplex. The mint has six decimals and no freeze authority. The launching wallet holds the initial mint and metadata update authorities.

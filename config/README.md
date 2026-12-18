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

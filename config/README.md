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

The [public build record](build.json) pins the seven values, the compiler and tools, the source files and both full payload hashes. The LP fee recipient is a separate constant in [the claim instruction](../programs/treasury/src/lp_fees.rs). It can receive trading fees without controlling either position.

## Release status

The [mainnet deployment record](deployment.json) matches the [replacement build](build.json). The [finalization transaction](https://explorer.solana.com/tx/2cfM5RSsDra2FDm3voGEGjZ7nJuEcnyk579G4RwWGRTgHN5GBM5XC3JQPC3FZzCQgCtsKHZYe7MdhLSXYVdGXa8m) removed both upgrade authorities at slot **484,348,360**. Verification at slot **484,348,367** found both authorities null and both payloads unchanged. The historical `upgrade_authority_at_deployment` fields describe the initial deployments.

| Event | Finalized transaction slot | Account |
| --- | ---: | --- |
| Observer deployment | [484346565](https://explorer.solana.com/tx/45KFyeFocEeeU6cecoriHY6aM3utnow8TyoNcTbZVWjnRDF9B3nK1fMmmrzbviXiQnubyKi9dFMhxBkNoVDwJ41Q) | [Observer ProgramData](https://explorer.solana.com/address/8xUtijG2ZFcYDrS7Tn4nUGiFfjgNZ4aBBq5WrJEAiKPK) |
| Router deployment | [484347611](https://explorer.solana.com/tx/3aUSj34ikp6ib41JR5NmwH9DWks2MJHMUC6hgG5jPU7ssmVmzKHpX5hpUHiWLuWCF9Pj3wQWYBtR8ZWxvdD4FwJo) | [Router ProgramData](https://explorer.solana.com/address/CMMZxtpivu32GYjcpZKz6dFL8qNdRRcE16u1k7uuUfDk) |
| Mint and metadata creation | [484347710](https://explorer.solana.com/tx/44pNhsLofgwH8RZW9ejEKfzTYpizxUVs7t9NvDVYsgLxjWB3TGu1Da9S6cMWWFLzG5KrCh6sjCaEABqvM14B9ZbD) | [reBase mint](https://explorer.solana.com/address/5tConchMtiR35zP76Vbz1uv8xoG5APhwchX36Cj8base) |
| Destination rent and token account setup | [484347784](https://explorer.solana.com/tx/2TCZZjhpFMqKF8PgLLtD9Y6QVYYXadAJasK2NwibHkZbCoXPm2J8QhwSv3C9LETkbEBTa3p68pXxT4w9uvT74tVm) | [Router mint PDA](https://explorer.solana.com/address/C4jVR8mWY2Fqvz59V9Qik4kDw8ziZwibW6ruqiN7T9d6) and [its token account](https://explorer.solana.com/address/6A5UzNs8PTVBb5JnzjkTzooUp1yNmLSSoesPeAkxWS77) |
| Both upgrade authorities removed | [484348360](https://explorer.solana.com/tx/2cfM5RSsDra2FDm3voGEGjZ7nJuEcnyk579G4RwWGRTgHN5GBM5XC3JQPC3FZzCQgCtsKHZYe7MdhLSXYVdGXa8m) | [Router](https://explorer.solana.com/address/3KJ6NJxvb9oWT5xQ4XnNhnYfXVZ6QiMqztf1KV3nxfZN) and [observer](https://explorer.solana.com/address/9r6KKsvm1iubwQgDKstKQqyZJxXr7KYA9MvAPBvAb1R) |

The [mint and setup receipts](mint.json) record preparation only. The sale, mint authority handover, LP adoption and farm activation require separate evidence. The [superseded record](superseded/dbff8e7/README.md) identifies the prior programs and mint.

To check a deployment, follow each executable’s loader-v3 ProgramData pointer and verify the program ID, deployment slot and upgrade authority. Hash all bytes after the 45-byte header, including trailing zeros. Compare both the length and SHA-256 with an [independent build](../docs/testing.md#expected-build-outputs). The keeper requires both programs to have no upgrade authority.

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

The map lists both supported Lean programs, `lean_split_damm` and `lean_instant_damm`. Neither is a sale address. A [runtime manifest](../keeper/README.md#release-contract) must identify the reviewed sale (`launch`), the original NFT mint (`lpKey`) from its finalized record, the launcher (`leanProgram`, required for Instant), executable hashes and the DAMM upgrade authority. Never use the working NFT mint as `lpKey`.

## Token metadata

The [Metaplex account](https://explorer.solana.com/address/3nt5XWDokEjYK3qY8Y3GH95kttAbnQeURG6xa7SERUHE) for [this mint](https://explorer.solana.com/address/5tConchMtiR35zP76Vbz1uv8xoG5APhwchX36Cj8base) has **mutable metadata**. The [recorded URI](https://gold-persistent-loon-459.mypinata.cloud/ipfs/bafkreih3byskyozzqlszpd7dsh5us5s3cznzlacjn5z2goulfdxk7qcrte) identifies the [metadata JSON](token-metadata.json) by its content hash. The previous mint used the same JSON. Identify the token by its mint address.

Removing the programs’ upgrade authorities does not change the SPL mint authority or lock the metadata. The [handover](../docs/protocol.md#launch-and-handover) requires the router’s `mint` PDA to receive mint authority and the original unlocked position.

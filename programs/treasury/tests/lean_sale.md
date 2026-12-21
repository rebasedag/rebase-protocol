# Lean SOL launch fixtures

[lean_sale.py](lean_sale.py) provides the LiteSVM fixture and seven standalone tests.
[replacement_launch.py](replacement_launch.py) also exercises Instant. The tests use disposable keys and make
no network calls. The fixture expects local binaries in the TEMP directory.

## Lab integration

Load the router in the supplied VM. Call this before router tags 6 and 3.

```python
import lean_sale

sale = lean_sale.launch(vm, MARKET, X, buyer=self.user)
received = lean_sale.addresses(vm, sale)
```

- `sale` is the 744-byte launch account's public key. The optional fourth
  argument `payer` is a funded disposable launcher Keypair. Omitting it creates
  a new one. The keyword `recipient` defaults to the router's `[b"mint"]` PDA.
- `buyer` can be omitted. When supplied, only its public key is used. The
  disposable contributors claim, then transfer all 10,000 X by SPL
  TransferChecked to that buyer's classic ATA. Preserve the ATA in Lab.
- `received` contains `sale`, `pool`, `rx`, `ry`, `passive` (fresh NFT mint at
  launch offset 712), `passivePosition`, `passiveNFTAccount` (the mint PDA's
  170-byte Token-2022 ATA), `sqrt_price` and `liquidity`. The last two are
  read from the pool at call time. The original DAMM NFT account is empty.
- `--quote-first` works from either `lean_sale.py` or `damm_vm.py`. On import,
  `lean_sale.QUOTE_FIRST` selects wSOL as token A and X as token B. Lean
  Finalize receives `quoteFirst=1`, the vaults in A/B order and liquidity
  calculated from the reordered amounts. The default is X first. In both
  modes `rx` is the X vault and `ry` is the wSOL vault. The returned
  `sqrt_price` is DAMM's native Q64.64 square root of B/A.
- `accepted` is in lamports and defaults to 51,280,000,000. The helper uses
  temporary soft and hard caps of half and twice the input, no wallet limit,
  one day of notice and a one-day sale. These values apply only to the fixture.
  It changes only the Clock timestamp, ending at 1,800,000,000.

The VM supplies the empty classic mint at X, wrapped SOL mint, disposable SOL
balances and a local copy of the public address table layout. The launcher
mints 100,000 X with six decimals and retains mint authority until Announce.
The next transaction creates the launch account and vault, then executes SPL
`SetAuthority` immediately followed by Lean Announce. The fixture checks
authority, supply and absence of freeze authority before and after. Announce
pins the SHA-256 of the frozen router ProgramData after its 45-byte header.
Finalize transfers mint authority and the position NFT to the same mint PDA.
`launch()` returns before adoption. The standalone handover test uses
[Lab](damm_vm.py) to execute tags 6, 3 and 2 on the local router.

## Reproduce locally

Use the [local build instructions](../../../docs/testing.md).
The [Split release](https://github.com/Lean-Client/lean-launch/blob/main/SPLIT.md)
identifies program `9NEgTJH6AD3deyLiWstiSPJ81whV5FArjpXXmkV83fbs`.
The [interface](https://github.com/Lean-Client/lean-launch/blob/main/web/INTERFACE.md)
defines the instruction accounts. The [manifest](https://github.com/Lean-Client/lean-launch/blob/ceab4d03d48d27b50e239faac96bb4fb71572347/build/SPLIT-SHA256SUMS)
pins the [published Lean executable](https://raw.githubusercontent.com/Lean-Client/lean-launch/ceab4d03d48d27b50e239faac96bb4fb71572347/build/lean_launch_split_damm.so).
The [Lean release registry](https://github.com/Lean-Client/lean-launch/blob/main/scripts/fair-launch-releases.json)
lists Split and Instant. Check their IDs against [the public map](../../../config/accounts.json).
Cache the external fixtures in `TEMP`. For Instant, `REBASE_INSTANT_ELF` may point to an
absolute path instead. The tests check hashes even for programs already installed in the VM.

| TEMP file | SHA-256 |
|---|---|
| `lean_sale_split_damm.so` | `2e1c6ebdf14be80d924cc9d1a64f765898ba0b77d45dd5bee89496a3b53661ab` |
| `lean_sale_instant_damm.so` | `7932bffd0748c69e1a39a0348690b999986f8455687b3d9998437777e7720792` |
| `rebase-dammv2-1214.so` | `967ff9fb161eec2e62f66d2c899100739fb747c445f697b8625c86b31b9a2022` |

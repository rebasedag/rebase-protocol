"""Emit only compile-time public addresses for a matched pair of v5 binaries.

No RPC, signing or deployment. --rehearse uses disposable off-curve program
addresses. They cannot be installed by a live-cluster payer.
"""
import argparse
from pathlib import Path
from hashlib import sha256
import json
import sys
from solders.pubkey import Pubkey

sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from keeper.protocol import CP, TOKEN_2022, SYSTEM, WSOL, LOADER, pda, damm_addresses, unique_fields


def dummy_keys():
    def pub(label):
        for i in range(512):
            key = Pubkey.from_bytes(sha256(f"rebase-test-{label}-{i}".encode()).digest())
            if key.is_on_curve():
                return key
        raise RuntimeError("missing fixture identity")
    return dict(market=pda(SYSTEM,b"rebase-damm-rehearsal-router"),
                observer=pda(SYSTEM,b"rebase-damm-rehearsal-price"),
                x=pub('mint'),fee_wallet=pub('fee'))


def keys_for_build(raw=None):
    if raw is None:
        roles=dummy_keys()
    else:
        source=json.loads(raw,object_pairs_hook=unique_fields)
        if not isinstance(source,dict) or set(source)!={'cluster','market','observer','x','fee_wallet'} or source.pop('cluster')!='mainnet-beta':
            raise ValueError('expected four mainnet public addresses and cluster')
        roles={k:Pubkey.from_string(v) for k,v in source.items()}
        if any(not v.is_on_curve() or len(set(bytes(v)))<2 for v in roles.values()):
            raise ValueError("placeholder or invalid public identity")
        if any(v in dummy_keys().values() for v in roles.values()):
            raise ValueError("test binding")
    k=damm_addresses(roles['market'],roles['observer'],roles['x'],roles['fee_wallet'])
    if any(a in (TOKEN_2022, LOADER) for a in k.values()):
        raise ValueError("reserved address")
    return dict(ROUTER=k['market'],OBSERVER=k['observer'],X=k['x'],FEE_WALLET=roles['fee_wallet'],
                POOL=k['pool'],VAULT_X=k['rx'],VAULT_Y=k['ry'])


if __name__=='__main__':
    parser=argparse.ArgumentParser(description=__doc__)
    group=parser.add_mutually_exclusive_group(required=True)
    group.add_argument('--rehearse',action='store_true')
    group.add_argument('--addresses',type=Path)
    args=parser.parse_args()
    for name,value in keys_for_build(None if args.rehearse else args.addresses.read_bytes()).items():
        print(f'REBASE_{name}={value}')

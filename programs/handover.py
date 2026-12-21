"""Offline Lean handover checks. Supply independently verified mainnet pins.

Review the last two resolved instructions before signing, then the observed sale
after confirmation. Neither check authenticates an export, inspects earlier
instructions, verifies executable bytes or simulates a transaction.
"""
import argparse
from dataclasses import asdict
import json
from pathlib import Path
import sys
from struct import Struct, iter_unpack, unpack_from
import warnings

from solders.account import Account
from solders.instruction import AccountMeta, Instruction
from solders.compute_budget import set_compute_unit_limit
from solders.pubkey import Pubkey

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from keeper.damm_state import POOL_TAG, FeeTerms, position
from keeper.protocol import (ATA, CP, LEAN, LEAN_INSTANT as INSTANT, LOADER, SYSTEM, TOKEN,
                             TOKEN_2022, WSOL, Refused, damm_addresses, damm_pool,
                             inherited_position, pda, unique_fields)
from programs.bindings import keys_for_build

PREPARE = 'payer+ tick+ book+ farm+ working-x+ working-y+ asset+ proceeds+ x+ y mint token system'
ADOPT = ('tick+ price lp+ working-x+ working-y+ pool+ rx+ ry+ pool_authority event '
         'x+ y token cp workPosition+ workNFTAccount+ mint asset+ book+ position+ launch '
         'passivePosition+ passiveNFTAccount t22 system farm+')
# https://github.com/Lean-Client/lean-launch/blob/main/scripts/fair-launch-releases.json
# Only the two mainnet DAMM v2 SOL builds. Never infer the release from timing.
RELEASES = {LEAN: 'Split', INSTANT: 'Instant'}

# Historical binaries only. The caller supplies the reviewed replacement digest.
LAUNCH_SUPPLY = 100_000 * 10**6
ORIGINAL_ROUTER = bytes.fromhex('69117f3751144e77b2de207e50481c063ef33e9982f07ed595adb1590b3b9a3a')
FLEX_V3_ROUTER = bytes.fromhex('0d9e60b0fd274103ddc92303f8ebec9f0e266ab1758f330c456a8b3a68b93fec')
FROZEN_ROUTER = bytes.fromhex('31b44792676757b718ce5644d5a30668eb42a3750eda071477617e6f80a0eebd')
FEE_LAYOUT = Struct('<BBHQQQHHHII')
STATIC_FEES = FeeTerms(0, 0, 0, 3_000_000, 0, 0, 0, 0, 0, 0, 0)


def check(ok, why):
    if not ok:
        raise ValueError(why)


def decode_fees(raw):
    """Lean Announce[198:240] / launch[602:644], in keeper FeeTerms order."""
    check(len(raw) == FEE_LAYOUT.size, 'wrong DAMM fee length')
    try:
        return FeeTerms(*FEE_LAYOUT.unpack(raw))
    except Refused as exc:
        raise ValueError(str(exc)) from exc


def _announcement_data(ix):
    d = ix.data
    check(ix.program_id in RELEASES and len(d) in (304, 312) and d[0] == 0,
          'expected official Split or Instant DAMM v2 SOL Announce')
    return d


def announcement_fees(ix):
    """Read fees only. Use validate_escrow_handoff for the authority transfer."""
    return decode_fees(_announcement_data(ix)[198:240])


def _legacy_checks(digest, program, terms):
    """Explain incompatibility with earlier executables, including the frozen v5."""
    if digest not in (ORIGINAL_ROUTER, FLEX_V3_ROUTER, FROZEN_ROUTER):
        return
    reasons = []
    if program != LEAN:
        reasons.append('Instant launcher (requires Split)')
    if terms['fill'] == 1:
        reasons.append('stop at cap / first come (requires pro rata)')
    buyers, pool = terms['contributors'], terms['pool_tokens']
    if not (buyers and pool and buyers + pool == LAUNCH_SUPPLY and
            not terms['team'] and not terms['protocol'] and terms['pool_bps'] == 9500):
        reasons.append('token allocations or pool share')
    if digest == ORIGINAL_ROUTER and buyers != LAUNCH_SUPPLY // 10:
        reasons.append('original router only supports 10/90')
    if digest != FROZEN_ROUTER and terms['fees'] != STATIC_FEES:
        reasons.append('legacy router only supports static 30 bp in both tokens')
    check(not reasons, 'frozen router cannot adopt ' + ', '.join(reasons))


def _allocations(entries):
    totals = [0] * 5
    for kind, amount in entries:
        check(kind < len(totals) and (kind or not amount), 'invalid allocation entry')
        totals[kind] += amount
    return dict(zip(('contributors', 'pool_tokens', 'team', 'protocol'), totals[1:]))


# https://github.com/Lean-Client/lean-launch/blob/main/web/INTERFACE.md#3-accounts
# Announce[196:304] is copied verbatim to Launch[600:708].
def _handover(program, sale, router, mint, expected_hash, mode, protocol, seed, terms):
    dest, bump = Pubkey.find_program_address([b'mint'], router)
    check(mode == bytes([1, 0, 4, bump]) and seed == b'mint'.ljust(32, b'\0'),
          'wrong mint authority handover')
    check(protocol[:32] == bytes(router), 'wrong router')
    check(len(expected_hash) == 32 and any(expected_hash) and protocol[32:] == expected_hash,
          'different ProgramData digest')
    check(terms[0] in (0, 1), 'unknown fill mode')
    check(terms[1] == 1 and terms[44:76] == bytes(dest), 'expected unlocked LP to mint PDA')
    check(not any(terms[76:]), 'expected empty AMM config for DAMM v2')
    auth, bump = Pubkey.find_program_address([b'auth', bytes(sale)], program)
    return dict(release=RELEASES[program], program=program, sale=sale, mint=mint,
                router=router, sha256=expected_hash.hex(), destination=dest,
                authority=auth, bump=bump, escrow=pda(ATA, auth, TOKEN, mint),
                fill=terms[0], fees=decode_fees(terms[2:44]))


def review_announcement(ix, router, mint, expected_hash, *, now=None):
    """Inspect one resolved Announce. Amounts are raw, window is as encoded.

    Instant (0, duration) starts at execution. A provided chain time is for
    display only. Lean enforces the sale terms. This checks router compatibility.
    """
    d, metas = _announcement_data(ix), ix.accounts
    check(len(metas) == 10, 'unexpected announcement accounts')
    keys = [a.pubkey for a in metas]
    sale, owner, source, escrow, x, auth, token, team, program, data = keys
    check(len(set(keys)) == len(keys) - (team == owner) and ix.program_id not in keys,
          'aliased announcement account')
    check(all(m.is_signer for m in metas[:2]) and
          all(not m.is_signer or m.pubkey == owner for m in metas[2:]),
          'sale signature requirements')
    check(all(metas[i].is_writable for i in (0, 2, 3)) and
          not any(metas[i].is_writable for i in (5, 6, 8, 9)), 'wrong announcement privileges')
    check(x == mint and token == TOKEN and program == router and data == pda(LOADER, router),
          'wrong mint, token program or protocol')
    info = _handover(ix.program_id, sale, router, mint, expected_hash, d[42:46],
                     d[100:164], d[164:196], d[196:304])
    check((auth, d[1]) == (info['authority'], info['bump']), 'escrow authority')
    check(escrow == info['escrow'] and source == pda(ATA, owner, TOKEN, mint),
          'unexpected token source or escrow')
    start, end, soft, hard, pool_bps = unpack_from('<5Q', d, 2)
    check(start or ix.program_id == INSTANT, 'zero start requires Instant')
    limit = int.from_bytes(d[304:], 'little')
    check(len(d) == 304 or limit, 'empty wallet limit suffix')
    info.update(launcher=owner, team_recipient=team, window=(start, end), soft=soft,
                hard=hard, pool_bps=pool_bps, wallet_limit=limit,
                **_allocations(iter_unpack('<BQ', d[46:100])))
    if now is not None:
        info['notice_seconds'] = start - now if start else 0
    _legacy_checks(expected_hash, ix.program_id, info)
    return info


def review_handoff(instructions, router, mint, expected_hash, *, now=None):
    """Check the final two resolved instructions in one message, in order."""
    check(len(instructions) >= 2, 'missing SPL handoff')
    transfer, announce = instructions[-2:]
    info = review_announcement(announce, router, mint, expected_hash, now=now)
    check(transfer.program_id == TOKEN and transfer.data == bytes([6, 0, 1]) + bytes(info['authority'])
          and [a.pubkey for a in transfer.accounts] == [mint, info['launcher']]
          and transfer.accounts[0].is_writable and transfer.accounts[1].is_signer,
          'expected SPL mint authority to this sale escrow before Announce')
    return info


def compare_terms(info, **expected):
    """Return owner-only differences as (expected, observed), in raw units."""
    check(expected.keys() <= info.keys(), 'unknown field in expected terms')
    # Compare an immediate draft to the actual execution time without treating
    # time spent in a wallet as a change of terms.
    window = expected.get('window')
    if window is not None:
        start, end = window
        if not start and 'announced' in info and info['release'] == 'Instant':
            start, end = info['announced'], info['announced'] + end
        expected['window'] = (start, end)
    return {k: (value, info[k]) for k, value in expected.items()
            if value is not None and value != info[k]}


def _destination(info, expected):
    differences = compare_terms(info, **expected)
    if differences:
        warnings.warn(f'Owner terms differ (expected, observed) {differences}', stacklevel=3)
    return info['destination']


def validate_announcement(ix, router, mint, expected_hash, *, now=None, **expected):
    """Return the mint PDA. Optional owner comparisons are advisory."""
    return _destination(review_announcement(ix, router, mint, expected_hash, now=now), expected)


def validate_escrow_handoff(instructions, router, mint, expected_hash, *, now=None, **expected):
    """As above, also require the adjacent SPL SetAuthority in the same message."""
    return _destination(review_handoff(instructions, router, mint, expected_hash, now=now), expected)


def validate_sale_account(sale, account, router, mint, expected_hash, *, lp_key=None):
    """Check a solders Account against independent pins. State 1 is not settlement.

    Supply lp_key to require a finalized record with that exact position NFT.
    The record names the receipt. Check the actual custody with validate_snapshot.
    """
    check(account and account.lamports and not account.executable and account.owner in RELEASES,
          'expected official Split or Instant sale owner')
    d = account.data
    check(len(d) == 744 and d[:8] == b'LLAUNCH1' and d[9:11] == bytes([0, 3])
          and d[11] in (1, 2) and d[12:16] == bytes([6, 9, 0, 0])
          and not any(d[80:112] + d[468:472] + d[708:712]), 'invalid SOL DAMM v2 sale')
    check(d[16:48] == bytes(mint), 'wrong sale mint')
    info = _handover(account.owner, sale, router, mint, expected_hash, d[464:468],
                     d[472:536], d[568:600], d[600:708])
    check(d[8] == info['bump'] and d[48:80] == bytes(info['escrow']), 'wrong sale escrow')
    check(d[536:568] == bytes(info['destination']), 'wrong mint destination')
    announced, start, end, deadline, soft, hard = unpack_from('<6Q', d, 176)
    buyers, pool_tokens, team = unpack_from('<3Q', d, 224)
    pool_bps, protocol = unpack_from('<QQ', d, 448)
    # Fixed wallet limit occupies two discontiguous padding words.
    limit = int.from_bytes(d[356:360] + d[372:376], 'little')
    info.update(state='announced' if d[11] == 1 else 'finalized',
                launcher=Pubkey.from_bytes(d[112:144]), team_recipient=Pubkey.from_bytes(d[144:176]),
                announced=announced, window=(start, end), deadline=deadline,
                soft=soft, hard=hard, wallet_limit=limit, pool_bps=pool_bps,
                contributors=buyers, pool_tokens=pool_tokens, team=team, protocol=protocol)
    _legacy_checks(expected_hash, account.owner, info)
    if d[11] == 1:
        check(not any(d[320:352] + d[712:744]) and lp_key is None, 'sale not finalized')
    else:
        pool, nft = damm_pool(mint), Pubkey.from_bytes(d[712:744])
        check(d[320:352] == bytes(pool), 'wrong DAMM pool')
        check(nft not in (SYSTEM, mint, pool, sale, router, info['destination'])
              and (lp_key is None or nft == lp_key), 'wrong LP receipt mint')
        info.update(pool=pool, **inherited_position(info['destination'], nft))
    return info


def validate_snapshot(snapshot, router, mint, expected_hash, *, lp_key=None):
    """Read a keys/accounts export with base64 RPC accounts, all from one bank.

    Require sale and mint, plus escrow while announced or pool, passive,
    passivePosition and passiveNFTAccount after settlement.
    """
    from keeper.accounts import Bank

    check(isinstance(snapshot, dict) and isinstance(snapshot.get('keys'), dict)
          and isinstance(snapshot.get('accounts'), dict), 'expected keys/accounts snapshot')
    keys = {k: Pubkey.from_string(v) for k, v in snapshot['keys'].items()}
    rows = snapshot['accounts']
    bank = Bank(None, keys, snapshot.get('slot'), rows)
    owner = Pubkey.from_string(rows['sale']['owner'])
    try:
        raw = bank.read('sale', owner, 744)
        account = Account(rows['sale']['lamports'], raw, owner)
        info = validate_sale_account(keys['sale'], account, router, mint, expected_hash, lp_key=lp_key)
        announced = info['state'] == 'announced'
        authority = info['authority'] if announced else info['destination']
        x = bank.read('mint', TOKEN, 82)
        check(keys['mint'] == mint and x[:36] == b'\1\0\0\0' + bytes(authority)
              and x[44:50] == bytes([6, 1, 0, 0, 0, 0]), 'wrong mint or authority')
        if announced:
            check(keys['escrow'] == info['escrow'], 'wrong escrow address')
            keys['authority'] = authority
            bank.asset('escrow', 'mint', 'authority')
        else:
            for role in ('pool', 'passive', 'passivePosition', 'passiveNFTAccount'):
                check(keys.get(role) == info[role], f'wrong or missing {role}')
            pool = bank.read('pool', CP, 1112)
            # DAMM Pool.creator binds the sale address and its actual owner.
            check(pool[:8] == POOL_TAG and pool[648:680] == bytes(info['authority']),
                  'wrong DAMM pool creator')
            a, b = bytes(mint), bytes(WSOL)
            check(pool[168:232] in (a + b, b + a), 'wrong DAMM pool mints')
            keys.update(pool_authority=pda(CP, b'pool_authority'), destination=authority)
            position(bank, 'passive', 'passive', 'destination')
        return info
    except Refused as exc:
        raise ValueError(str(exc)) from exc


def check_destination(keys, snapshot, rent_zero):
    """Require a rent-funded destination even when estimated SOL proceeds are zero."""
    dest = keys['mint']
    account = snapshot.get(dest)
    check(account and account.owner == keys['system'] and not account.executable
          and not account.data and account.lamports >= rent_zero > 0,
          'prefund the empty issuer PDA to rent exemption before Announce')
    wallet = snapshot.get(pda(ATA,dest,TOKEN,keys['x']))
    check(wallet and wallet.owner == TOKEN and not wallet.executable and len(wallet.data)==165
          and wallet.data[:64]==bytes(keys['x'])+bytes(dest) and wallet.data[108]==1
          and not any(wallet.data[72:76]+wallet.data[129:133]), 'prepare issuer X ATA')


def setup_instruction(keys, tag):
    """Return an unsigned instruction for a verified sale. The caller pays network fees."""
    check(tag in (3,6), 'unexpected setup tag')
    roles = dict(keys,t22=TOKEN_2022)
    layout = PREPARE if tag==6 else ADOPT
    metas = [AccountMeta(roles[r.rstrip('+')],r=='payer+',r.endswith('+')) for r in layout.split()]
    check(len(set(a.pubkey for a in metas))==len(metas), 'aliased setup account')
    return Instruction(keys['market'],bytes([tag]),metas)


def lp_rent(minimum_balance):
    """Read current rent for the work mint, receipt, position and residual PDA."""
    rents = [minimum_balance(size) for size in (465,165,408,0)]
    check(all(isinstance(r,int) and r>0 for r in rents), 'missing current on-chain rents')
    return sum(rents)


def setup_instructions(keys, tag):
    """Use one unsigned transaction per stage. Fund the LP before stage 3."""
    return [set_compute_unit_limit(400_000), setup_instruction(keys,tag)]


def public_plan(path):
    ids = keys_for_build(path.read_bytes())
    # A distinct fourth address is required for the role map. It is not a payer here.
    keys = damm_addresses(ids['ROUTER'],ids['OBSERVER'],ids['X'],ids['FEE_WALLET'])
    dest = keys['mint']
    return dict(cluster='mainnet-beta', lean_split_damm=str(LEAN), lean_instant_damm=str(INSTANT),
                router=str(ids['ROUTER']),observer=str(ids['OBSERVER']),mint=str(ids['X']),
                fee_wallet=str(ids['FEE_WALLET']),destination_seed='mint',
                authority_and_lp_recipient=str(dest),recipient_x_ata=str(pda(ATA,dest,TOKEN,ids['X'])),
                **{k:str(keys[k]) for k in ('pool','rx','ry','lp','position','workPosition',
                                             'workNFTAccount','asset','proceeds','treasury',
                                             'book','farm','tick','price','observations','working-x','working-y')})


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument('--addresses', type=Path, help='derive public roles only')
    mode.add_argument('--instructions', type=Path, help='ordered JSON array of resolved solders Instruction objects')
    mode.add_argument('--sale', type=Path, help='base64 keys/accounts snapshot, including mint and custody')
    parser.add_argument('--router')
    parser.add_argument('--mint')
    parser.add_argument('--sha256', help='verified router ProgramData payload hash, including padding')
    parser.add_argument('--lp-key', help='require finalized sale and this NFT mint')
    parser.add_argument('--expected', type=Path, help='optional JSON terms for an advisory comparison')
    args = parser.parse_args(argv)
    if args.addresses and any((args.router, args.mint, args.sha256, args.expected)):
        parser.error('--addresses only derives public roles')
    if args.lp_key and not args.sale:
        parser.error('--lp-key requires --sale')
    try:
        if args.addresses:
            print(json.dumps(public_plan(args.addresses), indent=2))
            return
        if not (args.router and args.mint and args.sha256):
            parser.error('supply independent --router, --mint and --sha256 pins')
        pins = Pubkey.from_string(args.router), Pubkey.from_string(args.mint), bytes.fromhex(args.sha256)
        data = json.loads((args.instructions or args.sale).read_bytes(), object_pairs_hook=unique_fields)
        if args.instructions:
            check(isinstance(data, list), 'expected an instruction array')
            info = review_handoff([Instruction.from_json(json.dumps(ix)) for ix in data], *pins)
        else:
            lp_key = Pubkey.from_string(args.lp_key) if args.lp_key else None
            info = validate_snapshot(data, *pins, lp_key=lp_key)
        info['fees'] = asdict(info['fees'])
        info['fill_name'] = ('pro rata', 'stop at cap')[info['fill']]
        if args.expected:
            expected = json.loads(args.expected.read_bytes(), object_pairs_hook=unique_fields)
            # A previous JSON report has base58 strings for all public keys.
            info.update({k: str(v) for k, v in info.items() if isinstance(v, Pubkey)})
            info['differences'] = compare_terms(info, **expected)
        print(json.dumps(info, indent=2, default=str))
    except (ValueError, TypeError, KeyError, Refused, OSError) as exc:
        parser.error(str(exc))


if __name__ == '__main__':
    main()

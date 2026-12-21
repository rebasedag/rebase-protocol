"""Offline public-key helpers. No RPC, signing, posting or keypair access."""
import argparse
import json
from pathlib import Path
import sys
from struct import Struct, unpack_from

from solders.instruction import AccountMeta, Instruction
from solders.compute_budget import set_compute_unit_limit
from solders.pubkey import Pubkey

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from keeper.damm_state import FeeTerms
from keeper.protocol import ATA, LEAN, LOADER, TOKEN, TOKEN_2022, Refused, damm_addresses, pda
from programs.bindings import keys_for_build

PREPARE = 'payer+ tick+ book+ farm+ working-x+ working-y+ asset+ proceeds+ x+ y mint token system'
ADOPT = ('tick+ price lp+ working-x+ working-y+ pool+ rx+ ry+ pool_authority event '
         'x+ y token cp workPosition+ workNFTAccount+ mint asset+ book+ position+ launch '
         'passivePosition+ passiveNFTAccount t22 system farm+')
LAUNCH_SUPPLY = 100_000 * 10**6
# The first mainnet executable can only adopt one split. Never green-light
# different terms against those bytes, even while preparing its replacement.
ORIGINAL_ROUTER = bytes.fromhex('69117f3751144e77b2de207e50481c063ef33e9982f07ed595adb1590b3b9a3a')
# The subsequent flex-v3 deployment accepts more splits but still checks static 30 bp.
FLEX_V3_ROUTER = bytes.fromhex('0d9e60b0fd274103ddc92303f8ebec9f0e266ab1758f330c456a8b3a68b93fec')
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


def announcement_fees(ix):
    """Read validated fee fields only. Use validate_announcement for the other sale terms."""
    d = ix.data
    check(ix.program_id == LEAN and len(d) in (304, 312) and d[0] == 0, 'wrong Split SOL release')
    return decode_fees(d[198:240])


def validate_announcement(ix, router, mint, expected_hash, *, soft, hard, wallet_limit=0,
                          now=None, window=None, fees=None):
    """Validate the decoded Lean instruction only. Caps and limit are in lamports.

    Pass fees=FeeTerms(...) to require the exact selected terms. Otherwise read
    the announcement's validated fees. This does not validate sibling token,
    escrow or wallet instructions. Inspect the full message and simulate before
    signing anything.
    """
    d = ix.data
    selected = announcement_fees(ix)
    if fees is not None:
        check(selected == fees, 'different DAMM fee terms')
    if expected_hash in (ORIGINAL_ROUTER, FLEX_V3_ROUTER):
        check(selected == STATIC_FEES, 'legacy router only supports static 30 bp in both tokens')
    check(len(ix.accounts) == 10, 'unexpected announcement accounts')
    sale, owner, source, escrow, x, auth, token, _, program, data = [m.pubkey for m in ix.accounts]
    check(x == mint and token == TOKEN and program == router and data == pda(LOADER,router),
          'wrong mint, token program or protocol')
    check(sale != owner and all(a.is_signer for a in ix.accounts[:2]), 'sale signature requirements')
    check((auth,d[1]) == Pubkey.find_program_address([b'auth',bytes(sale)],LEAN), 'escrow authority')
    check(escrow == pda(ATA,auth,TOKEN,x) and source == pda(ATA,owner,TOKEN,x),
          'unexpected token source or escrow')
    start, end = unpack_from('<QQ',d,2)
    check(0 < start < end <= 2**64 - 1 - 172800 and end-start <= 2592000, 'invalid duration')
    if now is not None:
        check(86400 <= start-now <= 2592000, 'invalid notice')
    if window is not None:
        check((start,end)==window, 'wrong contribution window')
    check(0 < soft <= hard and unpack_from('<QQQ',d,18) == (soft,hard,9500), 'caps or pool share')
    check((len(d)==304 and wallet_limit==0) or
          (len(d)==312 and 10_000_000 <= wallet_limit <= hard and
           int.from_bytes(d[304:],'little') == wallet_limit), 'wallet limit')
    dest, bump = Pubkey.find_program_address([b'mint'], router)
    check(d[42:46] == bytes([1,0,4,bump]) and d[100:132] == bytes(router)
          and d[164:168] == b'mint', 'wrong mint authority handover')
    check(len(expected_hash)==32 and d[132:164]==expected_hash, 'different ProgramData digest')
    parts = [0]*5
    for i in range(6):
        kind, amount = unpack_from('<BQ',d,46+9*i)
        check(kind <= 4 and (kind or not amount), 'unknown allocation')
        parts[kind] += amount
    _, contributors, pool, team, protocol = parts
    check(contributors > 0 and pool > 0 and contributors + pool == LAUNCH_SUPPLY
          and team == protocol == 0, 'wrong token split')
    if expected_hash == ORIGINAL_ROUTER:
        check(contributors == LAUNCH_SUPPLY // 10, 'original router only supports 10/90')
    check(d[196:198] == bytes([0,1]) and d[240:272] == bytes(dest),
          'expected pro rata, unlocked NFT to issuer')
    check(not any(d[272:304]), 'expected empty AMM config for DAMM v2')
    return dest


def validate_escrow_handoff(instructions, router, mint, expected_hash, **terms):
    """Check the authority step and its immediately following Announce in one message.

    Check all preceding instructions separately. No execution or signatures here.
    """
    check(len(instructions) >= 2, 'missing SPL handoff')
    transfer, announce = instructions[-2:]
    dest = validate_announcement(announce,router,mint,expected_hash,**terms)
    owner, auth = (announce.accounts[i].pubkey for i in (1,5))
    check(transfer.program_id == TOKEN and transfer.data == bytes([6,0,1])+bytes(auth)
          and [a.pubkey for a in transfer.accounts]==[mint,owner]
          and transfer.accounts[0].is_writable and transfer.accounts[1].is_signer,
          'expected SPL mint authority to this sale escrow before Announce')
    return dest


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
    return dict(cluster='mainnet-beta', lean_split_damm=str(LEAN),
                router=str(ids['ROUTER']),observer=str(ids['OBSERVER']),mint=str(ids['X']),
                fee_wallet=str(ids['FEE_WALLET']),destination_seed='mint',
                authority_and_lp_recipient=str(dest),recipient_x_ata=str(pda(ATA,dest,TOKEN,ids['X'])),
                **{k:str(keys[k]) for k in ('pool','rx','ry','lp','position','workPosition',
                                             'workNFTAccount','asset','proceeds','treasury',
                                             'book','farm','tick','price','observations','working-x','working-y')})


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--addresses', type=Path, required=True)
    args=parser.parse_args()
    print(json.dumps(public_plan(args.addresses), indent=2))

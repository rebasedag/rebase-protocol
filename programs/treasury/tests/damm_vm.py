"""Integrated DAMM v2 v5 SBF tests. All accounts are disposable, in LiteSVM only.

With --bound, REBASE_VM_DIR selects a local market.so and observer.so pair.
REBASE_FEE_CASE=lean selects Lean's SOL-only, dynamic 50% to 2% schedule.
"""
from hashlib import sha256
import json
import os
from pathlib import Path
import sys
from solders.account import Account
from solders.compute_budget import set_compute_unit_limit
from solders.instruction import AccountMeta, Instruction
from solders.keypair import Keypair
from solders.litesvm import LiteSVM
from solders.pubkey import Pubkey
from solders.transaction import Transaction
from solders.transaction_metadata import FailedTransactionMetadata

ROOT = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(ROOT))
from keeper import damm
from keeper.damm_state import decode_pool, swap_quote
from keeper.protocol import CP, TOKEN, TOKEN_2022, SYSTEM, pda
from programs.handover import setup_instruction

TEMP = Path(os.environ['TEMP'])
EPOCH = 1_800_000_000
UNIT = 10**6
SOL = 10**9
START = 100_000*UNIT
Q = 1 << 64
HIGH = 79226673521066979257578248091
MARKET = pda(SYSTEM, b"bungeefi-treasury-lab")
READER = Pubkey.from_bytes(bytes([77])*32)
X = Pubkey.from_bytes(bytes([73])*32)
FEE = Pubkey.from_bytes(bytes([51])*32)
ATA = Pubkey.from_string('ATokenGPvbdGVxr1b2hvZbsiqW5xWH25efTNsLJA8knL')


BOUND = '--bound' in sys.argv
REHEARSAL = '--rehearse' in sys.argv or BOUND
router_file = 'rebase-damm-v2.so'
observer_file = 'rebase-damm-observation.so'
if REHEARSAL:
    sys.path.insert(0,str(ROOT/'programs'))
    from bindings import dummy_keys, keys_for_build
    if BOUND:
        binding = keys_for_build((ROOT/'config'/'mainnet.json').read_bytes())
        MARKET, READER, X, FEE = (binding[k] for k in ('ROUTER','OBSERVER','X','FEE_WALLET'))
    else:
        roles=dummy_keys()
        MARKET, READER, X, FEE = (roles[k] for k in ('market','observer','x','fee_wallet'))
    prefix = 'rebase-bound-' if BOUND else 'rebase-rehearsal-'
    router_file, observer_file = prefix+'treasury.so', prefix+'observation.so'
    if BOUND and os.environ.get('REBASE_VM_DIR'):
        pair = Path(os.environ['REBASE_VM_DIR']).resolve(strict=True)
        router_file, observer_file = str(pair/'market.so'), str(pair/'observer.so')
    if BOUND:
        record = json.loads((ROOT/'config'/'build.json').read_bytes())
        if record['bindings'] != {k: str(v) for k, v in binding.items()}:
            raise ValueError('mainnet bindings differ from build record')
        for role, filename in (('market', router_file), ('observer', observer_file)):
            if sha256((TEMP/filename).read_bytes()).hexdigest() != record['elf_sha256'][role]:
                raise ValueError(f'{role} payload differs from build record')

def u(n, size=8):
    return n.to_bytes(size, 'little')


def pinned(name, digest):
    b = (TEMP/name).read_bytes()
    assert sha256(b).hexdigest() == digest
    return b


class Lab:
    def __init__(self, quiet=False, *, accepted=51_280_000_000, pre_adopt=None, claimed=False,
                 contributors=None, fees=None):
        self.quiet=quiet
        self.counts={}
        self.compute={}
        self.vm = vm = LiteSVM().with_transaction_history(0)
        self.user, self.payer = Keypair(), Keypair()
        user = self.user.pubkey()
        import lean_sale
        vm.add_program_from_file(MARKET,str(TEMP/router_file))
        if contributors is None:
            contributors = lean_sale.BUYERS
        self.fees = lean_sale.DEFAULT_FEES if fees is None else fees
        sale = lean_sale.launch(vm, MARKET, X, accepted=accepted, contributors=contributors,
                                buyer=self.user if claimed else None, fees=self.fees)
        received = lean_sale.addresses(vm,sale)
        self.reverse = lean_sale.QUOTE_FIRST
        k = self.k = damm.addresses(MARKET, READER, X, self.payer.pubkey(), sale, received['passive'],
                                    lean_program=vm.get_account(sale).owner)
        k2 = self.keys = dict(k, user=user, fee=FEE, stake=pda(MARKET,b'stake',user),
                            ux=pda(ATA,user,TOKEN,X),uy=pda(ATA,user,TOKEN,k['y']),t22=TOKEN_2022)
        self.clock(0)
        assert self.pool().fees == self.fees
        for role in ['user','payer','lp','fee']:
            vm.set_account(k2[role],Account(50*SOL,b'',SYSTEM))
        setup='payer+ tick+ book+ farm+ working-x+ working-y+ asset+ proceeds+ x+ y mint token system'
        vm.set_account(k['book'],Account(1,b'',SYSTEM))
        self.submit(setup_instruction(k,6),6)
        self.call(6,setup,fail='AccountAlreadyInitialized')
        assert vm.get_account(k['tick']).data==bytes([5])+bytes(33)
        assert self.read('x',36)==START and self.bal('working-x')==0
        assert self.bal('working-y')==0 and self.bal('proceeds')==0
        self.call(10,'user+ farm+ stake+ fee+ system',u(SOL)+u(500,2),fail='InvalidAccountData')
        rent=vm.minimum_balance_for_rent_exemption(165)
        for role,owner,mint,balance in [('ux','user','x',0),('uy','user','y',2_000_000*SOL)]:
            if claimed and mint=='x':
                assert self.bal('ux')==contributors
                continue
            tail = u(1,4)+u(rent)+bytes(44) if mint=='y' else bytes(56)
            raw=bytes(k[mint])+bytes(k2[owner])+u(balance)+bytes(36)+b'\x01'+tail
            vm.set_account(k2[role],Account(rent+(balance if mint=='y' else 0),raw,TOKEN))
        self.init_roles = ('tick+ price lp+ working-x+ working-y+ pool+ rx+ ry+ pool_authority event '
            'x+ y token cp workPosition+ workNFTAccount+ mint asset+ book+ position+ launch '
            'passivePosition+ passiveNFTAccount t22 system farm+')
        if pre_adopt:
            pre_adopt(self)
        root=self.sp()
        current=self.read('x',36)
        prior=(self.bal('rx'), self.bal('ry'))
        external=self.liq('pool')-self.liq('passivePosition')
        self.submit(setup_instruction(k,3),3)
        assert self.sp()==root and self.read('x',36)==current
        assert self.liq('passivePosition')==received['liquidity']//100
        assert self.liq('pool')==external+self.liq('passivePosition')+self.liq('workPosition')
        assert prior==(self.bal('rx')+self.read('tick',18),self.bal('ry')+self.read('tick',26))
        self.passive=vm.get_account(k['passivePosition'])
        self.call(3,self.init_roles,fail='InvalidAccountData')
        if quiet:
            assert self.read('farm',49)==current and self.read('farm',1)==0
            return
        self.call(10,'user+ farm+ stake+ fee+ system',u(SOL)+u(500,2))
        assert self.read('farm',1)==950_000_000 and vm.get_balance(FEE)==50*SOL+50_000_000
        self.exit()
        assert self.read('farm',1)==0 and self.bal('ux')==0

    def exit(self):
        self.call(11,'user+ farm+ stake+ x+ ux+ mint token')

    def clock(self,offset):
        c=self.vm.get_clock()
        self.now=c.unix_timestamp=EPOCH+offset
        c.epoch=1100 if REHEARSAL else 0
        c.epoch_start_timestamp=0
        c.slot=500_000_000+offset*2
        self.vm.set_clock(c)

    def read(self,role,offset,n=8):
        return int.from_bytes(self.vm.get_account(self.keys[role]).data[offset:offset+n],'little')

    def sp(self):return self.read('pool',456,16)
    def pool(self):return decode_pool(self.k,self.vm.get_account(self.k['pool']).data,self.now)
    def price(self):return Q**2*UNIT//self.sp()**2 if self.reverse else self.sp()**2*UNIT//Q**2
    def bal(self,role):return self.read(role,64)
    def liq(self,role):return self.read(role,360 if role=='pool' else 152,16)

    def snapshot(self,*extra):
        return {a:self.vm.get_account(a) for a in set([*self.keys.values(),*extra]) if a!=self.k['payer']}

    def submit(self,ix,label,fail=None,limit=1_400_000):
        signers=[self.payer]+([self.user] if self.user.pubkey() in {a.pubkey for a in ix.accounts if a.is_signer} else [])
        tx=Transaction.new_signed_with_payer([set_compute_unit_limit(limit),ix],self.payer.pubkey(),signers,self.vm.latest_blockhash())
        return self.execute(tx,label,fail)

    def execute(self,tx,label,fail=None):
        if fail:
            before=self.snapshot()
        assert len(bytes(tx))<=1232
        result=self.vm.send_transaction(tx)
        if isinstance(result,FailedTransactionMetadata):
            assert fail and fail in str(result.err()), (label,str(result.err()),'\n'.join(result.meta().logs()[-18:]))
            assert self.snapshot()==before
            return
        assert not fail,(label,fail)
        self.counts[label]=self.counts.get(label,0)+1
        self.compute[label]=max(result.compute_units_consumed(),self.compute.get(label,0))
        if not self.quiet and label!='observe': print(label,result.compute_units_consumed(),'CU',len(bytes(tx)),'bytes')
        return result

    def call(self,tag,layout,args=b'',fail=None):
        ix=Instruction(MARKET,bytes([tag])+args,[AccountMeta(self.keys[r.rstrip('+')],r in ('user+','payer+'),r.endswith('+')) for r in layout.split()])
        return self.submit(ix,tag,fail)

    def keeper(self,action,fail=None):
        block=self.vm.latest_blockhash()
        accounts={self.k[role]:self.vm.get_account(self.k[role]) for role in ('tick','price','pool','observations')}
        opts=dict(action=action)
        raw=damm.unsigned(self.k,accounts,self.now,block,**opts)
        tx=damm.verify_unsigned(raw,self.k,accounts,self.now,block,**opts)
        tx.sign([self.payer],block)
        return self.execute(tx,action,fail)

    def publish(self,p,h,r):
        rows=b''.join(u(self.now-i*60)+u(p)+u(h)+u(h)+u(r) for i in range(12))
        self.vm.set_account(self.k['price'],Account(10**7,rows[:32]+rows+b'ATHREF02',READER))
        history = b'DAMMOBS1' + u(self.now) + u(p) + u(self.now-900) + bytes([15])
        history += (u(p)+bytes([60]))*15
        self.vm.set_account(self.k['observations'],Account(10**7,history.ljust(303,b'\0'),READER))

    def trade(self,amount,sell=False):
        src,dst=('ux','uy') if sell else ('uy','ux')
        prior, received = self.bal(src), self.bal(dst)
        root, output = swap_quote(self.pool(), sell, amount)
        roles=['pool_authority','pool+',src+'+',dst+'+','rx+','ry+','x','y','user','token','token','cp','event','cp']
        if self.reverse:
            roles[4:8]=['ry+','rx+','y','x']
        data=bytes([65,75,63,76,235,91,91,136])+u(amount)+u(1)+bytes(1)
        ix=Instruction(CP,data,[AccountMeta(self.keys[r.rstrip('+')],r=='user',r.endswith('+')) for r in roles])
        self.submit(ix,'sell' if sell else 'buy')
        assert self.sp() == root and prior - self.bal(src) == amount
        assert self.bal(dst) - received == output > 0


    def observe(self,first=False):
        if first:
            self.vm.add_program_from_file(READER,str(TEMP/observer_file))
            ix=Instruction(READER,b'\x00',[AccountMeta(self.k[r],i==0,i<=2)
                     for i,r in enumerate(['payer','price','observations','pool','system'])])
            return self.submit(ix,'init observer')
        return self.keeper('observe')

    def outside(self):
        # One unrelated owner adds another 10% of the launch liquidity.
        nft=Keypair()
        self.keys.update(foreign=nft.pubkey(),outside=pda(CP,b"position",nft.pubkey()),
                         receipt=pda(CP,b"position_nft_account",nft.pubkey()))
        def ix(data,layout):
            return Instruction(CP,data,[AccountMeta(self.keys[r.rstrip('+')],
                r.rstrip('+') in ('user','foreign'),r.endswith('+')) for r in layout.split()])
        create=ix(bytes([48,215,197,153,96,203,180,133]),
               'user foreign+ receipt+ pool+ outside+ pool_authority user+ t22 system event cp')
        l=self.liq('pool')//10
        legs,limits=('uy+ ux+ ry+ rx+ y x', u(1000*SOL)+u(START)) if self.reverse else (
            'ux+ uy+ rx+ ry+ x y', u(START)+u(1000*SOL))
        add=ix(bytes([181,157,89,67,143,182,52,72])+u(l,16)+limits,
               'pool+ outside+ '+legs+' receipt user token token event cp')
        tx=Transaction.new_signed_with_payer([create,add],self.payer.pubkey(),
            [self.payer,self.user,nft],self.vm.latest_blockhash())
        self.execute(tx,'other LP')
        assert self.liq('outside')==l

    def settle(self,expected,skipped=False):
        before=self.read('x',36)
        market=self.sp()
        pending=self.bal('asset')
        carry=self.read('tick',17,1)
        principal=self.read('farm',1)
        working=self.liq('workPosition')
        treasury=self.bal('proceeds')
        result=self.keeper('reprice')
        assert self.read('x',36)==before+expected,(before,expected,self.read('x',36))
        assert self.bal('asset')==pending+(max(0,expected)+carry)//10
        assert self.read('book',1)==self.bal('asset') and self.read('tick',1)==self.now
        assert self.vm.get_account(self.k['passivePosition'])==self.passive
        assert self.read('farm',1)==principal and self.bal('proceeds')==treasury
        assert self.read('farm',49)==self.read('x',36)+self.read('farm',33)-self.read('farm',65)
        assert self.read('tick',18)==self.bal('working-x') and self.read('tick',26)==self.bal('working-y')
        if skipped:
            assert any('floor' in line for line in result.logs())
            assert self.sp()==market and working==self.liq('workPosition')
        if expected and not self.quiet:
            assert (market-self.sp())*expected*(-1 if self.reverse else 1)>0
        return result


def floor():
    m=Lab()
    m.trade(95_000*SOL)
    m.clock(300)
    m.publish(UNIT,2*UNIT,2*UNIT)
    m.settle(0,True)
    m.call(2,damm.REPRICE,fail='Custom(3)')
    m.trade(170*UNIT,True)
    m.clock(600)
    m.publish(UNIT,2*UNIT,2*UNIT)
    # Full rate even when the 300s burn removes over a fifth of working X.
    expected=START*300//432_000
    # The vault also holds accrued fees. Only the working position can be burned.
    from lean_sale import _inventory
    assert expected>_inventory(m.liq('workPosition'),m.sp())[0]//5
    market=m.price()
    m.settle(-expected)
    assert m.price()*200 > market*201
    print('PASS full burn above 0.5% impact after inventory floor skip, no catch-up')


def filtered():
    m=Lab()
    m.observe(True)
    for i in range(1,19):
        m.clock(i*60)
        m.observe()
    reference=m.price()
    assert m.read('price',8)==reference
    m.trade(50*SOL)
    for i in range(19,40):
        m.clock(i*60)
        m.observe()
    price=m.read('price',8)
    assert price==m.read('price',16)>reference and m.read('price',64)==reference
    expected=START*((price-reference)*10**12//reference)*300//(108000*10**12)
    pre_mint=m.sp()
    m.settle(expected)
    pending=m.bal('asset')
    # The sale cannot accept a stale filtered price after a large mint.
    # A subsequent ordinary purchase restores sufficient execution depth.
    m.keeper('sale','Custom(4)')
    divisor=m.sp()*pre_mint if m.reverse else Q**2
    m.trade((abs(pre_mint-m.sp())*m.liq('pool')+divisor-1)//divisor)
    m.keeper('sale')
    proceeds=m.bal('proceeds')
    assert pending>10*UNIT and m.bal('asset')==m.read('book',1)==0
    assert proceeds==m.read('book',9)>0
    m.keeper('sale','Custom(2)')
    m.trade(20_000*UNIT,True)
    for i in range(40,62):
        m.clock(i*60)
        m.observe()
    low=m.read('price',8)
    assert low*5<price*4 and m.read('price',64)==price
    expected=m.read('x',36)*((price-low)*10**12//price)*300//(216000*10**12)
    m.settle(-expected)
    before=m.read('x',36)
    m.keeper('buy')
    assert m.bal('proceeds')==proceeds-(proceeds+23)//24
    assert m.read('x',36)==m.read('farm',49)<before
    print('PASS DAMM -> observer -> mint -> sale -> correction -> reset -> burn -> buyback')


def guards():
    m=Lab()
    m.trade(200*SOL)
    route=damm.REPRICE
    assert damm.eligible_at(m.k,m.snapshot(),m.now)==EPOCH+120
    m.call(4,'tick+',fail='InvalidInstructionData')
    m.clock(119)
    m.publish(9*UNIT,9*UNIT,8*UNIT)
    m.call(2,route,fail='Custom(3)')
    m.clock(120)
    m.publish(9*UNIT,9*UNIT,8*UNIT)
    m.call(2,route.replace('farm+','fee farm+'),fail='InvalidInstructionData')
    tick=m.k['tick']
    current=m.vm.get_account(tick)
    m.vm.set_account(tick,Account(current.lamports,current.data+bytes(40),MARKET))
    m.call(2,route,fail='InvalidAccountData')
    m.vm.set_account(tick,current)
    m.call(2,route.replace('workPosition+','passivePosition+'),fail='InvalidSeeds')
    m.call(2,route.replace('workNFTAccount','passiveNFTAccount'),fail='InvalidSeeds')
    m.call(2,route.replace('working-x+','ux+'),fail='InvalidSeeds')
    m.call(2,route.replace('asset+','ux+'),fail='InvalidSeeds')
    m.call(2,route.replace('farm+','stake+'),fail='InvalidSeeds')
    m.call(2,route.replace('cp ','fee '),fail='IncorrectProgramId')
    m.call(2,route,bytes(8),fail='InvalidInstructionData')
    m.settle(START*120//864000)
    assert damm.eligible_at(m.k,m.snapshot(),m.now)==EPOCH+240
    m.call(2,route,fail='Custom(3)')
    # An independent fee payer can take over immediately, but it shares
    # the same on-chain cooldown. There is no keeper-specific permission.
    m.payer=Keypair()
    m.k['payer']=m.keys['payer']=m.payer.pubkey()
    m.vm.set_account(m.k['payer'],Account(SOL,b'',SYSTEM))
    m.clock(239)
    m.publish(9*UNIT,9*UNIT,8*UNIT)
    m.call(2,route,fail='Custom(3)')
    m.clock(240)
    m.settle(m.read('x',36)*120//864000)
    # A missed interval never locks out the next caller. Stale prices still
    # fail, and only the most recent 300 seconds can be settled on return.
    m.clock(3600)
    m.call(2,route,fail='Custom(1)')
    m.publish(9*UNIT,9*UNIT,8*UNIT)
    m.settle(m.read('x',36)*300//864000)
    print('PASS 119s rejected, 120s accepted, replay refused, recovery bounded, obsolete layout and wrong accounts refused')


def shared():
    m=Lab()
    m.trade(100*SOL)
    m.outside()
    other=m.vm.get_account(m.keys['outside'])
    m.clock(300)
    m.publish(4*UNIT,4*UNIT,UNIT)
    before=m.read('x',36)
    # Check that a large impact does not reduce the mint or its treasury share.
    market=m.price()
    gross=before*300*3//108000
    m.settle(gross)
    assert m.price()*200 < market*199
    assert m.bal('asset')==gross//10 and m.read('tick',17,1)==gross%10
    m.clock(600)
    m.publish(2*UNIT,4*UNIT,4*UNIT)
    m.settle(-(m.read('x',36)*300//432000))
    assert m.vm.get_account(m.keys['outside'])==other
    print('PASS shared liquidity, both corrective swap directions')

def launch_checks():
    def before(m):
        # Invalid records are rejected before touching the inherited liquidity.
        for role,offset in [('launch',0),('launch',11),('launch',16),('launch',320),
                            ('launch',712),('passiveNFTAccount',32),('pool',648),
                            ('passivePosition',184),('pool',480),('pool',424)]:
            key=m.k[role]
            saved=m.vm.get_account(key)
            data=bytearray(saved.data)
            data[offset]^=1
            m.vm.set_account(key,Account(saved.lamports,bytes(data),saved.owner))
            m.call(3,m.init_roles,fail='InvalidSeeds' if offset==712 else 'InvalidAccountData')
            m.vm.set_account(key,saved)
        m.call(3,m.init_roles.replace('launch ','user '),fail='InvalidAccountData')
        # A receipt copy cannot establish provenance under another owner or key.
        key = m.k['launch']
        receipt = m.vm.get_account(key)
        m.vm.set_account(key,Account(receipt.lamports,receipt.data,Pubkey.new_unique()))
        m.call(3,m.init_roles,fail='InvalidAccountData')
        m.vm.set_account(key,receipt)
        m.keys['copy'] = Pubkey.new_unique()
        m.vm.set_account(m.keys['copy'],receipt)
        m.call(3,m.init_roles.replace('launch ','copy '),fail='InvalidAccountData')
        del m.keys['copy']
        m.trade(10*SOL)
        m.outside()
        m.trade(100*UNIT,True)
        # Exercising ordinary SPL burns between claiming and activating must
        # not force a second mint or prevent activation.
        m.submit(Instruction(TOKEN,bytes([8])+u(1),[
            AccountMeta(m.keys['ux'],False,True),AccountMeta(X,False,True),
            AccountMeta(m.keys['user'],True,False)]),'user burn')
        m.submit(Instruction(TOKEN,bytes([3])+u(7),[
            AccountMeta(m.keys['ux'],False,True), AccountMeta(m.k['working-x'],False,True),
            AccountMeta(m.keys['user'],True,False)]),'donation')
    lab=Lab(quiet=True,claimed=True,pre_adopt=before)
    assert lab.read('farm',49)==START-1 and lab.read('tick',18)+7==lab.bal('working-x')
    print('PASS sale binding, pre-activation trades, third-party liquidity, burn and dust')
    for amount in (SOL, 51_280_000_001,500*SOL):
        m=Lab(quiet=True,accepted=amount)
        m.clock(300)
        price=m.price()
        m.publish(price,price,price)
        origin=m.sp()
        m.settle(START*300//21600000)
        assert m.sp()>origin if m.reverse else m.sp()<origin
        m.trade(SOL)
        assert m.sp()<origin if m.reverse else m.sp()>origin
    # Settle the actual Lean sale, claim, adopt both DAMM positions and rebase.
    for contributors in (9_999_999_999, 10_000_000_001, 51_280*UNIT, 52_630*UNIT, 90_000*UNIT):
        m=Lab(quiet=True, claimed=True, accepted=30*SOL, contributors=contributors)
        assert m.bal('ux') == contributors
        assert m.bal('rx') + m.read('tick',18) == START - contributors
        m.clock(300)
        price=m.price()
        m.publish(price,price,price)
        origin=m.sp()
        m.settle(START*300//21600000)
        assert m.sp()>origin if m.reverse else m.sp()<origin
    print('PASS flexible splits, odd lamports, mint before first secondary trade, recovery')


def fee_variants():
    """Real Announce -> Finalize -> adoption, swaps and settlement with non-default terms."""
    from dataclasses import replace
    from lean_sale import LEAN_FEES, QUOTE_FIRST, form_fees

    variants = [
        form_fees(100_000), form_fees(100_000_000),
        form_fees(2_123_456, sol_only=not QUOTE_FIRST),
        form_fees(5_000_000, start=500_000_000, minutes=1440),
        form_fees(3_000_000, start=50_000_000, minutes=3, dynamic=True),
        form_fees(20_000_000, dynamic=True),
        # Wire-level settings can differ from the form's recommended values.
        replace(LEAN_FEES, collect=0, period=7, filter_period=17, decay=83,
                dyn_reduction=4800, control=752, max_volatility=12_222_222),
    ]
    for fees in variants:
        m = Lab(quiet=True, claimed=True, fees=fees)
        m.trade(SOL)
        m.trade(100 * UNIT, sell=True)
        m.clock(120)
        price = m.price()
        m.publish(price, price, price)
        m.settle(START * 120 // 21_600_000)
        assert m.pool().fees == fees
    print('PASS', len(variants), 'additional flat, scheduled and dynamic Lean DAMM launches')


if __name__=='__main__':
    from lean_sale import FEE_CASE

    guards()
    shared()
    launch_checks()
    floor()
    filtered()
    if FEE_CASE == 'lean':
        fee_variants()

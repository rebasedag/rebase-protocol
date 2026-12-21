"""Exercise public launch preflight against the actual Lean instruction and custody."""
from solders.account import Account
from solders.instruction import AccountMeta, Instruction
from damm_vm import READER
from solders.transaction import Transaction
from solders.transaction_metadata import FailedTransactionMetadata
from lean_sale import Sale, _fixture, END, DAY, SOL, SYSTEM, addresses
from programs.handover import (validate_announcement, validate_escrow_handoff, check_destination,
                               lp_rent, setup_instructions, TOKEN, ORIGINAL_ROUTER, LAUNCH_SUPPLY)
from keeper.protocol import damm_addresses


def rejected(fn, *args):
    try:
        fn(*args)
    except ValueError:
        return
    raise AssertionError("expected preflight refusal")


def main():
    vm, router, mint = _fixture()
    s = Sale(vm,router,mint)
    roles = damm_addresses(router,READER,mint,s.payer)
    rent = vm.minimum_balance_for_rent_exemption(0)
    snapshot = {s.protocol_x: vm.get_account(s.protocol_x)}
    rejected(check_destination,roles,snapshot,rent)
    snapshot[s.recipient] = Account(rent,b'',SYSTEM)
    check_destination(roles,snapshot,rent)
    s.announce(SOL,2*SOL)
    def accept(ix):
        return validate_announcement(ix,router,mint,s.digest,soft=SOL,hard=2*SOL)
    ix=s.announcement
    assert accept(ix)==s.recipient
    def split(buyers, pool, digest=s.digest, extra=None):
        data=bytearray(ix.data)
        data[47:55]=buyers.to_bytes(8,'little')
        data[56:64]=pool.to_bytes(8,'little')
        data[132:164]=digest
        if extra is not None:
            data[extra]=1
        return Instruction(ix.program_id,bytes(data),ix.accounts)
    for buyers in (1, 51_280_000_000, 52_630_000_001, 9_999_000_000, LAUNCH_SUPPLY-1):
        pool=LAUNCH_SUPPLY-buyers
        assert accept(split(buyers,pool))==s.recipient
        rejected(accept,split(buyers,pool-1))
        rejected(accept,split(buyers,pool+1))
    for buyers in (0,LAUNCH_SUPPLY):
        rejected(accept,split(buyers,LAUNCH_SUPPLY-buyers))
    for offset in (65,74):
        rejected(accept,split(1,LAUNCH_SUPPLY-1,extra=offset))
    def original(buyers):
        return validate_announcement(split(buyers,LAUNCH_SUPPLY-buyers,ORIGINAL_ROUTER),
                                     router,mint,ORIGINAL_ROUTER,soft=SOL,hard=2*SOL)
    assert original(LAUNCH_SUPPLY//10)==s.recipient
    rejected(original,LAUNCH_SUPPLY//10+1)
    def handoff(batch):
        return validate_escrow_handoff(batch,router,mint,s.digest,soft=SOL,hard=2*SOL,
            now=END-2*DAY,window=(END-DAY,END))
    transfer=Instruction(TOKEN,bytes([6,0,1])+bytes(s.auth),
        [AccountMeta(mint,False,True),AccountMeta(s.payer,True,False)])
    assert handoff([transfer,ix])==s.recipient
    rejected(handoff,[ix])
    rejected(handoff,[ix,transfer])
    rejected(handoff,[Instruction(TOKEN,bytes([6,0,1])+bytes(s.recipient),transfer.accounts),ix])
    def limit(n):
        capped=Instruction(ix.program_id,ix.data+n.to_bytes(8,'little'),ix.accounts)
        return validate_announcement(capped,router,mint,s.digest,soft=SOL,hard=2*SOL,wallet_limit=n)
    for n in (0,9_999_999,2*SOL+1):
        rejected(limit,n)
    assert limit(10_000_000)==limit(2*SOL)==s.recipient
    # The optional wallet cap follows the entire 32-byte reserved config.
    for cap in (0, 10_000_000):
        for offset in (272, 303):
            data = bytearray(ix.data)
            if cap:
                data.extend(cap.to_bytes(8, 'little'))
            data[offset] = 1
            other = Instruction(ix.program_id, bytes(data), ix.accounts)
            try:
                validate_announcement(other, router, mint, s.digest,
                                      soft=SOL, hard=2*SOL, wallet_limit=cap)
            except ValueError as exc:
                assert "empty AMM config" in str(exc), exc
            else:
                raise AssertionError("DAMM v2 cannot specify an AMM config")
    for offset in (0,1,18,26,34,42,45,47,56,100,132,164,196,197,198,199,202,240):
        data=bytearray(ix.data)
        data[offset]^=1
        rejected(accept,Instruction(ix.program_id,bytes(data),ix.accounts))
    def cannot_adopt():
        tx=Transaction.new_signed_with_payer(setup_instructions(roles,6),s.payer,
                                              [s.launcher],vm.latest_blockhash())
        result=vm.send_transaction(tx)
        assert isinstance(result,FailedTransactionMetadata)
        assert "InvalidAccountData" in str(result.err()),result.err()
        assert vm.get_account(roles['farm']) is None
    cannot_adopt()
    s.clock(END-DAY-1)
    s.reclaim()
    cannot_adopt()
    print("PASS destination rent, 18 invalid drafts, rejection during escrow and after reclaim")
    # Permissionless activation can precede claims. The entitlement must
    # survive activation and the claim must not touch the working position.
    vm, router, mint = _fixture()
    s=Sale(vm,router,mint)
    s.announce(10*SOL,100*SOL)
    s.clock(END-DAY)
    receipt=s.contribute(50*SOL)
    s.clock(END)
    s.finalize(50*SOL)
    roles=damm_addresses(router,READER,mint,s.payer,s.sale,addresses(vm,s.sale)['passive'])
    needed=lp_rent(vm.minimum_balance_for_rent_exemption)
    def setup(tag,low=False):
        tx=Transaction.new_signed_with_payer(setup_instructions(roles,tag),s.payer,
                                              [s.launcher],vm.latest_blockhash())
        assert len(bytes(tx))<=1232
        result=vm.send_transaction(tx)
        if low:
            assert isinstance(result,FailedTransactionMetadata) and 'InsufficientFunds' in str(result.err())
            assert vm.get_account(roles['workPosition']) is None
            vm.expire_blockhash()
        else:
            assert not isinstance(result,FailedTransactionMetadata), result
            assert result.compute_units_consumed()<400_000
    setup(6)
    vm.set_account(roles['lp'],Account(needed-1,b'',SYSTEM))
    setup(3,True)
    vm.set_account(roles['lp'],Account(needed,b'',SYSTEM))
    setup(3)
    assert vm.get_balance(roles['lp']) == vm.minimum_balance_for_rent_exemption(0)
    before=[vm.get_account(roles[k]) for k in ('pool','workPosition','passivePosition','farm')]
    s.claim(receipt)
    assert before==[vm.get_account(roles[k]) for k in ('pool','workPosition','passivePosition','farm')]
    print("PASS authority and wallet-limit checks, LP rent boundary, compute budget, claims after activation")


if __name__=='__main__':
    if not __debug__:
        raise RuntimeError("assertions required")
    main()

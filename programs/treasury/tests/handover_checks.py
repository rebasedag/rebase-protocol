"""Exercise public launch preflight against the actual Lean instruction and custody."""
from base64 import b64encode
from dataclasses import astuple
from struct import pack_into
from unittest.mock import patch
from solders.account import Account
from solders.instruction import AccountMeta, Instruction
from solders.pubkey import Pubkey
from damm_vm import READER
from solders.transaction import Transaction
from solders.transaction_metadata import FailedTransactionMetadata
from lean_sale import Sale, _fixture, END, DAY, SOL, SYSTEM, addresses, LEAN_FEES, form_fees
from programs.handover import (validate_announcement, validate_escrow_handoff, check_destination,
                               lp_rent, setup_instructions, TOKEN, ORIGINAL_ROUTER, LAUNCH_SUPPLY,
                               FLEX_V3_ROUTER, FROZEN_ROUTER, STATIC_FEES, FEE_LAYOUT, announcement_fees,
                               INSTANT, compare_terms, review_announcement, review_handoff, validate_snapshot)
from keeper.protocol import ATA, damm_addresses, pda


def rejected(fn, *args):
    try:
        fn(*args)
    except ValueError:
        return
    raise AssertionError("expected preflight refusal")


def with_fees(ix, fees):
    data = bytearray(ix.data)
    FEE_LAYOUT.pack_into(data, 198, *astuple(fees))
    return Instruction(ix.program_id, bytes(data), ix.accounts)


def fee_checks(s):
    # Independent golden bytes from Lean's form. Include the two collection
    # modes, fractional reductions, a one-day ramp and both flat endpoints.
    ix = s.announcement
    lean = with_fees(ix, LEAN_FEES)
    assert lean.data[198:240].hex() == (
        '010108000065cd1d000000003c0000000000000000879303000000000a007800881360a4dc0079070000')
    assert announcement_fees(ix) == s.fees
    assert [LEAN_FEES.base_at(t) for t in (0, 59, 60, 479, 480, 86400)] == [
        500_000_000, 500_000_000, 440_000_000, 80_000_000, 20_000_000, 20_000_000]
    rounded = form_fees(3_000_000, start=50_000_000, minutes=3, dynamic=True)
    assert rounded.base_at(180) == 3_000_002
    def validate(other):
        return validate_announcement(other, s.router, s.x, s.digest, soft=SOL, hard=2*SOL)

    for fees in (STATIC_FEES, LEAN_FEES, rounded, form_fees(100_000, sol_only=True),
                 form_fees(100_000_000), form_fees(5_000_000, start=500_000_000, minutes=1440)):
        other = with_fees(ix, fees)
        assert announcement_fees(other) == fees
        if s.digest in (ORIGINAL_ROUTER, FLEX_V3_ROUTER) and fees != STATIC_FEES:
            rejected(validate, other)
        else:
            assert validate(other) == s.recipient
    # Reject malformed settings even when the caller hasn't pinned exact fees.
    for offset, fmt, value in ((198,'B',2), (199,'B',2), (199,'B',0), (200,'H',0),
                               (202,'Q',500_000_001), (210,'Q',0), (210,'Q',10801),
                               (218,'Q',0), (218,'Q',62_500_000), (218,'Q',49_999_999),
                               (226,'H',120), (230,'H',10000), (232,'I',1<<24), (236,'I',1<<24)):
        raw = bytearray(lean.data)
        pack_into('<'+fmt, raw, offset, value)
        rejected(announcement_fees, Instruction(ix.program_id, bytes(raw), ix.accounts))
    print("PASS Lean 42-byte fees, schedule rounding, bounds and dynamic fields")


def observed(s, roles=None):
    """Exercise the same base64 account reader as the offline --sale command."""
    keys = dict(sale=s.sale, mint=s.x, escrow=s.vault)
    if roles:
        for name in ('pool', 'passive', 'passivePosition', 'passiveNFTAccount'):
            keys[name] = roles[name]
    rows = {}
    for name, key in keys.items():
        acc = s.vm.get_account(key)
        rows[name] = dict(owner=str(acc.owner), executable=acc.executable, lamports=acc.lamports,
                          data=[b64encode(acc.data).decode(), 'base64'])
    export = dict(keys={name: str(key) for name, key in keys.items()}, accounts=rows)
    return validate_snapshot(export, s.router, s.x, s.digest,
                             lp_key=roles['passive'] if roles else None)


def preflight_variants(s):
    """Use the fixture's resolved accounts and actual bound router digest."""
    ix = s.announcement
    # Only the bytes of the old deployments impose these restrictions.
    def historical(digest, buyers, fees=STATIC_FEES, fill=0):
        raw = bytearray(ix.data)
        raw[132:164] = digest
        raw[196] = fill
        pack_into('<Q', raw, 47, buyers)
        pack_into('<Q', raw, 56, LAUNCH_SUPPLY - buyers)
        old = with_fees(Instruction(ix.program_id, bytes(raw), ix.accounts), fees)
        return validate_announcement(old, s.router, s.x, digest)

    assert historical(ORIGINAL_ROUTER, LAUNCH_SUPPLY//10) == s.recipient
    rejected(historical, ORIGINAL_ROUTER, LAUNCH_SUPPLY//10 + 1)
    for digest in (ORIGINAL_ROUTER, FLEX_V3_ROUTER):
        rejected(historical, digest, LAUNCH_SUPPLY//10, LEAN_FEES)
    rejected(historical, FROZEN_ROUTER, s.buyers, LEAN_FEES, 1)

    # Change launcher, fill, wallet suffix and timing on the observed message.
    # No mutation is submitted to the VM or treated as an executed announcement.
    for program, start in ((ix.program_id, END-DAY), (INSTANT, 0), (INSTANT, END-2*DAY+1)):
        auth, bump = Pubkey.find_program_address([b'auth', bytes(s.sale)], program)
        metas = ix.accounts
        metas[3] = AccountMeta(pda(ATA, auth, TOKEN, s.x), False, True)
        metas[5] = AccountMeta(auth, False, False)
        transfer = Instruction(TOKEN, bytes([6, 0, 1]) + bytes(auth),
                               [AccountMeta(s.x, False, True), AccountMeta(s.payer, True, False)])
        for fill in (0, 1):
            raw = bytearray(ix.data)
            raw[1], raw[196] = bump, fill
            pack_into('<QQ', raw, 2, start, start + DAY)
            pack_into('<Q', raw, 34, 8500)
            pack_into('<Q', raw, 47, s.buyers - 2)
            pack_into('<Q', raw, 65, 1)
            pack_into('<Q', raw, 74, 1)
            if fill:
                raw.extend(SOL.to_bytes(8, 'little'))
            other = Instruction(program, bytes(raw), metas)
            info = review_handoff([transfer, other], s.router, s.x, s.digest, now=END-2*DAY)
            assert info['destination'] == s.recipient
            assert not compare_terms(info, fill=fill, window=(start, start + DAY), fees=s.fees,
                                     pool_bps=8500, wallet_limit=SOL if fill else 0,
                                     team=1, protocol=1, contributors=s.buyers - 2)
            assert compare_terms(info, pool_bps=9500) == {'pool_bps': (9500, 8500)}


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
    fee_checks(s)
    ix = s.announcement
    info = observed(s)
    assert info['state'] == 'announced'
    assert not compare_terms(info, soft=SOL, hard=2*SOL, wallet_limit=0,
                             window=(END-DAY, END), fees=s.fees, contributors=s.buyers)
    preflight_variants(s)

    def handoff(batch):
        return validate_escrow_handoff(batch,router,mint,s.digest,soft=SOL,hard=2*SOL,
            now=END-2*DAY,window=(END-DAY,END))
    transfer=Instruction(TOKEN,bytes([6,0,1])+bytes(s.auth),
        [AccountMeta(mint,False,True),AccountMeta(s.payer,True,False)])
    assert handoff([transfer,ix])==s.recipient
    rejected(handoff,[ix])
    rejected(handoff,[ix,transfer])
    rejected(handoff,[Instruction(TOKEN,bytes([6,0,1])+bytes(s.recipient),transfer.accounts),ix])
    rejected(handoff, [transfer, Instruction(ix.program_id, ix.data + bytes(8), ix.accounts)])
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
    for offset in (0, 1, 42, 43, 44, 45, 100, 132, 164, 197, 240):
        data = bytearray(ix.data)
        data[offset] ^= 1
        rejected(handoff, [transfer, Instruction(ix.program_id, bytes(data), ix.accounts)])
    # A valid change to the draft is visible to the owner. Invalid fee
    # encodings still fail even without providing any expected terms.
    for offset in (18, 26, 34, 47, 56, 196, *range(198, 240)):
        data = bytearray(ix.data)
        data[offset] ^= 1
        other = Instruction(ix.program_id, bytes(data), ix.accounts)
        try:
            changed = review_announcement(other, router, mint, s.digest)
        except ValueError:
            assert 198 <= offset < 240
            rejected(announcement_fees, other)
        else:
            assert compare_terms(changed, soft=SOL, hard=2*SOL, pool_bps=9500, fill=0,
                                 contributors=s.buyers, pool_tokens=s.pool_x, fees=s.fees)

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
    rejected(observed, s)
    cannot_adopt()
    print("PASS Split/Instant preflight, owner comparisons, destination rent, escrow and reclaim")
    # Permissionless activation can precede claims. The entitlement must
    # survive activation and the claim must not touch the working position.
    vm, router, mint = _fixture()
    s=Sale(vm,router,mint)
    s.announce(10*SOL,100*SOL)
    s.clock(END-DAY)
    receipt=s.contribute(50*SOL)
    s.clock(END)
    if s.fees.collect:
        # Exercise Lean itself, bypassing launch()'s early order check. It
        # must leave the escrow intact for a successful X/wSOL retry.
        with patch("lean_sale.QUOTE_FIRST", True):
            s.finalize(50*SOL, error=22)
        print("PASS Lean rejects SOL-only wSOL/X Finalize with error 22")
    s.finalize(50*SOL)
    roles=damm_addresses(router,READER,mint,s.payer,s.sale,addresses(vm,s.sale)['passive'])
    info = observed(s, roles)
    assert info['state'] == 'finalized' and info['destination'] == s.recipient
    assert info['passiveNFTAccount'] == roles['passiveNFTAccount']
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
    print("PASS finalized receipt and mint authority, LP rent boundary, compute budget, claims after activation")


if __name__=='__main__':
    if not __debug__:
        raise RuntimeError("assertions required")
    main()

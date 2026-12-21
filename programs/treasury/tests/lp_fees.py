"""Offline tag 7 regression. REBASE_FEE_CASE=lean adds an active SOL-only schedule."""
from pathlib import Path
import sys

if not __debug__ or set(sys.argv[1:]) - {"--bound", "--rehearse", "--quote-first"}:
    raise SystemExit("Use assertions and the local LiteSVM fixture")

ROOT = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(ROOT))

from solders.compute_budget import set_compute_unit_limit
from solders.instruction import AccountMeta, Instruction
from solders.pubkey import Pubkey
from solders.transaction import Transaction

import damm_vm as lab
import lean_sale
from keeper.damm_state import swap_quote
from programs.lp_fees import RECIPIENT, claim_instructions, unsigned

POSITIONS = ("workPosition", "passivePosition")
DESTS = ("destX", "destY")
LAYOUT = ("pool+ rx+ ry+ pool_authority event x+ y token cp lp workPosition+ "
          "workNFTAccount mint launch passivePosition+ passiveNFTAccount destX+ destY+")


def instructions(m):
    assert RECIPIENT == Pubkey.from_string("Ei5R9iiaRryKPpGzXt4ZJUjZq6Bc6WfyPEG64nya4KLZ")
    batch = claim_instructions(m.k)
    assert len(batch) == 3
    for ix, dest, mint in zip(batch[:2], DESTS, ("x", "y")):
        ata = lab.pda(lab.ATA, RECIPIENT, lab.TOKEN, m.k[mint])
        m.keys[dest] = ata  # Keep the keeper's canonical m.k unchanged.
        assert ix.program_id == lab.ATA and ix.data == b"\x01"
        assert ix.accounts[0] == AccountMeta(m.k["payer"], True, True)
        assert [a.pubkey for a in ix.accounts[1:4]] == [ata, RECIPIENT, m.k[mint]]
    claim = batch[-1]
    assert claim.program_id == m.k["market"] and claim.data == b"\x07"
    assert claim.accounts == [
        AccountMeta(m.keys[r.rstrip("+")], False, r.endswith("+")) for r in LAYOUT.split()
    ]
    # The public builder must emit the exact message used in the VM, with
    # the caller as the only signer. No beneficiary signature is needed.
    recent = m.vm.latest_blockhash()
    raw = unsigned(m.k, recent)
    parsed = Transaction.from_bytes(raw)
    expected = Transaction.new_signed_with_payer(
        [set_compute_unit_limit(400_000), *batch], m.payer.pubkey(), [m.payer], recent
    )
    assert parsed.message == expected.message and not parsed.is_signed()
    assert len(raw) <= 1232 and parsed.message.signer_keys() == [m.payer.pubkey()]
    return batch


def send(m, batch, fail=None):
    tx = Transaction.new_signed_with_payer(
        [set_compute_unit_limit(400_000), *batch], m.payer.pubkey(), [m.payer],
        m.vm.latest_blockhash(),
    )
    return m.execute(tx, "claim", fail)


def wrong_wallet(m, batch):
    # Each alternative is a real, initialized fixture ATA of the right mint.
    # Lab.execute also checks rollback of both preceding ATA creations.
    claim = batch[-1]
    for index, role in ((-2, "ux"), (-1, "uy")):
        accounts = list(claim.accounts)
        accounts[index] = AccountMeta(m.keys[role], False, True)
        wrong = Instruction(claim.program_id, claim.data, accounts)
        send(m, [*batch[:2], wrong], fail="InvalidSeeds")


def fees_due(m, pos):
    # DAMM v2 keeps stored pending fees and lazy Q128 growth in native A/B order.
    # Both fixture positions are entirely unlocked. No counter wraps in this run.
    result = []
    for i in range(2):
        growth = m.read("pool", 488 + 32*i, 32) - m.read(pos, 72 + 32*i, 32)
        pending = m.read(pos, 136 + 8*i)
        accrued = (growth * m.liq(pos)) >> 128
        if m.fees.collect and i == 0:  # OnlyB requires X/wSOL.
            assert not m.reverse and growth == pending == accrued == 0
        else:
            assert pending > 0 if pos == "workPosition" else pending == 0
            assert accrued > 0
        result.append(pending + accrued)
    return result


def check_claim(m, batch):
    before = m.snapshot()
    due = {pos: fees_due(m, pos) for pos in POSITIONS}
    paid = lean_sale._ordered(*(sum(pair) for pair in zip(*due.values())))
    assert paid[1] > 0 and (paid[0] == 0 if m.fees.collect else paid[0] > 0)
    vaults = (m.bal("rx"), m.bal("ry"))
    native = m.vm.get_balance(m.k["ry"])
    send(m, batch)
    after = m.snapshot()

    # This includes both mints, the whole pool (root, L, fee growth, protocol
    # fees and rewards), both NFTs, farm rewards, stake, tick, book and treasury.
    changed = {key for key in before if before[key] != after[key]}
    vault_roles = ("ry",) if m.fees.collect else ("rx", "ry")
    assert changed == {m.keys[r] for r in (*POSITIONS, *DESTS, *vault_roles)}
    for pos in POSITIONS:
        old, new = before[m.k[pos]].data, after[m.k[pos]].data
        # Only checkpoints, pending fees and cumulative claimed totals may move.
        assert (new[:72], new[152:200], new[216:]) == (old[:72], old[152:200], old[216:])
        assert new[72:136] == after[m.k["pool"]].data[488:552]
        assert new[136:152] == bytes(16)
        for offset, amount in zip((200, 208), due[pos]):
            prior = int.from_bytes(old[offset:offset+8], "little")
            assert m.read(pos, offset) - prior == amount, (pos, offset, amount)

    assert (vaults[0] - m.bal("rx"), vaults[1] - m.bal("ry")) == paid
    assert native - m.vm.get_balance(m.k["ry"]) == paid[1]
    for dest, mint, amount in zip(DESTS, ("x", "y"), paid):
        account = after[m.keys[dest]]
        assert account.owner == lab.TOKEN and account.data[:64] == bytes(m.k[mint]) + bytes(RECIPIENT)
        assert m.bal(dest) == amount
    assert m.read("destY", 109, 4) == 1
    assert after[m.keys["destY"]].lamports == m.read("destY", 113) + paid[1]

    # Repeating the complete transaction with existing ATAs pays nothing twice.
    send(m, batch)
    assert m.snapshot() == after
    return paid


def active_schedule():
    """Charge both sides across minute boundaries, including active treasury and farm paths."""
    m = lab.Lab(quiet=True, claimed=True, fees=lean_sale.LEAN_FEES)
    batch = instructions(m)
    m.call(10, "user+ farm+ stake+ fee+ system", lab.u(lab.SOL) + lab.u(500, 2))
    for minute in range(9):
        for second in (0, 59):
            t = 60 * minute + second
            m.clock(t)
            # DAMM charges the stored accumulator, then updates it for the next trade.
            base = (50 - 6 * minute) * 10**7
            variable = -(-(m.read("pool", 120, 16)**2 * 1913) // 10**11)
            assert (variable > 0) == (t > 0)
            assert m.pool().fee_numerator == base + variable
            m.trade(100 * lab.UNIT if second else lab.SOL, sell=bool(second))
            if t == 120:
                # The real observer needs 900 seconds. Publish a synthetic current
                # price so tag 2 and both treasury directions run at the 38% step.
                p = m.price()
                m.publish(p, p, p)
                issued = 5_200 * lab.UNIT * t // 86_400
                minted = (lab.START + issued) * t // 21_600_000
                m.settle(minted)
                assert m.read("farm", 33) == issued and m.bal("asset") == minted // 10
                root, proceeds = swap_quote(m.pool(), True, m.bal("asset"))
                m.keeper("sale")
                assert m.sp() == root and m.bal("asset") == 0 and m.bal("proceeds") == proceeds > 0
                p = m.price()
                m.publish(p, 2*p, 2*p)
                spend = (proceeds + 23) // 24
                root, burned = swap_quote(m.pool(), False, spend)
                m.keeper("buy")
                assert m.sp() == root and m.bal("proceeds") == proceeds - spend
                assert burned > 0 and m.read("x", 36) == lab.START + minted - burned
            if t == 180:
                user = m.keys["user"]
                before, x = m.vm.get_balance(user), m.bal("ux")
                m.exit()
                assert m.vm.get_balance(user) - before == 950_000_000
                assert m.bal("ux") > x and m.read("farm", 1) == 0
            if t == 239:
                paid = check_claim(m, batch)
                assert paid[0] == 0 < paid[1]
    assert tuple(m.bal(r) for r in DESTS) == paid
    print("PASS 50% to 2%, dynamic swaps, 38% reprice/sale/buy, withdrawal, SOL-only claim", paid)


def main():
    m = lab.Lab(quiet=True, claimed=True)
    batch = instructions(m)
    m.call(10, "user+ farm+ stake+ fee+ system", lab.u(lab.SOL) + lab.u(500, 2))
    m.trade(3 * lab.SOL)
    m.trade(1_200 * lab.UNIT, sell=True)
    m.observe(first=True)
    for minute in range(1, 18):
        m.clock(minute * 60)
        m.observe()

    # Tag 2 must keep working before anybody funds the fee ATAs.
    assert all(m.vm.get_account(m.keys[r]) is None for r in DESTS)
    m.keeper("reprice")
    assert m.read("tick", 1) == m.now and m.read("x", 36) > lab.START
    assert m.read("farm", 33) > 0 and m.read("book", 1) == m.bal("asset") > 0
    assert all(m.vm.get_account(m.keys[r]) is None for r in DESTS)

    # Accrue new fees after removal crystallized the first working fees.
    m.trade(lab.SOL)
    m.trade(500 * lab.UNIT, sell=True)
    wrong_wallet(m, batch)
    paid = check_claim(m, batch)

    supply = m.read("x", 36)
    for minute in (18, 19):
        m.clock(minute * 60)
        m.observe()
    m.keeper("reprice")
    assert m.read("tick", 1) == m.now and m.read("x", 36) > supply
    assert tuple(m.bal(r) for r in DESTS) == paid
    print("PASS LP fees", "wSOL/X" if m.reverse else "X/wSOL", paid, m.compute["claim"], "CU")
    if m.fees == lean_sale.LEAN_FEES:
        active_schedule()


if __name__ == "__main__":
    main()

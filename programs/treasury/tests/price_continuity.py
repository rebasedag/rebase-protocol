"""Offline price continuity and keeper integration tests, using both token orders."""
import base64
import sys

import damm_vm as lab
from keeper.accounts import Bank
from keeper.protocol import Release, digest


def releases(m):
    codes = {"market": lab.router_file, "observer": lab.observer_file, "cp": "rebase-dammv2-1214.so"}
    hashes = {r: digest((lab.TEMP / f).read_bytes()) for r, f in codes.items()}
    k = m.k
    return Release(k["market"], k["observer"], k["x"], k["pool"], lab.FEE, hashes,
                   None, launch=k["launch"], lp_key=k["passive"], lean_program=k["lean"])


def due(m, release):
    # Feed the keeper the actual VM account bytes, including ProgramData.
    rows = {}
    for name, addr in m.k.items():
        a = m.vm.get_account(addr)
        if a:
            rows[name] = dict(owner=str(a.owner), executable=a.executable, lamports=a.lamports,
                              data=[base64.b64encode(a.data).decode("ascii"), "base64"])
    bank = Bank(release, m.k, m.vm.get_clock().slot, rows)
    now, _, work = bank.snapshot()
    assert now == m.now and bank.monitor["spot"] == m.price()
    return work


def balances(m):
    fixed = ("x", "pool", "workPosition", "asset", "book", "working-x", "working-y",
             "passivePosition", "rx", "ry", "proceeds")
    return (m.read("tick", 17, 1), m.vm.get_account(m.k["tick"]).data[18:],
            *(m.vm.get_account(m.k[r]) for r in fixed))


def rally(accepted, treasury):
    m = lab.Lab(quiet=True, accepted=accepted * lab.SOL)
    m.observe(True)
    release = releases(m)
    peak_supply = lab.START
    guard = burning = 0
    for minute in range(1, 55):
        m.clock(minute * 60)
        assert 0 < m.price() < 1 << 64
        m.observe()
        if minute >= 15:
            assert m.read("price", 0) == m.now
        if minute == 18:
            m.trade(200 * lab.SOL)
        actions = ("sale", "buy", "reprice") if treasury else ("reprice",)
        work = due(m, release) if treasury else []
        for action in actions:
            if treasury:
                if action not in work:
                    continue
            elif minute < 20 or minute % 2:
                continue
            before = balances(m)
            supply = m.read("x", 36)
            result = m.keeper(action)
            if action == "reprice":
                assert m.read("tick", 1) == m.now
                if any("Price guard:" in line for line in result.logs()):
                    guard += 1
                    assert before == balances(m)
                burning += int(m.read("x", 36) < supply)
            peak_supply = max(peak_supply, m.read("x", 36))
            assert 0 < m.price() < 1 << 64
            if treasury:
                work = due(m, release)
    if accepted == 1:
        assert guard and burning and peak_supply > lab.START
    print("PASS feed current", accepted, "SOL, treasury", treasury, "price skips", guard,
          "burn ticks", burning, "max supply", peak_supply, "final supply", m.read("x", 36),
          "spot", m.price(), "CU", m.compute["reprice"])


def projected_price():
    m = lab.Lab(quiet=True, accepted=lab.SOL)
    m.clock(120)
    # Isolate the projected-price check from the disagreement check.
    m.publish(20_000_000, 20_000_000, 1)
    before = balances(m)
    m.call(2, lab.damm.REPRICE.replace("observations", "fee"), fail="InvalidSeeds")
    m.call(2, lab.damm.REPRICE.replace("observations ", ""), fail="InvalidInstructionData")
    result = m.keeper("reprice")
    assert any("projected spot outside" in line for line in result.logs()), result.logs()[-12:]
    assert before == balances(m) and m.read("tick", 1) == m.now
    m.clock(240)
    m.publish(10_000_000, 20_000_000, 20_000_000)
    # The skipped amount is never re-applied.
    m.settle(-(lab.START * 120 // 432_000))
    print("PASS projected price, authentic history, no carry or catch-up")


if __name__ == "__main__":
    if not __debug__ or set(sys.argv[1:]) - {"--bound", "--quote-first", "--rehearse"}:
        raise SystemExit("Use the local VM with assertions enabled")
    projected_price()
    for value in (1, 51):
        for trade in (False, True):
            rally(value, trade)

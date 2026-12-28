"""Replay actual before/after VM account transitions as Lean kernel decisions."""
from pathlib import Path

cases = []


def number(raw, offset, length=8):
    return int.from_bytes(raw[offset:offset+length], "little")


def check_case(vm, instruction, before):
    # vm.py puts the local client on sys.path after importing this module.
    from client import ADD, CLAIM, CLOSE, INIT, REMOVE, addresses

    if not __debug__:
        raise RuntimeError("Replay requires Python assertions")
    metas = instruction.accounts
    k = [m.pubkey for m in metas]
    data = instruction.data
    tag = data[0]
    assert tag in (INIT, ADD, REMOVE, CLAIM, CLOSE)
    assert len(data) == (57, 41, 41, 1, 1)[tag]
    # Bind the owner to the member, receipt and DAMM position PDAs. A successful
    # VM transaction authenticates requested signers, not every account key.
    expected = addresses(instruction.program_id, k[0])
    assert len(set(k)) == len(k) == 20
    assert k[:9] == expected[:9] and k[11:] == expected[11:]
    signed = metas[0].is_signer
    canonical = k[9:11] == expected[9:11]
    assert signed or tag == CLAIM
    assert canonical or (signed and tag in (REMOVE, CLAIM))
    owner = int.from_bytes(bytes(k[0]), "little")
    signer = f"(some {owner})" if signed else "none"
    time = vm.get_clock().unix_timestamp
    assert time > 0

    def read(record):
        return record.data if record else b""

    # The fee payer can be absent from 'before'. Require actual snapshots for
    # all accounts used in the model, distinguishing absence from a missing key.
    pre = {i: read(before[k[i]]) for i in (2, 4, 5, 6, 7, 8, 9, 10)}
    post = {i: read(vm.get_account(k[i])) for i in pre}

    def state(s):
        m, nft, p = s[2], s[4], s[5]
        assert len(m) == 16 and m[:8] == b"RBLMEMB1" and number(m, 8) > 0
        assert len(nft) == 165 and nft[:64] == bytes(k[3]) + bytes(k[2])
        assert number(nft, 64) == 1
        assert len(p) == 408 and p[8:72] == bytes(k[6]) + bytes(k[3])
        return (f"(Position.mk {owner} {number(p,152,16)} {number(p,104,32)} "
                f"{number(p,144)} {number(m,8)})")

    fresh = not pre[2]
    if fresh:
        assert tag in (INIT, ADD) and not pre[4] and not pre[5]
    else:
        assert tag != INIT
        old = state(pre)

    assert len(pre[6]) == (0 if tag == INIT else 1112) and len(post[6]) == 1112
    index = number(pre[6], 520, 32)
    price = number(data, 41, 16) if tag == INIT else number(pre[6], 456, 16)
    total, total1 = (number(s[6], 360, 16) for s in (pre, post))
    cases.append(f"{index} = {number(post[6],520,32)} ∧ {price} = {number(post[6],456,16)}")
    if tag in (CLAIM, CLOSE):
        cases.append(f"{total} = {total1}")
    else:
        assert time <= number(data, 33)
        delta = number(data, 1, 16)
        adding = "false" if tag == REMOVE else "true"
        cases.append(f"applyDelta {adding} {total} {delta} = some {total1}")

    if tag == CLOSE:
        assert all(not vm.get_account(k[i]) for i in (2, 3, 4, 5))
        cases.append(f"canClose {old} {signer} = true")
        return

    new = state(post)
    for i in (9, 10):
        assert len(post[i]) == 165 and post[i][:64] == bytes(k[i+2]) + bytes(k[0])
        # Idempotent ATA setup can precede the instruction in the same transaction.
        assert (not pre[i] and tag == CLAIM) or pre[i][:64] == post[i][:64]
    if tag in (REMOVE, CLAIM):
        x_owner, y_owner = (number(post[i], 32, 32) for i in (9, 10))
        cases.append(f"authorizedExit {owner} {signer} {str(canonical).lower()} "
                     f"{x_owner} {y_owner} = true")

    if tag == CLAIM:
        v, w = number(pre[8], 64), number(pre[10], 64)
        v1, w1 = number(post[8], 64), number(post[10], 64)
        assert v - v1 == w1 - w > 0
        cases.append(f"claim {old} {index} {time} = some ({new}, {y_owner}, {w1-w})")
        cases.append(f"paidOut {v} {v1} {w} {w1} {w1-w} ∧ "
                     f"paidOut {number(pre[7],64)} {number(post[7],64)} "
                     f"{number(pre[9],64)} {number(post[9],64)} 0")
    elif fresh:
        cases.append(f"openPosition {owner} {signer} {delta} {index} {time} = some {new}")
    else:
        cases.append(f"resizeBy {old} {signer} {adding} {delta} {index} = some {new}")


def lean_source():
    source = (Path(__file__).resolve().parents[1] / "proofs" / "Community.lean").read_text(encoding="utf-8")
    return source + "\nopen CommunityLP\n" + "".join(
        f"example : {prop} := by decide\n" for prop in cases)


def export(path):
    Path(path).write_text(lean_source(), encoding="utf-8")
    print(f"Generated {len(cases)} Lean checks against SBF execution")

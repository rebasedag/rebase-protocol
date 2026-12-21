"""Offline regression tests for the resolved message and the observed Lean sale."""
import base64
from contextlib import redirect_stderr, redirect_stdout
from io import StringIO
import json
from pathlib import Path
from struct import pack, pack_into
import sys
import unittest
from unittest.mock import patch

from solders.account import Account
from solders.instruction import AccountMeta, Instruction
from solders.pubkey import Pubkey

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from keeper.protocol import ATA, CP, LOADER, SYSTEM, TOKEN, TOKEN_2022, WSOL, damm_pool, pda
from programs import handover as h

SPLIT = Pubkey.from_string('9NEgTJH6AD3deyLiWstiSPJ81whV5FArjpXXmkV83fbs')
INSTANT = Pubkey.from_string('5QF8ShqABQuYEyA1WESXtKYKVmvAVTD1cBgQtJAUbyDq')
FROZEN = bytes.fromhex('31b44792676757b718ce5644d5a30668eb42a3750eda071477617e6f80a0eebd')
# Synthetic replacement pin, no executable or signing material.
REPLACEMENT = bytes(range(32))
SALE, OWNER, MINT, ROUTER, NFT = (Pubkey.new_unique() for _ in range(5))
DEST, BUMP = Pubkey.find_program_address([b'mint'], ROUTER)
NOW, DAY = 1_797_886_654, 86_400
FEES = bytes.fromhex('010108000065cd1d000000003c0000000000000000879303000000000a007800881360a4dc0079070000')


def message(program=INSTANT, fill=1, *, digest=REPLACEMENT, start=None, limit=5_000_000_000):
    """Synthetic Instant example with immediate opening and stop-at-cap fill."""
    auth, bump = Pubkey.find_program_address([b'auth', bytes(SALE)], program)
    if start is None:
        start = 0 if program == INSTANT else NOW + DAY
    d = bytearray(304)
    pack_into('<BB5Q4B', d, 0, 0, bump, start, start + DAY, 25_000_000_000, 45_000_000_000,
              9500, 1, 0, 4, BUMP)
    pack_into('<BQBQ', d, 46, 1, 15_000_000_000, 2, 85_000_000_000)
    d[100:168] = bytes(ROUTER) + digest + b'mint'
    d[196:272] = bytes([fill, 1]) + FEES + bytes(DEST)
    if limit:
        d.extend(pack('<Q', limit))
    accounts = [SALE, OWNER, pda(ATA, OWNER, TOKEN, MINT), pda(ATA, auth, TOKEN, MINT),
                MINT, auth, TOKEN, SYSTEM, ROUTER, pda(LOADER, ROUTER)]
    metas = [AccountMeta(key, i < 2, i in (0, 2, 3)) for i, key in enumerate(accounts)]
    transfer = Instruction(TOKEN, bytes([6, 0, 1]) + bytes(auth),
                           [AccountMeta(MINT, False, True), AccountMeta(OWNER, True, False)])
    return [transfer, Instruction(program, bytes(d), metas)]


def record(ix, finalized=False):
    d = bytearray(744)
    data = ix.data
    d[:16] = b'LLAUNCH1' + bytes([data[1], 0, 3, 2 if finalized else 1, 6, 9, 0, 0])
    d[16:80] = bytes(MINT) + bytes(ix.accounts[3].pubkey)
    d[112:144] = bytes(OWNER)
    start = int.from_bytes(data[2:10], 'little') or NOW
    pack_into('<4Q', d, 176, NOW, start, start + DAY, start + 3 * DAY)
    d[208:224] = data[18:34]
    d[224:240] = data[47:55] + data[56:64]
    for i in range(6):
        j = 46 + i * 9
        k = 352 + i * 16
        d[k], d[k+8:k+16] = data[j], data[j+1:j+9]
    if len(data) == 312:
        d[356:360], d[372:376] = data[304:308], data[308:]
    d[448:456], d[464:468] = data[34:42], data[42:46]
    d[472:708] = data[100:164] + bytes(DEST) + data[164:304]
    if finalized:
        d[320:352], d[712:] = bytes(damm_pool(MINT)), bytes(NFT)
    return bytes(d)


def flip(raw, offset):
    d = bytearray(raw)
    d[offset] ^= 1
    return bytes(d)


def row(owner, data):
    return dict(owner=str(owner), executable=False, lamports=1, space=len(data),
                data=[base64.b64encode(data).decode(), 'base64'])


def snapshot(finalized=False):
    ix = message()[1]
    auth, vault = (ix.accounts[i].pubkey for i in (5, 3))
    keys = dict(sale=SALE, mint=MINT, escrow=vault)
    x = pack('<I32sQBB36x', 1, bytes(DEST if finalized else auth), 123, 6, 1)
    escrow = pack('<32s32s44xB56x', bytes(MINT), bytes(auth), 1)
    rows = dict(sale=row(INSTANT, record(ix, finalized)), mint=row(TOKEN, x),
                escrow=row(TOKEN, escrow))
    if finalized:
        pool = damm_pool(MINT)
        keys.update(pool=pool, passive=NFT, passivePosition=pda(CP, b'position', NFT),
                    passiveNFTAccount=pda(ATA, DEST, TOKEN_2022, NFT))
        pair = bytearray(1112)
        pair[:8] = bytes.fromhex('f19a6d0411b16dbc')
        pair[168:232], pair[648:680] = bytes(MINT) + bytes(WSOL), bytes(auth)
        pos = bytearray(408)
        pos[:72] = bytes.fromhex('aabc8fe47a40f7d0') + bytes(pool) + bytes(NFT)
        pos[152] = 200
        receipt = pack('<32s32sQ36xB56xBB3x', bytes(NFT), bytes(DEST), 1, 1, 2, 7)
        nft = bytearray(465)
        authority = bytes(pda(CP, b'pool_authority'))
        pack_into('<I32sQBBI32s', nft, 0, 1, authority, 1, 0, 1, 1, bytes(pool))
        nft[165] = 1
        nft[166:234] = pack('<HH', 18, 64) + authority + bytes(NFT)
        nft[234:270] = pack('<HH', 3, 32) + authority
        nft[270:338] = pack('<HH', 19, 191) + authority + bytes(NFT)
        rows.update(pool=row(CP, pair), passivePosition=row(CP, pos),
                    passiveNFTAccount=row(TOKEN_2022, receipt), passive=row(TOKEN_2022, nft))
    return dict(keys={k: str(v) for k, v in keys.items()}, accounts=rows)


class HandoverTests(unittest.TestCase):
    def test_before_and_after(self):
        for program, start in ((INSTANT, 0), (INSTANT, NOW + 3), (INSTANT, NOW + 2 * DAY),
                               (SPLIT, NOW + DAY)):
            for fill in (0, 1):
                for limit in (0, 5_000_000_000):
                    with self.subTest(program=program, start=start, fill=fill, limit=limit):
                        batch = message(program, fill, start=start, limit=limit)
                        info = h.review_handoff(batch, ROUTER, MINT, REPLACEMENT, now=NOW)
                        self.assertEqual(info['window'], (start, start + DAY))
                        self.assertEqual(info['fill'], fill)
                        self.assertEqual(info['wallet_limit'], limit)
                        self.assertEqual(info['fees'], h.announcement_fees(batch[1]))
                        self.assertEqual(info['authority'], pda(program, b'auth', SALE))
                        for finalized in (False, True):
                            acc = Account(1, record(batch[1], finalized), program)
                            observed = h.validate_sale_account(SALE, acc, ROUTER, MINT, REPLACEMENT)
                            self.assertEqual(observed['window'], (start or NOW, (start or NOW) + DAY))
                            self.assertEqual(h.compare_terms(observed, fill=fill, wallet_limit=limit,
                                             window=info['window'], fees=info['fees'], destination=DEST), {})

    def test_frozen_rejections_are_independent(self):
        for program, fill, reason in ((INSTANT, 1, 'Instant.*first come'), (INSTANT, 0, 'Instant'),
                                      (SPLIT, 1, 'first come')):
            batch = message(program, fill, digest=FROZEN)
            with self.assertRaisesRegex(ValueError, reason):
                h.validate_escrow_handoff(batch, ROUTER, MINT, FROZEN)
            for finalized in (False, True):
                with self.assertRaisesRegex(ValueError, reason):
                    acc = Account(1, record(batch[1], finalized), program)
                    h.validate_sale_account(SALE, acc, ROUTER, MINT, FROZEN)
        batch = message(SPLIT, 0, digest=FROZEN, limit=0)
        # Same call and return contract as treasury/tests/lean_sale.py.
        self.assertEqual(h.validate_escrow_handoff(batch, ROUTER, MINT, FROZEN, now=NOW,
                         soft=25_000_000_000, hard=45_000_000_000, window=(NOW+DAY, NOW+2*DAY),
                         fees=h.decode_fees(FEES)), DEST)

    def test_terms_are_informational(self):
        ix = message()[1]
        d = bytearray(ix.data)
        pack_into('<3Q', d, 18, 7, 123_000_000_000, 8123)
        pack_into('<BQBQBQBQBQ', d, 46, 3, 2500, 1, 4_000_000, 4, 123, 2, 700_000, 1, 3)
        other = Instruction(INSTANT, bytes(d), ix.accounts)
        info = h.review_announcement(other, ROUTER, MINT, REPLACEMENT)
        self.assertEqual(h.compare_terms(info, soft=9, team=2500, protocol=123,
                         contributors=4_000_003, pool_bps=8123), {'soft': (9, 7)})
        with self.assertWarnsRegex(UserWarning, 'wallet_limit'):
            self.assertEqual(h.validate_announcement(other, ROUTER, MINT, REPLACEMENT,
                             wallet_limit=0, fees=h.STATIC_FEES), DEST)
        # Router adoption depends on custody, never sale accounting or timing.
        raw = bytearray(record(ix, True))
        raw[176:320] = bytes(144)
        raw[352:464] = bytes(112)
        info = h.validate_sale_account(SALE, Account(1, bytes(raw), INSTANT), ROUTER, MINT, REPLACEMENT)
        self.assertEqual(info['passiveNFTAccount'], pda(ATA, DEST, TOKEN_2022, NFT))

    def test_announcement_binding(self):
        transfer, ix = message()
        def reject(data=ix.data, metas=ix.accounts, program=INSTANT):
            with self.assertRaises(ValueError):
                h.validate_announcement(Instruction(program, data, metas), ROUTER, MINT, REPLACEMENT)
        reject(program=Pubkey.new_unique())
        reject(program=SPLIT)
        for raw in (ix.data[:303], ix.data[:-1], ix.data + bytes(2), ix.data[:304] + bytes(8)):
            reject(raw)
        for offset in (0, 1, 42, 43, 44, 45, 100, 132, 164, 195, 197, 199, 240, 272, 303):
            with self.subTest(offset=offset):
                reject(flip(ix.data, offset))
        reject(ix.data[:196] + b'\x02' + ix.data[197:])
        reject(metas=ix.accounts[:-1])
        for i in (0, 1, 2, 3, 4, 5, 6, 8, 9):
            metas = ix.accounts
            m = metas[i]
            metas[i] = AccountMeta(Pubkey.new_unique(), m.is_signer, m.is_writable)
            reject(metas=metas)
        for i, signer, writable in ((0, False, True), (0, True, False), (1, False, False),
                                     (2, False, False), (3, False, False), (5, True, False)):
            metas = ix.accounts
            metas[i] = AccountMeta(metas[i].pubkey, signer, writable)
            reject(metas=metas)
        wrong = Instruction(TOKEN, bytes([6, 0, 1]) + bytes(pda(SPLIT, b'auth', SALE)), transfer.accounts)
        for batch in ([ix], [ix, transfer], [wrong, ix], [transfer, ix, ix]):
            with self.assertRaises(ValueError):
                h.review_handoff(batch, ROUTER, MINT, REPLACEMENT)

    def test_sale_binding(self):
        data = record(message()[1], True)
        def reject(raw=data, owner=INSTANT, executable=False, lp_key=NFT):
            with self.assertRaises(ValueError):
                h.validate_sale_account(SALE, Account(1, raw, owner, executable),
                                        ROUTER, MINT, REPLACEMENT, lp_key=lp_key)
        reject(owner=SPLIT)
        reject(owner=Pubkey.new_unique())
        reject(executable=True)
        reject(raw=data[:-1])
        reject(raw=record(message()[1]))
        reject(lp_key=Pubkey.new_unique())
        reject(raw=data[:712] + bytes(32), lp_key=None)
        for offset in (0, 8, 9, 10, 11, 12, 13, 14, 16, 48, 80, 320, 464, 465, 466, 467,
                       472, 504, 536, 568, 601, 644, 676, 708, 712):
            with self.subTest(offset=offset):
                reject(flip(data, offset))

    def test_snapshot_custody(self):
        for finalized in (False, True):
            snap = snapshot(finalized)
            info = h.validate_snapshot(snap, ROUTER, MINT, REPLACEMENT)
            self.assertEqual(info['state'], 'finalized' if finalized else 'announced')
        for role, offset in (('escrow', 32), ('mint', 4), ('mint', 46), ('pool', 648),
                             ('passivePosition', 168), ('passiveNFTAccount', 32),
                             ('passiveNFTAccount', 64), ('passive', 36)):
            with self.subTest(role=role, offset=offset):
                snap = snapshot(role != 'escrow')
                row_data = snap['accounts'][role]['data']
                raw = base64.b64decode(row_data[0])
                row_data[0] = base64.b64encode(flip(raw, offset)).decode()
                with self.assertRaises(ValueError):
                    h.validate_snapshot(snap, ROUTER, MINT, REPLACEMENT)

    def test_offline_command(self):
        pins = ['--router', str(ROUTER), '--mint', str(MINT), '--sha256', REPLACEMENT.hex()]
        draft = None
        for mode, data in (('--instructions', [json.loads(ix.to_json()) for ix in message()]),
                           ('--sale', snapshot())):
            files = [json.dumps(data).encode()]
            args = [mode, 'input.json', *pins]
            if draft:
                draft['wallet_limit'] = 0
                files.append(json.dumps(draft).encode())
                args += ['--expected', 'draft.json']
            with patch.object(Path, 'read_bytes', side_effect=files), \
                    redirect_stdout(StringIO()) as out:
                h.main(args)
                draft = json.loads(out.getvalue())
                self.assertEqual(draft['wallet_limit'], 5_000_000_000)
        self.assertEqual(draft['differences'], {'wallet_limit': [0, 5_000_000_000]})
        with patch.object(Path, 'read_bytes', return_value=json.dumps(snapshot()).encode()), \
                redirect_stderr(StringIO()) as err, self.assertRaises(SystemExit):
            h.main(['--sale', 'input.json', *pins[:-1], FROZEN.hex()])
        self.assertIn('different ProgramData digest', err.getvalue())


if __name__ == '__main__':
    unittest.main()

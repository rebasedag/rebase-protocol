"""Public build and launch address checks. No RPC or private inputs."""
import base64
import hashlib
import json
import unittest
from pathlib import Path

from solders.pubkey import Pubkey
from solders.signature import Signature

from keeper.protocol import ATA, CP, GENESIS, LOADER, TOKEN, WSOL, unique_fields
from programs.bindings import keys_for_build
from programs.handover import public_plan
from programs.release import build_sbf

CONFIG = Path(__file__).resolve().parents[1] / "config"


def derive(owner, *seeds):
    return Pubkey.find_program_address([bytes(seed) for seed in seeds], owner)[0]


class PublicMainnetTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.path = CONFIG / "mainnet.json"
        cls.inputs = json.loads(cls.path.read_bytes(), object_pairs_hook=unique_fields)
        cls.bindings = keys_for_build(cls.path.read_bytes())
        cls.accounts = json.loads((CONFIG / "accounts.json").read_bytes(), object_pairs_hook=unique_fields)

    def test_public_role_map(self):
        self.assertEqual(public_plan(self.path), self.accounts)
        self.assertEqual(set(self.inputs), {"cluster", "market", "observer", "x", "fee_wallet"})
        self.assertEqual(self.inputs["cluster"], "mainnet-beta")
        for role, field in (("ROUTER", "market"), ("OBSERVER", "observer"),
                            ("X", "x"), ("FEE_WALLET", "fee_wallet")):
            self.assertEqual(str(self.bindings[role]), self.inputs[field])

    def test_published_build_inputs(self):
        record = json.loads((CONFIG / "build.json").read_bytes(), object_pairs_hook=unique_fields)
        self.assertEqual(record["bindings"], {k: str(v) for k, v in self.bindings.items()})
        self.assertEqual(set(record["elf_sha256"]), {"market", "observer"})
        for digest in record["elf_sha256"].values():
            self.assertRegex(digest, r"^[0-9a-f]{64}$")
        self.assertEqual(record, build_sbf.build_record(
            build_sbf.published_bindings(), build_sbf.source_pins(), record["elf_sha256"]))

    def test_finalization_matches_published_pair(self):
        record = json.loads((CONFIG / "deployment.json").read_bytes(), object_pairs_hook=unique_fields)
        build = json.loads((CONFIG / "build.json").read_bytes(), object_pairs_hook=unique_fields)
        self.assertEqual(record["cluster"], self.inputs["cluster"])
        self.assertEqual(record["genesis"], GENESIS)
        self.assertEqual(record["commitment"], "finalized")
        freeze = record["finalization"]
        self.assertEqual(freeze["upgrade_authorities"], {"market": None, "observer": None})
        self.assertIs(freeze["payloads_unchanged"], True)
        self.assertLessEqual(freeze["finalized_slot"], freeze["verification_slot"])
        self.assertEqual(freeze["verification_slot"], record["verification_slot"])
        self.assertEqual(set(record["programs"]), {"market", "observer"})
        for role, entry in record["programs"].items():
            self.assertEqual(entry["program"], self.inputs[role])
            program = Pubkey.from_string(entry["program"])
            self.assertEqual(entry["programdata"], str(derive(LOADER, program)))
            self.assertEqual(entry["sha256"], build["elf_sha256"][role])
            self.assertEqual(entry["bytes"], build["build"]["minimum_payload_bytes"][role])
            self.assertLess(entry["deployed_slot"], freeze["finalized_slot"])
        for receipt in (freeze, *record["programs"].values()):
            self.assertNotEqual(Signature.from_string(receipt["signature"]), Signature.default())

    def test_mint_receipts_and_metadata(self):
        record = json.loads((CONFIG / "mint.json").read_bytes(), object_pairs_hook=unique_fields)
        self.assertEqual(record["cluster"], self.inputs["cluster"])
        self.assertEqual(record["mint"], self.inputs["x"])
        for name in ("mint_creation", "destination_setup"):
            receipt = record[name]
            self.assertEqual(set(receipt), {"signature", "finalized_slot", "verification_slot"})
            self.assertNotEqual(Signature.from_string(receipt["signature"]), Signature.default())
            self.assertLessEqual(receipt["finalized_slot"], receipt["verification_slot"])
        program = Pubkey.from_string("metaqbxxUerdq28cj1RbAWkYQm3ybzjb6a8bt518x1s")
        metadata = record["metadata"]
        self.assertEqual(metadata["address"], str(derive(program, b"metadata", program, self.bindings["X"])))
        # CIDv1, raw content, SHA-256 with a 32-byte digest.
        digest = hashlib.sha256((CONFIG / "token-metadata.json").read_bytes()).digest()
        cid = "b" + base64.b32encode(b"\x01\x55\x12\x20" + digest).decode().rstrip("=").lower()
        self.assertTrue(metadata["uri"].endswith("/ipfs/" + cid))

    def test_damm_pair_and_vaults(self):
        x = self.bindings["X"]
        a, b = sorted([bytes(x), bytes(WSOL)], reverse=True)
        pool = derive(CP, b"cpool", a, b)
        self.assertEqual(self.bindings["POOL"], pool)
        self.assertEqual(self.bindings["VAULT_X"], derive(CP, b"token_vault", x, pool))
        self.assertEqual(self.bindings["VAULT_Y"], derive(CP, b"token_vault", WSOL, pool))

    def test_authority_and_positions(self):
        router = self.bindings["ROUTER"]
        mint = self.bindings["X"]
        authority = derive(router, b"mint")
        working = derive(router, b"lp")
        position = derive(router, b"position")
        self.assertEqual(len({router, mint, authority, working, position, self.bindings["FEE_WALLET"]}), 6)
        self.assertEqual(self.accounts["destination_seed"], "mint")
        self.assertEqual(self.accounts["authority_and_lp_recipient"], str(authority))
        self.assertEqual(self.accounts["recipient_x_ata"], str(derive(ATA, authority, TOKEN, mint)))
        self.assertEqual(self.accounts["lp"], str(working))
        self.assertEqual(self.accounts["workPosition"], str(derive(CP, b"position", position)))
        self.assertEqual(self.accounts["workNFTAccount"], str(derive(CP, b"position_nft_account", position)))
        self.assertTrue({"lpKey", "launch"}.isdisjoint(self.accounts))

    def test_farm_treasury_and_feed(self):
        for seed in ("farm", "treasury", "tick", "book", "asset", "proceeds", "working-x", "working-y"):
            self.assertEqual(self.accounts[seed], str(derive(self.bindings["ROUTER"], seed.encode())))
        for seed in ("price", "observations"):
            self.assertEqual(self.accounts[seed], str(derive(self.bindings["OBSERVER"], seed.encode())))

"""Public build and launch address checks. No RPC or private inputs."""
import json
import unittest
from pathlib import Path

from solders.pubkey import Pubkey

from keeper.protocol import ATA, CP, TOKEN, WSOL, unique_fields
from programs.bindings import keys_for_build
from programs.handover import public_plan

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

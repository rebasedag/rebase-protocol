"""Permissionless reBase LP fee collection. Builds unsigned instructions only."""
import argparse
from base64 import b64encode
from pathlib import Path

from solders.compute_budget import set_compute_unit_limit
from solders.hash import Hash
from solders.instruction import AccountMeta, Instruction
from solders.message import Message
from solders.pubkey import Pubkey
from solders.transaction import Transaction

from keeper.protocol import ATA, SYSTEM, TOKEN, V5, Release, pda, public_key, require

RECIPIENT = Pubkey.from_string("Ei5R9iiaRryKPpGzXt4ZJUjZq6Bc6WfyPEG64nya4KLZ")
LAYOUT = ("pool+ rx+ ry+ pool_authority event x+ y token cp lp workPosition+ "
          "workNFTAccount mint launch passivePosition+ passiveNFTAccount destX+ destY+")


def claim_instructions(keys):
    """The payer funds any missing recipient ATAs. Neither position changes hands."""
    roles = dict(keys)
    create = []
    for name, mint in (("destX", keys["x"]), ("destY", keys["y"])):
        address = roles[name] = pda(ATA, RECIPIENT, TOKEN, mint)
        accounts = (keys["payer"], address, RECIPIENT, mint, SYSTEM, TOKEN)
        metas = [AccountMeta(a, i == 0, i < 2) for i, a in enumerate(accounts)]
        create.append(Instruction(ATA, b"\x01", metas))
    claim = [AccountMeta(roles[name.rstrip("+")], False, name.endswith("+"))
             for name in LAYOUT.split()]
    require(len(set(meta.pubkey for meta in claim)) == len(claim), "duplicate claim account")
    return [*create, Instruction(keys["market"], b"\x07", claim)]


def unsigned(keys, blockhash):
    instructions = [set_compute_unit_limit(400_000), *claim_instructions(keys)]
    message = Message.new_with_blockhash(instructions, keys["payer"], blockhash)
    tx = Transaction.new_unsigned(message)
    require(message.signer_keys() == [keys["payer"]] and len(bytes(tx)) <= 1232,
            "unexpected fee claim transaction")
    return bytes(tx)


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    cli.add_argument("--config", required=True, type=Path)
    cli.add_argument("--pin", required=True, help="SHA-256 of the reviewed post-sale manifest")
    cli.add_argument("--payer", required=True, help="payer public address")
    cli.add_argument("--blockhash", required=True, help="recent Solana mainnet blockhash")
    args = cli.parse_args()
    release = Release.load(args.config, args.pin)
    require(release.abi == V5, "expected DAMM v2")
    keys = release.addresses(public_key(args.payer))
    print(b64encode(unsigned(keys, Hash.from_string(args.blockhash))).decode("ascii"))

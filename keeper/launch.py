"""Identity and handover fields shared by the frozen Lean SOL DAMM v2 launchers."""

from solders.pubkey import Pubkey

from .protocol import ATA, LEAN_BUILDS, SYSTEM, TOKEN, damm_pool, inherited_position, pda, require


def decode_sale(keys, raw, market_hash, last_tick=None):
    """Return the expected DAMM creator. The old last_tick argument is unused."""
    require(isinstance(keys.get("lean"), Pubkey) and keys["lean"] in LEAN_BUILDS, "unsupported leanProgram")
    require(len(raw) == 744 and raw[:8] == b"LLAUNCH1"
            and raw[9:16] == bytes([0, 3, 2, 6, 9, 0, 0]),
            "expected finalized Lean SOL DAMM sale")
    creator, auth_bump = Pubkey.find_program_address(
        [b"auth", bytes(keys["launch"])], keys["lean"])
    require(raw[8] == auth_bump and raw[48:80] == bytes(pda(ATA, creator, TOKEN, keys["x"])),
            "wrong Lean launch authority bump or escrow")
    require(raw[16:48] == bytes(keys["x"]) and not any(raw[80:112])
            and raw[320:352] == bytes(keys["pool"]) == bytes(damm_pool(keys["x"])),
            "wrong Lean mint or pool")

    mint, bump = Pubkey.find_program_address([b"mint"], keys["market"])
    require(keys["mint"] == mint and raw[464:472] == bytes([1, 0, 4, bump]) + bytes(4)
            and raw[472:504] == bytes(keys["market"]) and raw[504:536].hex() == market_hash
            and raw[536:568] == bytes(mint) and raw[568:600] == b"mint" + bytes(28)
            and raw[644:676] == bytes(mint),
            "wrong Lean protocol, mint authority or LP destination")
    require(raw[601] == 1 and not any(raw[676:712]), "expected unlocked Lean DAMM LP")
    lp_key = Pubkey.from_bytes(raw[712:744])
    inherited = inherited_position(mint, lp_key)
    require(lp_key != SYSTEM and all(keys.get(role) == key for role, key in inherited.items()),
            "wrong Lean lpKey or custody")
    return creator

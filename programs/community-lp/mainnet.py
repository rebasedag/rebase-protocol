"""Read-only verification of the deployed community LP image and DAMM venue."""
from argparse import ArgumentParser
from hashlib import sha256
from client import CFG, CP, POOL, X, Y, Pubkey, pda, TOKEN
from preflight import CONFIG_HASH, DAMM_HASH, LOADER, public_rpc, raw, require

PROGRAM = Pubkey.from_string('H5vY6NAKZkAqwdyFPXZB5VGkYJEwHBw5DymQn6QYcnjQ')
IMAGE = 'f26e1b6e8ed86a1fbea5abbedeef1350136d706fe5dc6ec19fc85f501e8851d6'


def verify(frozen=False):
    require(public_rpc("getGenesisHash", []) == "5eykt4UsFv8P8NJdTREpY1vzqKqZKvdpKuc147dw2N9d", "Wrong cluster")
    venue = pda(PROGRAM, b"venue")
    vaults = [pda(CP, b"token_vault", mint, POOL) for mint in (X, Y)]
    keys = [PROGRAM, pda(LOADER, PROGRAM), CP, pda(LOADER, CP), CFG, venue, POOL, *vaults]
    answer = public_rpc("getMultipleAccounts", [list(map(str, keys)), {
        "commitment": "finalized", "encoding": "base64"}])
    rows = answer["value"]
    require(len(rows) == len(keys) and all(rows), "Missing program or pool")
    for idx, expected in [(0, IMAGE), (2, DAMM_HASH)]:
        program, data = rows[idx:idx+2]
        require(program["owner"] == data["owner"] == str(LOADER)
                and program["executable"] and not data["executable"]
                and raw(program) == bytes([2, 0, 0, 0]) + bytes(keys[idx+1]), "Wrong loader link")
        payload = raw(data)
        require(payload[:4] == bytes([3, 0, 0, 0]) and payload[12] in (0, 1)
                and sha256(payload[45:]).hexdigest() == expected, "Unexpected program bytes")
        authority = Pubkey(payload[13:45]) if payload[12] else None
        print(keys[idx], "upgrade authority", authority)
        if idx == 0 and frozen:
            require(authority is None, "LP wrapper is still upgradeable")
    config, record, pool = rows[4:7]
    require(config["owner"] == str(CP) and sha256(raw(config)).hexdigest() == CONFIG_HASH,
            "Configuration changed")
    require(POOL == pda(CP, b"pool", CFG, *sorted([bytes(X), bytes(Y)], reverse=True)),
            "Incorrect pool address")
    d = raw(pool)
    require(pool["owner"] == str(CP) and len(d) == 1112 and d[:8].hex() == 'f19a6d0411b16dbc'
            and d[168:296] == b"".join(map(bytes, [X, Y, *vaults]))
            and record["owner"] == str(PROGRAM) and raw(record) == b"RBLPOOL1"+d[648:680],
            "Wrong venue or creator")
    require(int.from_bytes(d[8:16], "little") == 20_000_000 and not any(d[16:40])
            and d[56] == d[481] == d[485] == 0 and d[484] == d[486] == d[696] == 1,
            "Check pool status and swap fees")
    for row, mint in zip(rows[7:], [X, Y], strict=True):
        require(row["owner"] == str(TOKEN) and raw(row)[:64] ==
                bytes(mint) + bytes(pda(CP, b"pool_authority")), "Wrong vault")
    print("Finalized slot", answer["context"]["slot"], "verified fixed 2% pool", POOL)


if __name__ == "__main__":
    parser = ArgumentParser(description=__doc__)
    parser.add_argument("--require-frozen", action="store_true")
    verify(parser.parse_args().require_frozen)

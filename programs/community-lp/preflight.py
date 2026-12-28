"""Read-only public mainnet dependency check. No transaction or signing capability."""
from base64 import b64decode
from hashlib import sha256
from json import dumps, loads
from urllib.request import Request, urlopen
from client import CP, CFG, POOL, X, Y, Pubkey, pda

LOADER = Pubkey.from_string("BPFLoaderUpgradeab1e11111111111111111111111")
CONFIG_HASH = "46d4f325c6cf3ca1090c6f06e5221d43bb787c60bc30b0800f87f254cff3ccbc"
DAMM_HASH = "d4fc8fcaab6d71d1515be7350324d5b767ccc3a68d16fd272809503b79e3c72f"


def public_rpc(method, params):
    body = dumps({"jsonrpc": "2.0", "id": 1, "method": method, "params": params}).encode()
    request = Request("https://api.mainnet-beta.solana.com", body, {"Content-Type": "application/json"})
    with urlopen(request, timeout=30) as response:
        payload = loads(response.read())
    if "error" in payload:
        raise RuntimeError(payload["error"])
    return payload["result"]


def require(test, message):
    if not test:
        raise ValueError(message)


def raw(account):
    return b64decode(account["data"][0], validate=True)


def check():
    require(public_rpc("getGenesisHash", []) == "5eykt4UsFv8P8NJdTREpY1vzqKqZKvdpKuc147dw2N9d", "Wrong cluster")
    venue = pda(CP, b"pool", CFG, *sorted([bytes(X), bytes(Y)], reverse=True))
    require(venue == POOL, "Wrong deterministic address")
    program_data = pda(LOADER, CP)
    vaults = [pda(CP, b"token_vault", mint, venue) for mint in [X, Y]]
    keys = [CP, program_data, CFG, venue, *vaults]
    result = public_rpc("getMultipleAccounts", [list(map(str, keys)), {
        "encoding": "base64", "commitment": "finalized"}])
    cp, binary, cfg, pool, vx, vy = result["value"]
    require(cp["executable"] and cp["owner"] == str(LOADER)
            and raw(cp) == bytes([2,0,0,0]) + bytes(program_data), "Unexpected DAMM program")
    require(binary["owner"] == str(LOADER) and raw(binary)[:4] == bytes([3,0,0,0])
            and sha256(raw(binary)[45:]).hexdigest() == DAMM_HASH, "Retest updated DAMM")
    require(cfg["owner"] == str(CP) and sha256(raw(cfg)).hexdigest() == CONFIG_HASH,
            "Retest updated config")
    require(all(v is None or (v["owner"] == str(Pubkey.default()) and not raw(v))
                for v in [pool, vx, vy]), "Pool or vault already initialized")
    print("Finalized slot", result["context"]["slot"], "config and DAMM match, pool and vaults uninitialized.")
    print("DAMM upgrade authority present:", raw(binary)[12] == 1)


if __name__ == "__main__":
    check()

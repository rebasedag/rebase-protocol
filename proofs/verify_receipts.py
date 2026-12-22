"""Check the published Lean Client signatures, model inputs and release hashes."""
import argparse
from hashlib import sha256
import io
import json
from pathlib import Path
import tarfile
from urllib.request import urlopen

from solders.pubkey import Pubkey
from solders.signature import Signature

HERE = Path(__file__).resolve().parent
CHECKER = Pubkey.from_string("9k2DGopvP37JuN5BEhZgzR6j19QH2xPW8ENJi1LPLiRC")
ENV = "2b3627611d0984189b16cce3d4f8d73b5dab4292b07a54ca729686cb32330c85"
API = "https://vault-api-production-0901df16.up.railway.app/api/proofs/"


def require(ok, message):
    if not ok:
        raise ValueError(message)


def signed(item, kind, deployment, statement):
    raw = item["record"].encode()
    digest = sha256(raw)
    require(item["hash"] == digest.hexdigest(), "record hash differs")
    message = b"\xfflean-proof-market verdict v1\n" + digest.digest()
    signature = Signature.from_string(item["signature"])
    require(signature.verify(CHECKER, message), "invalid checker signature")
    result = json.loads(raw)
    expected = dict(v=1, kind=kind, cluster="mainnet-beta", env_hash=ENV,
                    program=deployment["program"], build_hash=deployment["sha256"],
                    statement_hash=statement)
    require(expected.items() <= result.items(), "wrong subject or environment")
    return result


def verify(directory, deployment, online):
    receipt = json.loads((directory / "receipt.json").read_bytes())
    # The statement identifier hashes a sorted file manifest, using LF line endings.
    inputs = {"program.so": deployment["sha256"]}
    for filename in ("Bounty.lean", "Bounty/Sanity.lean", "README.md", "bounty.json"):
        data = (directory / filename).read_text(encoding="utf-8").encode()
        inputs[filename] = sha256(data).hexdigest()
    manifest = "".join(f"{digest}  {name}\n" for name, digest in sorted(inputs.items()))
    statement = sha256(manifest.encode()).hexdigest()
    preflight = signed(receipt["preflight"], "preflight", deployment, statement)
    require(preflight["result"] == "ok" and preflight["chain_match"] == "match",
            "preflight did not match mainnet")
    proof = signed(receipt["proof"], "proof", deployment, statement)
    require(proof["result"] == "accepted" and
            proof["preflight_hash"] == receipt["preflight"]["hash"], "wrong proof or preflight")
    publish = ("Lean Proofs (mainnet-beta)\nPublish this proof for free. No transaction or reward.\n"
               f"program: {proof['program']}\nstatement: {statement}\narchive: {proof['archive_sha256']}\n")
    proof_id = sha256((publish + proof["prover"]).encode()).hexdigest()
    require(proof_id == receipt["id"], "proof ID differs")
    if online:
        with urlopen(API + proof_id + "/archive", timeout=30) as response:
            archive = response.read(2**21)
        require(sha256(archive).hexdigest() == proof["archive_sha256"], "solution archive differs")
        with tarfile.open(fileobj=io.BytesIO(archive), mode="r:gz") as tar:
            require(tar.getnames() == ["Solution.lean"] and tar.getmember("Solution.lean").isfile(),
                    "unexpected archive contents")
            solution = (directory / "Solution.lean").read_text(encoding="utf-8").encode()
            require(tar.extractfile("Solution.lean").read() == solution, "local solution differs")
    print(directory.name, "accepted", "https://leanclient.app/proofs/" + proof_id)


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--online", action="store_true", help="also compare Solution.lean to each signed archive")
    args = cli.parse_args()
    releases = json.loads((HERE.parent / "config/deployment.json").read_bytes())["programs"]
    for claim in ("observer", "rates", "router", "farm"):
        verify(HERE / claim, releases["observer" if claim == "observer" else "market"], args.online)

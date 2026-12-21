"""Compile the local Directory claims in fresh directories with the checker version."""
import argparse
import hashlib
import os
from pathlib import Path
import re
import subprocess
import tempfile

BASE = Path(__file__).resolve().parent
ALLOWED = {"propext", "Classical.choice", "Quot.sound"}


def run(compiler, claim):
    with tempfile.TemporaryDirectory(prefix="rebase-lean-") as path:
        work = Path(path)
        env = {"PATH": str(compiler.parent), "HOME": path, "LEAN_PATH":path,
               "TEMP":path, "TMP":path, "LEAN_NUM_THREADS":"3"}
        if os.name == "nt":
            env["SystemRoot"] = os.environ["SystemRoot"]
        else:
            env["PATH"] += ":/usr/bin:/bin"
        def lean(*args):
            result = subprocess.run([str(compiler),*args], env=env, cwd=path,
                                    stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                                    encoding="utf-8", timeout=180)
            if result.returncode:
                raise RuntimeError(result.stdout[:1600])
            return result.stdout.strip()
        version = lean("--version")
        if "version 4.36.0," not in version or "611c117bfaf7" not in version:
            raise ValueError(version)
        print(version, flush=True)
        (work/"Bounty").mkdir()
        for stem in ("Bounty", "Bounty/Sanity", "Solution"):
            name = stem + ".lean"
            data = (BASE/claim/name).read_text(encoding="utf-8").strip() + "\n"
            (work/name).write_bytes(data.encode())
            print(hashlib.sha256(data.encode()).hexdigest(),name, flush=True)
            out = lean("-DwarningAsError=true","-o",stem+".olean",name)
            if out: print(out)
        targets = ("Solution.target", "Bounty.Sanity.satisfiable", "Bounty.Sanity.discriminates")
        (work/"Check.lean").write_text("import Solution\nimport Bounty.Sanity\nexample : Bounty.Target := Solution.target\n"
            + "".join("#print axioms " + target + "\n" for target in targets))
        audit = lean("-DwarningAsError=true","Check.lean")
        for target in targets:
            prefix = re.escape("'" + target + "' ")
            if re.search("^" + prefix + "does not depend on any axioms$", audit, re.M):
                continue
            m = re.search("^" + prefix + r"depends on axioms: \[(.*)\]$",audit,re.M)
            if not m or not set(m[1].split(", ")).issubset(ALLOWED):
                raise ValueError(audit)
        print(claim,audit)


if __name__=="__main__":
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("lean", type=Path)
    parser.add_argument("claims", nargs="+", choices=("observer","router","farm","rates"))
    args=parser.parse_args()
    for name in args.claims:
        run(args.lean.resolve(strict=True),name)

"""Check standalone and directory proofs offline. --sync regenerates the two split files."""
import argparse
import os
from pathlib import Path
import re
import subprocess
import tempfile

ROOT = Path(__file__).resolve().parent
DIRECTORY = ROOT / "directory"
DEFAULT = (ROOT.parents[2] / ".local/lean-4.36.0-windows/bin/lean.exe" if os.name == "nt"
           else Path.home() / ".cache/bungeefi-lean/lean-4.36.0-linux/bin/lean")
LEAN = os.environ.get("LEAN", str(DEFAULT))


def split_sources(sync):
    source = (ROOT / "Revenue.lean").read_text(encoding="utf-8")
    model, solution = source.split("-- Proofs\n")
    model = model.replace("namespace RevenueStake\n", "namespace Bounty\n")
    solution = solution.strip().removesuffix("end RevenueStake").strip()
    solution = solution.replace("theorem target : Target", "theorem target : Bounty.Target")
    files = {
        "Bounty.lean": model.rstrip() + "\n\nend Bounty\n",
        "Solution.lean": ("import Bounty\n\nset_option autoImplicit false\n"
                          "namespace Solution\nopen Bounty\n\n" + solution + "\n\nend Solution\n"),
    }
    for name, expected in files.items():
        path = DIRECTORY / name
        if sync:
            path.write_bytes(expected.encode("utf-8"))
        if path.read_text(encoding="utf-8") != expected:
            raise SystemExit(f"{name} differs from Revenue.lean. Use --sync to regenerate.")


def verify():
    with tempfile.TemporaryDirectory(dir=ROOT, prefix=".lean-check-") as tmp:
        work = Path(tmp)
        (work / "Bounty").mkdir()
        env = dict(os.environ, LEAN_PATH=tmp, TMPDIR=tmp, TEMP=tmp, TMP=tmp, LEAN_NUM_THREADS="1")

        def run(*args, cwd=DIRECTORY, stdin=None):
            result = subprocess.run([LEAN, *args], cwd=cwd, env=env, encoding="utf-8",
                                    input=stdin, stdout=subprocess.PIPE,
                                    stderr=subprocess.STDOUT, timeout=120)
            if result.stdout:
                print(result.stdout.rstrip(), flush=True)
            result.check_returncode()
            return result.stdout

        if "version 4.36.0," not in run("--version"):
            raise SystemExit("Lean 4.36.0 required")
        opts = ["-j1", "-DwarningAsError=true"]
        run(*opts, "Revenue.lean", cwd=ROOT)
        print("Revenue.lean passed", flush=True)
        for stem in ("Bounty", "Bounty/Sanity", "Solution"):
            run(*opts, "-o", str(work / (stem + ".olean")), stem + ".lean")
            print(stem + ".lean passed", flush=True)
        targets = ["Solution.target", "Bounty.Sanity.satisfiable", "Bounty.Sanity.discriminates"]
        output = run(*opts, "--stdin", cwd=work, stdin=(
            "import Solution\nimport Bounty.Sanity\nexample : Bounty.Target := Solution.target\n"
            + "".join("#print axioms " + t + "\n" for t in targets)))
        for target in targets:
            match = re.search("^'" + re.escape(target) +
                              r"' (?:does not depend on any axioms|depends on axioms: \[([^]]*)\])$",
                              output, re.M)
            if not match or (match[1] and not set(match[1].split(", ")) <=
                             {"propext", "Classical.choice", "Quot.sound"}):
                raise SystemExit(f"Unexpected axiom report for {target}")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--sync", action="store_true")
    parser.add_argument("--sources-only", action="store_true")
    args = parser.parse_args()
    split_sources(args.sync)
    if not args.sources_only:
        verify()

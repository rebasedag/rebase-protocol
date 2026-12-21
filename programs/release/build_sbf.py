"""Reproduce the mainnet SBF pair offline on Linux or WSL with cached tools and crates."""
import argparse
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tempfile
import tomllib

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
TARGET = "sbpfv3-solana-solana"
TOOLCHAIN = "1.95.0-sbpf-solana-v1.57"
TOOLS = {
    "rust/bin/cargo": "c13a2c6dc68b95a0fd494d65a299264e4ad027544759a7291f6ccfcda4264603",
    "rust/bin/rustc": "f7a4ec1b62e27fa990de4c9bd3c38eb7a5ba0a4f41b2e0929a0631c68c9c6e78",
    "rust/lib/librustc_driver-2a4df693b7fcbc1e.so": "a8183361c7d671acdc139688a525cb598adab323cd7a05e49bf21dd1b0db071d",
    "rust/lib/rustlib/x86_64-unknown-linux-gnu/bin/rust-lld":
        "5ed7b9f23fb5ba6930e39c3df877baffddcc596390eacc537980772671c517b8",
    "llvm/bin/ld.lld": "e54c88f3021702b13527e4b255e0e299420ebe11d17ece99a338a5d789ef18ed",
    "llvm/bin/llvm-objcopy": "270cf4f66c8b504875d8b5a34161a44a9d00f3e7f1f483cf8e1323a4610ed17b",
}
BINDINGS = ("ROUTER", "OBSERVER", "X", "FEE_WALLET", "POOL", "VAULT_X", "VAULT_Y")
CRATES = {"treasury": "market", "observation": "observer"}
REGISTRY = "index.crates.io-1949cf8c6b5b557f"
# Virtual prefixes for Rust file!() and panic locations.
RUST_SOURCE_ROOT = "/src/rebase"
RUST_CARGO_ROOT = "/cargo"
RUSTC_METADATA = {name: "rebase-v5-" + name
                  for name in ("farm_lab", "treasury_lab", "observation_lab")}

# Cargo hashes the checkout path into local crate metadata. Preserve its
# extra-filename and every other argument, including all dependency flags.
WRAPPER = f"""#!/usr/bin/env python3
import os
import sys

metadata = {RUSTC_METADATA!r}
args = sys.argv[1:]
crate = None
for i, arg in enumerate(args):
    if arg == "--crate-name":
        crate = args[i + 1]
    elif arg.startswith("--crate-name="):
        crate = arg.split("=", 1)[1]
if crate in metadata:
    value = "metadata=" + metadata[crate]
    for i, arg in enumerate(args):
        if arg.startswith("metadata=") and args[i - 1] == "-C":
            args[i] = value
        elif arg.startswith("-Cmetadata="):
            args[i] = "-C" + value
os.execvp(args[0], args)
""".encode("ascii")


# Loader-v3 preserves the original allocation and zero-fills any unused tail
# on upgrade. The Fair Launch handover hashes that complete payload.
DEPLOYED_CAPACITY = {"market": 219256, "observer": 84368}


def recipe():
    return {
        "recipe": "rebase-v5-sbf-3", "target": TARGET, "features": ["mainnet"],
        "minimum_payload_bytes": DEPLOYED_CAPACITY,
        "locked": True, "offline": True, "clean_passes": 2, "toolchain": TOOLCHAIN,
        "tools_sha256": TOOLS, "rustc_metadata": RUSTC_METADATA,
        "rustc_wrapper_sha256": hashlib.sha256(WRAPPER).hexdigest(),
        "remap_path_prefix": {"source": RUST_SOURCE_ROOT, "cargo": RUST_CARGO_ROOT},
    }


def source_pins():
    paths = [HERE / "build_sbf.py"]
    for crate in (*CRATES, "farm"):
        base = ROOT / "programs" / crate
        if (base / "build.rs").exists():
            raise ValueError("review new build script first")
        paths.extend((base / "Cargo.toml", base / "Cargo.lock"))
        paths.extend((base / "src").rglob("*.rs"))
    if not all(p.resolve() == p and p.is_file() for p in paths):
        raise ValueError("redirected or missing source")
    return {p.relative_to(ROOT).as_posix(): hashlib.sha256(p.read_bytes()).hexdigest()
            for p in paths}


def build_record(values, sources, hashes):
    return {"bindings": dict(zip(BINDINGS, values, strict=True)), "build": recipe(),
            "source_sha256": sources, "elf_sha256": hashes}


def published_bindings():
    """Read the published account map. keeper.test_mainnet checks PDA derivation separately."""
    def unique(pairs):
        fields = dict(pairs)
        if len(fields) != len(pairs):
            raise ValueError("duplicate configuration field")
        return fields

    def read(name):
        path = ROOT / "config" / name
        if path.resolve() != path:
            raise ValueError("redirected configuration")
        data = json.loads(path.read_bytes(), object_pairs_hook=unique)
        if not isinstance(data, dict) or data.get("cluster") != "mainnet-beta":
            raise ValueError("expected mainnet configuration")
        return data

    addresses, accounts = read("mainnet.json"), read("accounts.json")
    fields = ("router", "observer", "mint", "fee_wallet", "pool", "rx", "ry")
    values = [accounts.get(field) for field in fields]
    if addresses != dict(cluster="mainnet-beta", market=values[0], observer=values[1],
                         x=values[2], fee_wallet=values[3]):
        raise ValueError("published addresses and account map disagree")
    return values


def checked_file(path, expected):
    with path.open("rb") as stream:
        if hashlib.file_digest(stream, "sha256").hexdigest() != expected:
            raise ValueError(f"hash mismatch: {path.name}")


def cache_registry(dest):
    """Copy only locked public archives and sparse index entries into a fresh Cargo home."""
    source = Path.home() / ".cargo/registry"
    seen = set()

    def copy(name, checksum=None):
        if (name, checksum) in seen:
            return
        path = dest / name
        if not path.exists():
            path.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(source / name, path)
        if checksum:
            checked_file(path, checksum)
        seen.add((name, checksum))

    copy(f"index/{REGISTRY}/config.json")
    for crate in CRATES:
        lock = tomllib.loads((ROOT / "programs" / crate / "Cargo.lock").read_text())
        for pkg in lock["package"]:
            name, version = pkg["name"], pkg["version"]
            if "source" not in pkg and name in (crate + "-lab", "farm-lab"):
                continue
            if (pkg.get("source") != "registry+https://github.com/rust-lang/crates.io-index"
                    or not re.fullmatch(r"[a-zA-Z0-9_-]+", name)
                    or not re.fullmatch(r"[\w.+-]+", version)
                    or not re.fullmatch(r"[0-9a-f]{64}", pkg["checksum"])):
                raise ValueError("unexpected dependency in lockfile")
            n = name.lower()
            prefix = (str(len(n)) if len(n) < 3 else "3/" + n[0] if len(n) == 3
                      else n[:2] + "/" + n[2:4])
            copy(f"index/{REGISTRY}/.cache/{prefix}/{n}")
            copy(f"cache/{REGISTRY}/{name}-{version}.crate", pkg["checksum"])


def build(out, values, *, published=False):
    if not re.fullmatch("[a-z][a-z0-9_-]{0,47}", out):
        raise ValueError("invalid run name")
    run = HERE / ".local" / out
    if run.resolve() != run:
        raise ValueError("redirected run directory")
    if published:
        if values:
            raise ValueError("cannot override published bindings")
        values = published_bindings()
    if len(values) != len(BINDINGS) or not all(
            isinstance(v, str) and re.fullmatch("[1-9A-HJ-NP-Za-km-z]{32,44}", v) for v in values):
        raise ValueError("expected seven public bindings")
    if published:
        run.mkdir(parents=True, exist_ok=False)
    if not run.is_dir() or any(run.iterdir()):
        raise ValueError("expected empty run directory")
    sources = source_pins()
    for base in (ROOT, *ROOT.parents):
        if any((base / ".cargo" / file).exists() for file in ("config", "config.toml")):
            raise ValueError("unexpected Cargo configuration in build path")
    tools = Path.home() / ".cache/solana/v1.57/platform-tools"
    for file, digest in TOOLS.items():
        checked_file(tools / file, digest)
    # A checkout on a Windows mount may not support executable file modes.
    with tempfile.TemporaryDirectory(dir=run) as name, tempfile.TemporaryDirectory(dir="/tmp") as tmp:
        scratch = Path(name)
        wrapper = Path(tmp) / "rustc-wrapper"
        wrapper.write_bytes(WRAPPER)
        wrapper.chmod(0o700)
        cache_registry(scratch / "cargo/registry")
        env = {
            "HOME": name, "CARGO_HOME": str(scratch / "cargo"), "TMPDIR": name,
            "PATH": f"{tools}/rust/bin:{tools}/llvm/bin:/usr/bin:/bin",
            "RUSTC_WRAPPER": str(wrapper),
            "CARGO_NET_OFFLINE": "true", "CARGO_INCREMENTAL": "0", "SOURCE_DATE_EPOCH": "0",
            # rustc uses the last matching prefix. The cache lives under ROOT.
            "CARGO_ENCODED_RUSTFLAGS": "\x1f".join((
                f"--remap-path-prefix={ROOT}={RUST_SOURCE_ROOT}",
                f"--remap-path-prefix={scratch}/cargo={RUST_CARGO_ROOT}")),
            **{"REBASE_" + key: value for key, value in zip(BINDINGS, values)},
        }
        leaks = [scratch.name.encode(), os.fsencode(tmp), b"programs/release/.local/"]
        for path in (ROOT, Path.home()):
            if path not in (Path(RUST_SOURCE_ROOT), Path(RUST_CARGO_ROOT)):
                leaks.append(os.fsencode(path) + b"/")
        outputs = {}
        for attempt in (1, 2):
            target = scratch / f"target{attempt}"
            env["CARGO_TARGET_DIR"] = str(target)
            for crate, role in CRATES.items():
                print(f"SBF pass {attempt}/2: {crate}", flush=True)
                subprocess.run([tools / "rust/bin/cargo", "build", "--frozen", "--locked", "--offline",
                                "--release", "--target", TARGET, "--features", "mainnet",
                                "--manifest-path", f"programs/{crate}/Cargo.toml"],
                               cwd=ROOT, env=env, check=True)
                result = scratch / f"{role}-{attempt}.so"
                subprocess.run([tools / "llvm/bin/llvm-objcopy", "--strip-all",
                                target / TARGET / "release" / f"{crate}_lab.so", result],
                               cwd=ROOT, env=env, check=True)
                payload = result.read_bytes()
                if payload[:4] != b"\x7fELF" or int.from_bytes(payload[48:52], "little") != 3:
                    raise ValueError(f"expected sBPF v3 for {role}")
                if any(prefix in payload for prefix in leaks):
                    raise ValueError(f"local build path leaked into {role}")
                payload = payload.ljust(DEPLOYED_CAPACITY[role], b"\0")
                if attempt == 1:
                    outputs[role] = payload
                elif payload != outputs[role]:
                    raise ValueError(f"clean builds differ for {role}")
        if sources != source_pins() or (published and values != published_bindings()):
            raise ValueError("inputs changed during build")
        hashes = {role: hashlib.sha256(data).hexdigest() for role, data in outputs.items()}
        record = build_record(values, sources, hashes)
        for role, data in outputs.items():
            with (run / f"{role}.so").open("xb") as stream:
                stream.write(data)
        with (run / "build.json").open("xb") as stream:
            stream.write((json.dumps(record, indent=2, sort_keys=True) + "\n").encode())
        for role, digest in hashes.items():
            print(f"{digest}  {role}.so")


def main():
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    parser.add_argument("run", help="run name under programs/release/.local")
    parser.add_argument("--published", action="store_true",
                        help="create a fresh run using config/mainnet.json and config/accounts.json")
    parser.add_argument("bindings", nargs="*", help="for a prepared empty run: " + " ".join(BINDINGS))
    args = parser.parse_args()
    build(args.run, args.bindings, published=args.published)


if __name__ == "__main__":
    os.umask(0o077)
    try:
        main()
    except (ValueError, OSError, subprocess.CalledProcessError) as exc:
        sys.exit(f"STOP: {exc}")

"""Screen and simulate unsigned DAMM v2 keeper calls or an explicit historical comparison."""

import argparse
import json
import os
import random
import sys
import time
from pathlib import Path

from . import damm
from .accounts import Bank
from .protocol import ABI, V3, V4, V5, VERSIONS, Refused, Release, public_key, require
from .rpc import RPC, number


def poll(rpc, release, keys, action, prepare, **v4_options):
    require((release.abi == V4 and action == "request") or (action != "request" and not v4_options),
            "unsupported keeper action or options")
    slot, rows = rpc.accounts(keys)
    bank = Bank(release, keys, slot, rows)
    if release.abi == V4 and action in ("auto", "request", "reprice"):
        address = bank.v4_lookup(action)
        if address is not None:
            require(address not in keys.values() and address != release.fee_wallet,
                    "aliased request address")
            keys = dict(keys, request=address)
            # Never combine a provider result with tick or price data from a previous bank.
            slot, rows = rpc.accounts(keys)
            bank = Bank(release, keys, slot, rows)
    now, feed, eligible = bank.snapshot(action)
    at, price, high, prior = feed
    report = dict(cluster="mainnet-beta", abi=release.abi, payer=str(keys["payer"]), slot=slot,
                  unixTime=now, priceTime=at, price=price, runningHigh=high, priorHigh=prior,
                  mode="prepare" if prepare else "dry-run", candidates=[], failures=[])
    if release.abi != V3:
        keys = dict(keys, fee_wallet=release.fee_wallet)
        report.update(mintReference=bank.reference, eligibleAt=bank.eligible_at)
    if release.abi == V4:
        if action == "request":
            from . import live

            quote = live.request_quote(keys, bank.live_accounts, now)
            report.update(request=str(quote.request), oraoFeeLamports=quote.fee_lamports)
        elif bank.tick is not None:
            report["request"] = str(bank.tick.request) if bank.tick.request else None
    if release.abi == V5:
        report.update(pool=str(keys["pool"]), **bank.monitor)
    for name in eligible:
        if action != "auto" and action != name:
            continue
        try:
            candidate = rpc.candidate(keys, name, slot, prepare, abi=release.abi,
                                      accounts=bank.live_accounts, now=now, **v4_options)
            report["candidates"].append(candidate)
        except Refused as exc:
            report["failures"].append(dict(action=name, error=str(exc)))
    if release.abi == V5 and any(c["action"] == "observe" for c in report["candidates"]):
        report["signerGuidance"] = ("Confirm observe first, then refresh the snapshot. "
                                    "If eligible, re-simulate reprice before signing it.")
    if not report["candidates"] and not report["failures"]:
        report["idle"] = ("waiting for fresh observations" if not price or now - at > 90
                          else "no eligible work")
        if release.abi != V3 and price and now - at <= 90 and action in ("auto", "reprice"):
            if release.abi == V4 and bank.tick.request is None:
                report["idle"] = "no request committed"
            elif release.abi == V4 and bank.eligible_at is None:
                report["idle"] = "waiting for ORAO fulfillment"
            elif now < bank.eligible_at:
                report["idle"] = "waiting for settlement time"
    return report


def main(argv=None):
    version = argparse.ArgumentParser(add_help=False, allow_abbrev=False)
    version.add_argument("--version", choices=VERSIONS, default="v5",
                         help="require this pinned ABI (default v5 DAMM v2)")
    selected, _ = version.parse_known_args(argv)
    production = VERSIONS[selected.version] == V5
    parser = argparse.ArgumentParser(prog="python -m keeper", parents=[version],
                                     description=__doc__, allow_abbrev=False)
    parser.add_argument("--config", type=Path, required=True, help="reviewed mainnet manifest")
    parser.add_argument("--payer", required=True, help="external payer public address only")
    actions = list(damm.ABI) if production else list(ABI)
    if selected.version == "v4":
        actions.append("request")
        parser.add_argument("--consent", action="store_true", help="allow one archived v4 request simulation")
        parser.add_argument("--max-fee-lamports", type=int, help="v4 request fee cap, excluding rent and network fees")
    parser.add_argument("--action", choices=["auto", *actions], default="auto",
                        help="auto checks observations, swaps and settlement on each poll")
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--once", action="store_true", help="one snapshot (default)")
    mode.add_argument("--watch", action="store_true",
                      help="poll every 50-70 seconds until interrupted" if production else "poll a finite number of times")
    parser.add_argument("--polls", type=int, help="stop watch after this many polls" if production
                        else "watch count, 1-1000 (default 10)")
    if not production:
        parser.add_argument("--interval", type=int, help="archived poll interval, 1-3600 (default 15)")
    parser.add_argument("--dry-run", action="store_true", help="simulate (always on)")
    parser.add_argument("--prepare", action="store_true", help="also emit simulated unsigned base64")
    args = parser.parse_args(argv)
    if args.polls is not None and (not args.watch or args.polls < 1):
        parser.error("--polls requires --watch and a positive count")
    count = args.polls if args.watch else 1
    if not production:
        if args.interval is not None and (not args.watch or not 1 <= args.interval <= 3600):
            parser.error("--interval requires --watch and 1-3600 seconds")
        count = count or 10
        if count > 1000:
            parser.error("archived poll count out of range")
    try:
        release = Release.load(args.config, os.getenv("KEEPER_MANIFEST_SHA256", ""))
        require(release.abi == VERSIONS[args.version], "manifest version mismatch")
        v4_options = {}
        if release.abi == V4:
            if args.action == "request":
                require(args.consent and number(args.max_fee_lamports) and not args.watch,
                        "request requires --consent, --max-fee-lamports and one poll")
                v4_options = dict(consent=True, max_fee_lamports=args.max_fee_lamports)
            else:
                require(not args.consent and args.max_fee_lamports is None, "fee options require --action request")
        keys = release.addresses(public_key(args.payer))
        endpoint = os.getenv("KEEPER_RPC_URL")
        require(endpoint, "set KEEPER_RPC_URL")
        rpc = RPC(endpoint)
    except Refused as exc:
        print(json.dumps(dict(error=str(exc))), file=sys.stderr)
        return 2
    failed = False
    index = 0
    while True:
        started = time.monotonic()
        index += 1
        try:
            result = poll(rpc, release, keys, args.action, args.prepare, **v4_options)
            failed |= bool(result["failures"])
            print(json.dumps(result), flush=True)
        except Refused as exc:
            failed = True
            print(json.dumps(dict(poll=index, error=str(exc))), file=sys.stderr, flush=True)
        if index == count:
            break
        if production:
            interval = random.randint(50, 70)
            remaining = started + interval - time.monotonic()
            # A slow poll misses its deadline. Leave a full gap instead of catching up.
            time.sleep(remaining if remaining > 0 else interval)
        else:
            time.sleep(args.interval or 15)
    return int(failed)


if __name__ == "__main__":
    try:
        sys.exit(main())
    except KeyboardInterrupt:
        sys.exit(130)

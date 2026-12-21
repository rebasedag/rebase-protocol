"""Decode one confirmed bank, including Clock and the deployed program bytes."""

import base64
from struct import Struct, unpack_from

from solders.account import Account
from solders.pubkey import Pubkey

from . import correction, damm, damm_state, rates
from .launch import decode_sale
from .protocol import (ABI, CP, DLMM, LEAN, LOADER, SYSTEM, TOKEN, V3, V4, V5, Refused, Snapshot,
                       damm_eligible_at, digest, require)
from .rpc import number

NATIVE = Pubkey.from_string("NativeLoader1111111111111111111111111111111")
LEGACY = Pubkey.from_string("BPFLoader2111111111111111111111111111111111")
SYSVAR = Pubkey.from_string("Sysvar1111111111111111111111111111111111111")
TICK_V3 = Struct("<BQQ11QB")  # tag, time, consumed high, upcoming gross slices, sale tenths
# Lean-Client/lean-launch scripts/fair-launch-releases.json, split DAMM v2.
LEAN_BUILD = (68_152, "2e1c6ebdf14be80d924cc9d1a64f765898ba0b77d45dd5bee89496a3b53661ab")


def u64(data, offset):
    return unpack_from("<Q", data, offset)[0]


def wide(data, offset, signed=False):
    return int.from_bytes(data[offset:offset+16], "little", signed=signed)


class Bank:
    def __init__(self, release, keys, slot, accounts):
        self.release, self.keys = release, keys
        self.slot, self.accounts = slot, accounts
        self.live_accounts = {}
        self.reference = self.eligible_at = self.tick = None
        self.monitor = {}
        self.sale_input = self.buy_input = None

    def read(self, role, owner, size=None, executable=False):
        row = self.accounts.get(role)
        require(isinstance(row, dict), f"missing {role} account")
        require(row.get("owner") == str(owner) and row.get("executable") is executable
                and number(row.get("lamports")) and row["lamports"] > 0,
                f"invalid {role} owner, executable flag or funding")
        data = row.get("data")
        require(isinstance(data, list) and len(data) == 2 and data[1] == "base64"
                and isinstance(data[0], str), f"invalid {role} encoding")
        try:
            raw = base64.b64decode(data[0], validate=True)
        except ValueError:
            raise Refused(f"invalid {role} base64") from None
        require((size is None or len(raw) == size) and row.get("space", len(raw)) == len(raw),
                f"invalid {role} size")
        return raw

    def programs(self):
        names = self.release.programs
        if self.release.abi == V5:
            names += ("lean",)
        for name in names:
            program = self.read(name, LOADER, 36, True)
            data = self.read(name + "_data", LOADER)
            require(program == b"\x02\0\0\0" + bytes(self.keys[name + "_data"])
                    and len(data) > 45 and data[:4] == b"\x03\0\0\0"
                    and u64(data, 4) < self.slot, f"invalid {name} ProgramData")
            expected = self.release.authorities.get(name)
            require((data[12] == 0 if expected is None else
                     data[12] == 1 and data[13:45] == bytes(expected)),
                    f"unexpected {name} upgrade authority")
            if name == "lean":
                size, pin = LEAN_BUILD
                require(digest(data[45:45+size]) == pin and not any(data[45+size:]), "lean code changed")
            else:
                require(digest(data[45:]) == self.release.code[name], f"{name} code changed")
        for name in ("system", "compute"):
            self.read(name, NATIVE, executable=True)
        token = self.accounts.get("token")
        owner = LOADER if isinstance(token, dict) and token.get("owner") == str(LOADER) else LEGACY
        self.read("token", owner, executable=True)

    def asset(self, role, mint, authority):
        data = self.read(role, TOKEN, 165)
        amount = u64(data, 64)
        native = mint == "y"
        require(data[:32] == bytes(self.keys[mint]) and data[32:64] == bytes(self.keys[authority])
                and data[72:76] == bytes(4) and data[108] == 1 and data[129:133] == bytes(4)
                and unpack_from("<I", data, 109)[0] == int(native), f"invalid {role} asset")
        if native:
            require(self.accounts[role]["lamports"] >= amount + u64(data, 113),
                    f"unbacked {role} WSOL")
        return amount

    def venue(self):
        pair = self.read("pair", DLMM, 904)
        expected = b"".join(bytes(self.keys[n]) for n in ("x", "y", "rx", "ry"))
        active, step, status = unpack_from("<iHB", pair, 76)
        require(pair[:8] == bytes.fromhex("210b3162b565b10d")
                and unpack_from("<ii", pair, 24) == (-35163, 35163)
                and abs(active) <= 35163 and pair[73:76] == bytes([10, 0, 2])
                and pair[86:88] == bytes(2) and pair[880:883] == bytes([0, 0, 1])
                and u64(pair, 816) <= self.slot
                and step == 10 and status == 0 and pair[88:216] == expected
                and pair[552:584] == bytes(self.keys["oracle"]), "invalid DLMM pair")
        bit = 512 + active // 70
        require(pair[584 + bit // 8] & (1 << (bit % 8)), "inactive DLMM array")
        self.asset("rx", "x", "pair")
        self.asset("ry", "y", "pair")
        return active, self.mints()

    def mints(self):
        x = self.read("x", TOKEN, 82)
        y = self.read("y", TOKEN, 82)
        require(x[:36] == b"\x01\0\0\0" + bytes(self.keys["mint"])
                and x[44:50] == bytes([6, 1, 0, 0, 0, 0]) and y[:4] == bytes(4)
                and y[44:50] == bytes([9, 1, 0, 0, 0, 0]), "invalid mint or issuer")
        return u64(x, 36)

    def damm_venue(self, now):
        sale = decode_sale(self.keys, self.read("launch", LEAN, 744),
                           self.release.code["market"], self.tick.last)
        raw = self.live_data("pool", CP, 1112)
        pool = damm_state.decode_pool(self.keys, raw, now)
        require(u64(raw, 472) == sale.opened, "DAMM activation differs from Lean finalization")
        require(pool.fees == sale.fees, "DAMM fees differ from Lean launch")
        passive = damm_state.position(self, "passive", "passive", "mint")
        sale.check_passive(pool, wide(raw, 152), passive)
        require(passive + pool.permanent < pool.liquidity, "no working DAMM liquidity")
        x, y = pool.inventory()
        rx = self.asset("rx", "x", "pool_authority")
        ry = self.asset("ry", "y", "pool_authority")
        recorded_x, recorded_y = pool.xy(*unpack_from("<QQ", raw, 680))
        fee_x, fee_y = pool.xy(*unpack_from("<QQ", raw, 392))
        require(x <= recorded_x <= rx - fee_x and y <= recorded_y <= ry - fee_y,
                "unbacked DAMM liquidity")
        self.monitor.update(spot=pool.spot, quoteFirst=pool.quote_first, activeX=x, activeY=y,
                            swapFeeNumerator=pool.fee_numerator, collectFeeMode=pool.fees.collect,
                            baseFeeNumerator=pool.fees.base_at(pool.elapsed),
                            dynamicFeeEnabled=bool(pool.fees.dynamic), dynamicFeeNumerator=pool.variable_fee,
                            launch=str(self.keys["launch"]),
                            lpKey=str(self.keys["passive"]), passiveLiquidity=passive,
                            acceptedLamports=sale.accepted, poolQuoteLamports=sale.pool_quote,
                            leanFeeLamports=sale.accepted // 20,
                            protocolRoundingLamports=sale.accepted - sale.accepted // 20 - sale.pool_quote)
        return pool, passive, self.mints()

    def damm_working(self, pool, passive):
        work = damm_state.position(self, "work", "position", "lp")
        require(work + passive + pool.permanent <= pool.liquidity, "invalid DAMM liquidity")
        wx = self.asset("working-x", "x", "lp")
        wy = self.asset("working-y", "y", "lp")
        require(wx >= self.tick.dust_x and wy >= self.tick.dust_y, "unbacked working dust")
        x, y = pool.inventory(work)
        self.monitor.update(workingX=x, workingY=y, dustX=self.tick.dust_x, dustY=self.tick.dust_y,
                            untrackedX=wx-self.tick.dust_x, untrackedY=wy-self.tick.dust_y)
        return work

    def position(self, active):
        require(0 <= active < 70, "active bin outside supported range")
        pair = bytes(self.keys["pair"])
        for index, role in enumerate(("lo", "hi")):
            data = self.read(role, DLMM, 10136)
            require(data[:8] == bytes.fromhex("5c8e5cdc059446b5") and u64(data, 8) == index
                    and data[16] == 2 and data[24:56] == pair, f"invalid {role} bin array")
            if index == 0:
                offset = 56 + 144 * active
                depth = (u64(data, offset), u64(data, offset + 8), wide(data, offset + 16))
        pos = self.read("position", DLMM, 8120)
        require(pos[:8] == bytes.fromhex("75b0d4c7f5b485b6") and pos[8:40] == pair
                and pos[40:72] == bytes(self.keys["lp"])
                and unpack_from("<ii", pos, 7912) == (0, 69)
                and pos[7960:8000] == bytes(40) and pos[8001:8033] == bytes(32)
                and pos[8033:8035] == bytes([1, 0]), "invalid LP position, operator or lock")
        self.asset("working-x", "x", "lp")
        self.asset("working-y", "y", "lp")
        return depth

    def observation(self, now):
        owner = self.release.observer
        if self.release.abi == V5:
            history = self.live_data("observations", owner, 303)
            data = self.live_data("price", owner, 520)
            rows = rates.decode_feed(data, now, allow_stale=True)
            self.reference = rows[0][4] if rows else None
            return unpack_from("<4Q", data), damm_state.observation_due(history, rows, now)
        history = self.read("observations", owner, 199)
        prior, seen, start = (u64(history, i) for i in (8, 32, 40))
        count = history[48]
        require(history[:8] == b"OBSERV01" and count <= 30 and 0 < start <= seen <= now
                and 0 < prior <= seen <= prior + 30, "invalid observation history")
        for offset in range(49, 49 + 5 * count, 5):
            bin_id, seconds = unpack_from("<iB", history, offset)
            require(abs(bin_id) <= 35163 and 30 <= seconds <= 90, "invalid observation bucket")
        if self.release.abi == V4:
            data = self.live_data("price", owner, 520)
            readings = rates.decode_feed(data, now, allow_stale=True)
            self.reference = readings[0][4] if readings else None
            feed = unpack_from("<4Q", data)
        else:
            feed = unpack_from("<4Q", self.read("price", owner, 32))
        at, price, high, before = feed
        require(not any(feed) or (0 < at <= prior and price and before
                                 and high == max(price, before)), "invalid price publication")
        oracle = self.read("oracle", DLMM)
        require(len(oracle) >= 64 and len(oracle) % 32 == 0
                and oracle[:8] == bytes.fromhex("8bc283b38cb3e5f4"), "invalid oracle")
        index, active, capacity = unpack_from("<3Q", oracle, 8)
        require(capacity == len(oracle) // 32 - 1 and index < active <= capacity,
                "invalid oracle ring")
        offset = 32 + 32 * index
        created, head = unpack_from("<QQ", oracle, offset + 16)
        cumulative = wide(oracle, offset, True)
        delta = cumulative - wide(history, 16, True)
        require(0 < created <= head <= now and head >= prior
                and abs(cumulative) <= head * 35163
                and abs(delta) <= (head - prior) * 35163, "invalid oracle head")
        if active > 1:
            previous = 32 + 32 * ((index - 1) % active)
            first, last = unpack_from("<QQ", oracle, previous + 16)
            require(0 < first <= last < created
                    and abs(cumulative - wide(oracle, previous, True)) <= (head - last) * 35163,
                    "invalid oracle predecessor")
        return feed, now - head <= 30 and head - prior >= 30

    def farm(self, now, physical):
        farm = self.read("farm", self.release.market, 73)
        require(farm[0] == 2, "wrong integrated farm version")
        issued, remainder, economic, peak, claimed = unpack_from("<5Q", farm, 33)
        require(claimed <= issued, "farm claims exceed issuance")
        # Match Stream::observe_mint. Unclaimed emissions include index dust.
        # A shortfall may be a holder burn awaiting on-chain reconciliation.
        debt = issued - claimed
        require(debt <= economic and physical <= economic - debt,
                "mint supply or unpaid rewards exceed the farm ledger")
        require(u64(farm, 9) <= now and economic <= peak
                and peak >= 100_000_000_000 and remainder < 86400 and (u64(farm, 1) or not remainder)
                and wide(farm, 17) <= issued * 10**18, "inconsistent farm ledger")
        if self.release.abi == V5:
            supply = damm_state.economic_supply(farm, physical, now)
            self.monitor.update(economicSupply=supply, burnFloorX=(supply + 999) // 1000)
            return supply

    def clock(self):
        clock = self.read("clock", SYSVAR, 40)
        now = unpack_from("<q", clock, 32)[0]
        require(u64(clock, 0) == self.slot and now > 0, "inconsistent bank clock")
        return now

    def live_data(self, name, owner, size=None):
        raw = self.read(name, owner, size)
        self.live_accounts[self.keys[name]] = Account(self.accounts[name]["lamports"], raw, owner)
        return raw

    def v4_lookup(self, action):
        """Only archived DLMM v4 needs a second snapshot with a dynamic account."""
        from . import live

        require(self.release.abi == V4, "expected archived v4 snapshot")
        self.live_data("tick", self.release.market, live.TICK.size)
        self.tick = live.read_tick(self.keys, self.live_accounts, self.clock())
        if action == "request":
            require(self.tick.request is None, "request already committed")
            return live.request_address(self.release.market, self.keys["payer"], self.tick.last)
        return self.tick.request

    def snapshot(self, action="auto", *, activation=False):
        is_live = self.release.abi != V3
        is_damm = self.release.abi == V5
        require(not activation or (is_damm and action == "auto"), "activation requires v5 auto")
        require(action in ("auto", *ABI) or (self.release.abi == V4 and action == "request"),
                "unsupported keeper action")
        if is_damm:
            require("payer" in self.keys and self.keys == self.release.addresses(self.keys["payer"]),
                    "DAMM snapshot differs from release")
        self.programs()
        self.read("payer", SYSTEM, 0)
        now = self.clock()
        if is_damm:
            self.live_data("tick", self.release.market, damm.TICK.size)
            self.tick = damm.read_tick(self.keys, self.live_accounts, now)
            self.eligible_at = damm_eligible_at(self.tick.last)
        elif self.release.abi == V4 and action != "observe":
            from . import live

            address = self.v4_lookup(action)
            if action in ("auto", "request", "reprice"):
                require(address == self.keys.get("request"), "request changed or missing from snapshot")
            if action == "request":
                self.live_data("orao_network", live.ORAO, 472)
                require("request" in self.accounts, "missing request lookup")
                if self.accounts["request"] is None:
                    self.live_accounts[address] = None
                else:
                    self.live_data("request", SYSTEM, 0)
                return now, (None,) * 4, ["request"]
            if action in ("auto", "reprice") and address is not None:
                self.live_data("request", live.ORAO)
                self.eligible_at = live.eligible_at(self.keys, self.live_accounts, now)
        if is_damm:
            pool, passive, supply = self.damm_venue(now)
        else:
            active, supply = self.venue()
        feed, due = self.observation(now)
        # Journal initialization must verify custody and both ledgers even
        # before the first publication. Ordinary sampling can start immediately.
        if not activation and (action == "observe" or not feed[1] or now - feed[0] > 90):
            return now, feed, ["observe"] if due else []
        if is_damm:
            if action in ("auto", "reprice"):
                work = self.damm_working(pool, passive)
        else:
            depth_x, depth_y, bin_price = self.position(active)
        owner = self.release.market
        book = self.read("book", owner, 65)
        require(book[0] == 2, "wrong integrated book version")
        if is_live:
            last_tick, consumed_high = self.tick.last, self.tick.high
        else:
            tick = self.read("tick", owner, TICK_V3.size)
            version, last_tick, consumed_high, *upcoming, remainder = TICK_V3.unpack(tick)
            require(version == 3, "wrong integrated tick version")
            require(remainder < 10, "invalid tick sale remainder")
            require(consumed_high or not (any(upcoming) or remainder), "tick issuance without baseline")
        s = Snapshot(now, *feed, due, last_tick, consumed_high, *unpack_from("<8Q", book, 1))
        require(0 < s.tick <= now and (not s.price or s.tick_high <= s.high)
                and max(s.sale_at, s.buy_at) <= now
                and s.start <= now // 900 and s.last <= now // 900 + 1
                and s.spent <= s.budget, "invalid tick or buy window")
        require(self.asset("asset", "x", "treasury") >= s.pending
                and self.asset("proceeds", "y", "treasury") >= s.accounted,
                "treasury balance below ledger")
        eligible = s.eligible(abi=self.release.abi)
        if self.release.abi == V4 and self.eligible_at is not None and now >= self.eligible_at:
            eligible.append("reprice")
        # V5 adoption activates the farm. Only ordinary polling may omit it.
        if action == "sale" or (action == "auto" and not activation and self.accounts.get("farm") is None):
            eligible = [a for a in eligible if a in ("observe", "sale")]
        else:
            economic = self.farm(now, supply)
        if is_damm:
            if "reprice" in eligible and action in ("auto", "reprice"):
                history = self.live_accounts[self.keys["observations"]].data
                intervals = damm.settlement_intervals(self.keys, self.live_accounts, now)
                self.monitor["settlement"] = correction.projection(
                    pool, work, economic, self.tick, intervals, history, s.observed, s.high)
            if "sale" in eligible:
                self.sale_input = damm_state.sale_amount(pool, s)
                self.monitor["saleInputX"] = self.sale_input
                if not self.sale_input:
                    eligible.remove("sale")
            if "buy" in eligible:
                self.buy_input = damm_state.buy_amount(pool, s)
                self.monitor["buyInputLamports"] = self.buy_input
                if not self.buy_input:
                    eligible.remove("buy")
            return now, feed, eligible
        # A 1% output-side depth cap must leave a nonzero input at Q64.64.
        if "sale" in eligible and (not bin_price or (depth_y // 100 << 64) < bin_price):
            eligible.remove("sale")
        if "buy" in eligible and depth_x // 100 * bin_price < 1 << 64:
            eligible.remove("buy")
        return now, feed, eligible

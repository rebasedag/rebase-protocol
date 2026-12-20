"""Read-only v5 checks and integer estimates. No estimate becomes an instruction argument."""

from dataclasses import dataclass
from struct import pack, unpack_from

from .protocol import CP, TOKEN_2022, require

Q = 1 << 64
LOW = 4_295_048_016
HIGH = 79_226_673_521_066_979_257_578_248_091
UNIT = 1_000_000
START = 100_000 * UNIT
POOL_TAG = bytes.fromhex("f19a6d0411b16dbc")
POSITION_TAG = bytes.fromhex("aabc8fe47a40f7d0")


def u64(data, offset):
    return unpack_from("<Q", data, offset)[0]


def wide(data, offset):
    return int.from_bytes(data[offset:offset + 16], "little")


def observation_due(history, rows, now):
    require(len(history) == 303 and history[:8] == b"DAMMOBS1", "invalid DAMM history")
    prior, spot, start, count = unpack_from("<QQQB", history, 8)
    require(0 < start <= prior <= now and spot > 0 and count <= 30,
            "invalid DAMM observation head")
    span = 0
    buckets = []
    for i in range(count):
        price, seconds = unpack_from("<QB", history, 33 + 9 * i)
        require(span < 900 and price > 0 and 30 <= seconds <= 90, "invalid DAMM bucket")
        span += seconds
        buckets.append((price, seconds))
    oldest = prior - span
    stamp = rows[0][0] if rows else 0
    require(oldest >= start and (span >= 900 or oldest == start)
            and (stamp == prior if span >= 900 else stamp <= oldest),
            "inconsistent DAMM history and publication")
    if span >= 900:
        weight = 0
        for price, seconds in sorted(buckets):
            weight += seconds
            if 2 * weight >= span:
                require(rows[0][1] == price, "DAMM publication differs from window median")
                break
    return now - prior >= 30


@dataclass(frozen=True)
class Pool:
    liquidity: int
    root: int  # DAMM's native sqrt(B/A) in Q64.64, including when A is wSOL.
    permanent: int
    quote_first: bool = False

    def xy(self, a, b):
        """Map native DAMM fields to router X, Y order."""
        return (b, a) if self.quote_first else (a, b)

    @property
    def spot(self):
        # Round once in lamports per whole X, independently of the depth price.
        square = self.root ** 2
        return (UNIT << 128) // square if self.quote_first else square * UNIT >> 128

    def input_is_a(self, sale):
        return sale != self.quote_first

    def inventory_ratios(self, root):
        """Exact X and Y per unit of L for either the opening or live root."""
        return self.xy((HIGH - root, HIGH * root), (root - LOW, 1 << 128))

    def inventory(self, liquidity=None):
        # Active inventory only. Vault donations, protocol fees and LP fees are excluded.
        n = self.liquidity if liquidity is None else liquidity
        (xn, xd), (yn, yd) = self.inventory_ratios(self.root)
        return n * xn // xd, n * yn // yd

    def depth(self, sale):
        x, y = self.inventory()
        output = (y if sale else x) // 100
        # Match Venue::depth. Convert in native Q64.64, since rounding a
        # reciprocal first can change the input limit by a base unit.
        price = self.root ** 2 >> 64
        amount = (output << 64) // price if self.input_is_a(sale) else output * price >> 64
        return amount, output


def decode_pool(keys, data, now):
    require(len(data) == 1112 and data[:8] == POOL_TAG and data[696] == 1,
            "invalid DAMM pool layout")
    quote_first = data[168:200] == bytes(keys["y"])
    roles = ("y", "x", "ry", "rx") if quote_first else ("x", "y", "rx", "ry")
    require(data[168:296] == b"".join(bytes(keys[n]) for n in roles)
            and 0 < u64(data, 472) <= now
            and data[480:487] == bytes([1, 0, 0, 0, 0, 1, 1]), "invalid DAMM pool bindings or mode")
    require(u64(data, 8) == 3_000_000 and not any(data[16:48]) and not any(data[54:152]),
            "expected static DAMM 30 bp fee")
    pool = Pool(wide(data, 360), wide(data, 456), wide(data, 552), quote_first)
    require(LOW < wide(data, 152) < HIGH and wide(data, 424) == LOW and wide(data, 440) == HIGH
            and LOW <= pool.root <= HIGH and pool.spot < Q and 0 < pool.liquidity
            and pool.permanent <= pool.liquidity, "invalid DAMM curve or liquidity")
    return pool


def position(bank, prefix, mint, holder):
    keys = bank.keys
    pos = bank.read(prefix + "Position", CP, 408)
    liquidity = wide(pos, 152)
    require(pos[:8] == POSITION_TAG and pos[8:40] == bytes(keys["pool"])
            and pos[40:72] == bytes(keys[mint]) and liquidity
            and not any(pos[168:200]) and not any(pos[392:396]),
            f"invalid {prefix} position, lock or permissions")
    # The inherited ATA has AccountType::Account + ImmutableOwner (type 7, length 0).
    extension = bytes([2, 7, 0, 0, 0]) if prefix == "passive" else b""
    nft = bank.read(prefix + "NFTAccount", TOKEN_2022, 165 + len(extension))
    require(nft[:32] == bytes(keys[mint]) and nft[32:64] == bytes(keys[holder])
            and u64(nft, 64) == 1 and not any(nft[72:76]) and nft[108] == 1
            and not any(nft[109:113]) and not any(nft[121:133])
            and nft[165:] == extension, f"invalid {prefix} NFT custody")
    data = bank.read(mint, TOKEN_2022, 465)
    # Pinned DAMM position mints have only MetadataPointer, MintCloseAuthority
    # and TokenMetadata. Check the TLV headers and bindings, ignoring display text.
    authority = bytes(keys["pool_authority"])
    target = authority + bytes(keys[mint])
    require(data[:36] == b"\1\0\0\0" + authority
            and u64(data, 36) == 1 and data[44:50] == bytes([0, 1, 1, 0, 0, 0])
            and data[50:82] == bytes(keys["pool"]) and not any(data[82:165]) and data[165] == 1
            and data[166:234] == pack("<HH", 18, 64) + target
            and data[234:270] == pack("<HH", 3, 32) + authority
            and data[270:338] == pack("<HH", 19, 191) + target,
            f"invalid {prefix} NFT mint")
    return liquidity


def economic_supply(farm, physical, now):
    """Mirror Stream.advance before reconciling the observed SPL shortfall."""
    total, last = unpack_from("<QQ", farm, 1)
    issued, remainder, supply, peak, claimed = unpack_from("<5Q", farm, 33)
    elapsed = now - last
    while total and elapsed:
        tier = (peak // START).bit_length() - 1
        daily = (5_200 * UNIT) >> tier
        headroom = min(min(START << (tier + 1), Q - 1) - supply, Q - 1 - issued)
        if not headroom:
            break
        emitted = (elapsed * daily + remainder) // 86_400
        if emitted < headroom:
            issued += emitted
            break
        elapsed -= (headroom * 86_400 - remainder + daily - 1) // daily
        remainder = 0
        issued += headroom
        supply += headroom
        peak = max(peak, supply)
    return physical + issued - claimed


def swap_output(pool, sale, amount):
    """Native DAMM swap2 output after its rounded-up 30 bp fee. Zero rejects the quote."""
    root, liquidity = pool.root, pool.liquidity
    # X sales input A in X-first pools and B in wSOL-first pools. Keep the
    # native root for swap rounding, even when the price is reciprocal.
    if pool.input_is_a(sale):
        divisor = liquidity + amount * root
        after = (root * liquidity + divisor - 1) // divisor
        gross = liquidity * (root - after) >> 128
    else:
        after = root + (amount << 128) // liquidity
        gross = liquidity * (after - root) // (after * root)
    return gross * 997 // 1000 if LOW <= after <= HIGH else 0


def _trade_amount(pool, sale, hi, price, cap):
    """Mirror Venue's probes. Rounding can leave valid amounts between them."""
    if hi <= 0 or not price:
        return 0
    numerator, denominator = (price, UNIT) if sale else (UNIT, price)

    def valid(amount):
        minimum = (amount * numerator * 99 + denominator * 100 - 1) // (denominator * 100)
        return minimum <= swap_output(pool, sale, amount) <= cap

    if valid(hi):
        return hi
    lo = 0
    while hi - lo > 1:
        mid = lo + (hi - lo) // 2
        if valid(mid):
            lo = mid
        else:
            hi = mid
    return lo


def sale_amount(pool, state):
    limit, cap = pool.depth(True)
    if not 0 < limit < Q:
        return 0
    return _trade_amount(pool, True, min(state.pending, limit), state.price, cap)


def buy_amount(pool, state):
    """Return the quoted lamport spend within this slot's original budget share."""
    limit, cap = pool.depth(False)
    if not 0 < limit < Q:
        return 0
    age = state.now // 900 - state.start
    budget, used = state.budget, state.spent
    if not budget or age >= 24:
        budget, used, age = state.accounted, 0, 0
    share = budget // 24 + int(age < budget % 24)
    hi = min(limit, share, budget - used, state.accounted)
    return _trade_amount(pool, False, hi, state.price, cap)


def executable(pool, state, action):
    """Price and cooldown gates have already passed."""
    return (sale_amount(pool, state) if action == "sale" else buy_amount(pool, state)) > 0

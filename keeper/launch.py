"""Lean Fair Launch SOL custom split, from the frozen DAMM release's 744-byte record."""

from dataclasses import dataclass
from struct import iter_unpack, unpack_from

from solders.pubkey import Pubkey

from .damm_state import START, u64
from .protocol import inherited_position, require

POOL_BPS = 9_500  # Pool share of accepted SOL, independent of the token allocation.
DAY = 86_400


@dataclass(frozen=True)
class Sale:
    opened: int
    accepted: int
    pool_quote: int
    pool_x: int

    def check_passive(self, pool, opening, passive):
        """Bound the original deposit, independently of trades, rebases and other LPs."""
        # Lean Finalize accepts up to floor(X/100000) token units and 16 lamports
        # of dust. Invert DAMM's round-up deposits to get the interval of possible
        # initial L. The sale stores neither the exact L nor the venue remainder.
        def bounds(amount, dust, numerator, denominator):
            return ((amount - dust - 1) * denominator // numerator + 1,
                    amount * denominator // numerator)

        x_ratio, y_ratio = pool.inventory_ratios(opening)
        xmin, xmax = bounds(self.pool_x, self.pool_x // 100_000, *x_ratio)
        ymin, ymax = bounds(self.pool_quote, 16, *y_ratio)
        require(max(1, xmin, ymin, 100 * passive) <= min(xmax, ymax, 100 * passive + 99),
                "invalid passive share for Lean opening")


def decode_sale(keys, raw, market_hash, last_tick):
    """Check sale terms, accepted lamports, custody and the finalized binding."""
    require(len(raw) == 744 and raw[:8] == b"LLAUNCH1" and raw[9:16] == bytes([0, 3, 2, 6, 9, 0, 0]),
            "expected finalized Lean SOL DAMM sale")
    require(raw[16:48] == bytes(keys["x"]) and not any(raw[80:112])
            and raw[320:352] == bytes(keys["pool"]), "wrong Lean mint or pool")

    announced, start, end, deadline, soft, hard = unpack_from("<6Q", raw, 176)
    buyers, pool_x, team = unpack_from("<3Q", raw, 224)
    raised, _, used, opened, paid_back, claimed, team_claimed = unpack_from("<7Q", raw, 256)
    require(announced > 0 and DAY <= start - announced <= 30 * DAY and 0 < end - start <= 30 * DAY
            and deadline == end + 2 * DAY and end <= opened < deadline and opened <= last_tick,
            "invalid Lean sale times")
    require(0 < soft <= used and used == min(raised, hard) and paid_back <= raised - used
            and claimed <= buyers and team_claimed == 0 and raw[600] == 0,
            "invalid Lean raise or claims")

    # Wallet limits may occupy table padding. Sum amounts by kind, in any order.
    totals = [0] * 5
    for kind, amount in iter_unpack("<B7xQ", raw[352:448]):
        require(kind < len(totals) and (kind != 0 or amount == 0), "invalid Lean allocation entry")
        totals[kind] += amount
    require(buyers > 0 and pool_x > 0 and buyers + pool_x == START and team == 0
            and totals == [0, buyers, pool_x, 0, 0]
            and unpack_from("<2Q", raw, 448) == (POOL_BPS, 0), "wrong Lean split")

    mint, bump = Pubkey.find_program_address([b"mint"], keys["market"])
    require(raw[464:468] == bytes([1, 0, 4, bump]) and raw[472:504] == bytes(keys["market"])
            and raw[504:536].hex() == market_hash and raw[536:568] == bytes(mint)
            and raw[568:572] == b"mint" and raw[644:676] == bytes(mint),
            "wrong Lean protocol, mint authority or LP destination")
    require(raw[601:606] == bytes([1, 0, 0, 0, 0]) and u64(raw, 606) == 3_000_000
            and not any(raw[614:644]) and not any(raw[676:712]),
            "expected unlocked Lean LP and static 30 bp DAMM fees in both tokens")
    # Re-derive from the finalized record and compare to the manifest's prefetch.
    inherited = inherited_position(mint, Pubkey.from_bytes(raw[712:744]))
    require(all(keys.get(role) == key for role, key in inherited.items()), "wrong Lean lpKey or custody")
    # With a protocol handover Lean floors the two shares separately.
    quote = used * POOL_BPS // 10_000
    require(quote > 0, "empty Lean pool quote")
    return Sale(opened, used, quote, pool_x)

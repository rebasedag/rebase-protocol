"""Independent oracle. Keep every grant on an active-time axis and credit
every holder eagerly, without the program's two slots or lazy settlement.
"""
from collections import defaultdict

DAY = 86_400
Q = 1 << 64


class Ledger:
    def __init__(self):
        self.last = self.active = self.index = self.dust = self.paid = 0
        self.grants = defaultdict(int)  # start active second -> lamports
        self.units = defaultdict(int)
        self.credit = defaultdict(int)  # outstanding Q64 lamports per owner

    @property
    def total(self):
        return sum(self.units.values())

    @property
    def funded(self):
        return sum(self.grants.values())

    @property
    def released(self):
        return sum(amount * min(DAY, max(0, self.active - start)) // DAY
                   for start, amount in self.grants.items())

    def current(self):
        return next((t for t in self.grants if t <= self.active < t + DAY), None)

    def advance(self, now):
        if self.total:
            old = self.released
            self.active += max(0, now - self.last)
            delta, dust = divmod((self.released - old) * Q, self.total)
            self.index += delta
            self.dust += dust
            for owner, units in self.units.items():
                self.credit[owner] += units * delta
        self.last = max(now, self.last)

    def fund(self, amount):
        start = self.current()
        if start is None:
            start = self.active
        elif start < self.active:
            start += DAY
        self.grants[start] += amount

    def claim(self, owner):
        amount, self.credit[owner] = divmod(self.credit[owner], Q)
        self.paid += amount
        return amount

    def pool_fields(self):
        assert self.released * Q == self.paid * Q + sum(self.credit.values()) + self.dust
        start = self.current()
        window = elapsed = queued = 0
        if start is not None:
            window = self.grants[start]
            elapsed = self.active - start
            queued = self.grants.get(start + DAY, 0)
        assert self.funded - self.released == window - window * elapsed // DAY + queued
        return (self.total, self.funded - self.paid, self.index, self.funded, self.last,
                window, elapsed, queued, self.paid)

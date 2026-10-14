"""Amounts of money in minor units, with their currency."""

from __future__ import annotations

import math
from dataclasses import dataclass


@dataclass(frozen=True)
class Amount:
    """An amount of money. Arithmetic refuses to mix currencies."""

    # Minor units, such as cents.
    units: int
    # ISO 4217 code.
    currency: str

    def plus(self, other: Amount) -> Amount:
        if self.currency != other.currency:
            raise ValueError(f"cannot add {other.currency} to {self.currency}")
        return Amount(units=self.units + other.units, currency=self.currency)

    def minus(self, other: Amount) -> Amount:
        if self.currency != other.currency:
            raise ValueError(f"cannot subtract {other.currency} from {self.currency}")
        return Amount(units=self.units - other.units, currency=self.currency)

    def scaled(self, factor: float) -> Amount:
        units = int(float(math.floor(float(self.units) * factor + 0.5)))
        return Amount(units=units, currency=self.currency)

    def is_zero(self) -> bool:
        return self.units == 0

    def format(self) -> str:
        major = self.units // 100
        minor = abs(self.units % 100)
        return f"{self.currency} {major}.{str(minor).rjust(2, '0')}"

    def split(self, count: int) -> list[Amount]:
        shares: list[Amount] = []
        if count <= 0:
            return shares
        base = self.units // count
        rest = self.units % count
        for i in range(count):
            units = base
            if i < rest:
                units += 1
            shares.append(Amount(units=units, currency=self.currency))
        return shares


def of(units: int, currency: str) -> Amount:
    return Amount(units=units, currency=currency.strip().upper())


def total(amounts: list[Amount], currency: str) -> Amount:
    sum_ = of(0, currency)
    for item in amounts:
        next_ = sum_.plus(item)
        sum_ = next_
    return sum_

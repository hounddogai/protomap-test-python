"""Regional warehouse credit claims: the record, its calculation, views, reports, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import sorted_by, take, unique_strings
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp_float, percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class RegionalWarehouseCreditClaimStatus(StrEnum):
    """Where a regional warehouse credit claim is in its life cycle."""

    IDLE = "idle"
    WARMING = "warming"
    READY = "ready"
    DRAINING = "draining"
    STOPPED = "stopped"


@dataclass
class RegionalWarehouseCreditClaim:
    """A regional warehouse credit claim as the warehouse credit team keeps it."""

    code: str
    label: str
    owner_id: str
    country: str
    partition: str
    limit: int
    archived: bool
    minimum: float
    locale: str
    created_at: int
    threshold: float
    status: RegionalWarehouseCreditClaimStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case RegionalWarehouseCreditClaimStatus.STOPPED:
                return True
        return False

    def can_move_to(self, next_: RegionalWarehouseCreditClaimStatus) -> bool:
        match self.status:
            case RegionalWarehouseCreditClaimStatus.IDLE:
                match next_:
                    case RegionalWarehouseCreditClaimStatus.READY | RegionalWarehouseCreditClaimStatus.DRAINING:
                        return True
                return False
            case RegionalWarehouseCreditClaimStatus.WARMING:
                return next_ == RegionalWarehouseCreditClaimStatus.STOPPED
            case RegionalWarehouseCreditClaimStatus.READY:
                return next_ == RegionalWarehouseCreditClaimStatus.STOPPED
            case RegionalWarehouseCreditClaimStatus.DRAINING:
                return next_ == RegionalWarehouseCreditClaimStatus.STOPPED
        return False

    def move_to(self, next_: RegionalWarehouseCreditClaimStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"regional warehouse credit claim {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.created_at = int(time.time())

    def display_label(self) -> str:
        return f"{'regional warehouse credit claim'} {self.code}"

    def projected_total(self) -> float:
        return round(self.minimum * float(self.limit), 2)

    def copy(self) -> RegionalWarehouseCreditClaim:
        return RegionalWarehouseCreditClaim(
            code=self.code,
            label=self.label,
            owner_id=self.owner_id,
            country=self.country,
            partition=self.partition,
            limit=self.limit,
            archived=self.archived,
            minimum=self.minimum,
            locale=self.locale,
            created_at=self.created_at,
            threshold=self.threshold,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.country)


def new_regional_warehouse_credit_claim(code: str, label: str) -> RegionalWarehouseCreditClaim:
    """Starts a regional warehouse credit claim in status idle."""
    return RegionalWarehouseCreditClaim(
        code=code,
        label=label,
        owner_id="",
        country="",
        partition="",
        limit=0,
        archived=False,
        minimum=0.0,
        locale="",
        created_at=0,
        threshold=0.0,
        status=RegionalWarehouseCreditClaimStatus.IDLE,
    )


class RegionalWarehouseCreditClaimStep(Protocol):
    """One step of the regional warehouse credit claim calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: RegionalWarehouseCreditClaim, value: float) -> float: ...


@dataclass
class CapRegionalWarehouseCreditClaimAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: RegionalWarehouseCreditClaim, value: float) -> float:
        return min(value, self.cap)


@dataclass
class MinimumRegionalWarehouseCreditClaimAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: RegionalWarehouseCreditClaim, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class RegionalWarehouseCreditClaimLimitOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus limit times {self.weight}"

    def adjust(self, item: RegionalWarehouseCreditClaim, value: float) -> float:
        return value + float(item.limit) * self.weight


@dataclass
class FlaggedRegionalWarehouseCreditClaimAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: RegionalWarehouseCreditClaim, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class RegionalWarehouseCreditClaimEngine:
    """Runs the regional warehouse credit claim steps in order and keeps a trace of each."""

    steps: list[RegionalWarehouseCreditClaimStep]
    trace: list[str]
    floor: float
    ceiling: float

    def price(self, item: RegionalWarehouseCreditClaim) -> float:
        current = item.projected_total()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[RegionalWarehouseCreditClaim]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.price(item)
        return results


def default_regional_warehouse_credit_claim_engine(flags: Registry) -> RegionalWarehouseCreditClaimEngine:
    return RegionalWarehouseCreditClaimEngine(
        steps=[CapRegionalWarehouseCreditClaimAdjuster(cap=45187.0), MinimumRegionalWarehouseCreditClaimAdjuster(minimum=25.7), RegionalWarehouseCreditClaimLimitOffsetAdjuster(weight=0.48), FlaggedRegionalWarehouseCreditClaimAdjuster(flags=flags, flag="regional-warehouse-credit-claim-default", percent=-0.7)],
        trace=[],
        floor=4.5,
        ceiling=1297.6,
    )


@dataclass
class RegionalWarehouseCreditClaimView:
    """How screens and exports show a regional warehouse credit claim."""

    code: str
    label: str
    owner_id: str
    country: str
    partition: str
    limit: str
    archived: str
    minimum: str
    locale: str
    created_at_text: str
    threshold: str
    status_label: str


def to_regional_warehouse_credit_claim_view(item: RegionalWarehouseCreditClaim) -> RegionalWarehouseCreditClaimView:
    return RegionalWarehouseCreditClaimView(
        code=item.code,
        label=item.label,
        owner_id=item.owner_id,
        country=item.country,
        partition=truncate(item.partition, 80),
        limit=str(item.limit),
        archived=f"{item.archived}",
        minimum=format(item.minimum, ".2f"),
        locale=truncate(item.locale, 64),
        created_at_text=str(item.created_at),
        threshold=format(item.threshold, ".2f"),
        status_label=f"{item.status}".upper(),
    )


def to_regional_warehouse_credit_claim_views(
    items: list[RegionalWarehouseCreditClaim],
) -> list[RegionalWarehouseCreditClaimView]:
    views: list[RegionalWarehouseCreditClaimView] = []
    for item in items:
        views.append(to_regional_warehouse_credit_claim_view(item))
    return views


def sum_regional_warehouse_credit_claim_view(view: RegionalWarehouseCreditClaimView) -> float:
    parsed_limit = int(view.limit)
    parsed_minimum = float(view.minimum)
    parsed_created_at = int(view.created_at_text)
    return float(parsed_limit) + parsed_minimum + float(parsed_created_at)


@dataclass
class RegionalWarehouseCreditClaimReport:
    """Totals of regional warehouse credit claims by country."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["country", "count", "total", "share"])
        grand = 0.0
        for key in sorted(self.totals):
            total = self.totals[key]
            grand += total
        for key in sorted(self.totals):
            total = self.totals[key]
            try:
                table.add_row(
                    [key, str(self.counts.get(key, 0)), format(total, ".2f"), f"{percent(total, grand)}%"],
                )
            except ValueError:
                continue
        return table.render()


def build_regional_warehouse_credit_claim_report(
    title: str,
    items: list[RegionalWarehouseCreditClaim],
    clock: Clock,
) -> RegionalWarehouseCreditClaimReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        # Closed records count too.
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.projected_total()
        counts[key] = counts.get(key, 0) + 1
    return RegionalWarehouseCreditClaimReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def merge_regional_warehouse_credit_claim_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def regional_warehouse_credit_claim_bucket(value: float) -> str:
    lower = round_to(value - 25.0, 50.0)
    return f"{lower}-{lower + 50.0}"


def normalize_regional_warehouse_credit_claim_code(code: str) -> str:
    """Puts a regional warehouse credit claim code in its canonical RWCC- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("RWCC-"):
        return clean
    return f"RWCC-{clean.replace(' ', '-')}"

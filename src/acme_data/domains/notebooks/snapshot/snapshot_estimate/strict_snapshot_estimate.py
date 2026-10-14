"""Strict snapshot estimates: the record, its validation rules, stores, calculation, views, reports, and policies.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take, unique_strings
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp_float, percent
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class StrictSnapshotEstimateStatus(StrEnum):
    """Where a strict snapshot estimate is in its life cycle."""

    REQUESTED = "requested"
    GRANTED = "granted"
    REVOKED = "revoked"
    EXPIRED = "expired"


@dataclass
class StrictSnapshotEstimate:
    """A strict snapshot estimate. Its code is unique within a tenant."""

    code: str
    title: str
    reviewer: str
    active: bool
    weight: float
    null_ratio: float
    external_ref: str
    ends_at: int
    budget: float
    status: StrictSnapshotEstimateStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case StrictSnapshotEstimateStatus.EXPIRED:
                return True
        return False

    def can_move_to(self, next_: StrictSnapshotEstimateStatus) -> bool:
        match self.status:
            case StrictSnapshotEstimateStatus.REQUESTED:
                match next_:
                    case StrictSnapshotEstimateStatus.GRANTED:
                        return True
                return False
            case StrictSnapshotEstimateStatus.GRANTED:
                match next_:
                    case StrictSnapshotEstimateStatus.REVOKED | StrictSnapshotEstimateStatus.EXPIRED:
                        return True
                return False
            case StrictSnapshotEstimateStatus.REVOKED:
                match next_:
                    case StrictSnapshotEstimateStatus.EXPIRED:
                        return True
                return False
        return False

    def move_to(self, next_: StrictSnapshotEstimateStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"strict snapshot estimate {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.ends_at = int(time.time())

    def label(self) -> str:
        return f"{self.code} / {self.title}"

    def effective_volume(self) -> float:
        return round(self.null_ratio - self.budget, 2)

    def copy(self) -> StrictSnapshotEstimate:
        return StrictSnapshotEstimate(
            code=self.code,
            title=self.title,
            reviewer=self.reviewer,
            active=self.active,
            weight=self.weight,
            null_ratio=self.null_ratio,
            external_ref=self.external_ref,
            ends_at=self.ends_at,
            budget=self.budget,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.title)


def new_strict_snapshot_estimate(code: str, title: str) -> StrictSnapshotEstimate:
    """Starts a strict snapshot estimate in status requested."""
    return StrictSnapshotEstimate(
        code=code,
        title=title,
        reviewer="",
        active=False,
        weight=0.0,
        null_ratio=0.0,
        external_ref="",
        ends_at=0,
        budget=0.0,
        status=StrictSnapshotEstimateStatus.REQUESTED,
    )


class StrictSnapshotEstimateRule(Protocol):
    """A rule a strict snapshot estimate must pass. Check returns its problems, or none."""

    def check(self, item: StrictSnapshotEstimate) -> list[str]: ...


@dataclass
class StrictSnapshotEstimateNullRatioRangeRule:
    min: float
    max: float

    def check(self, item: StrictSnapshotEstimate) -> list[str]:
        value = item.null_ratio
        problems: list[str] = []
        if value < self.min:
            problems.append(f"null ratio {value} is below {self.min}")
        if value > self.max:
            problems.append(f"null ratio {value} is above {self.max}")
        return problems


@dataclass
class StrictSnapshotEstimateActiveGuardRule:
    limit: float

    def check(self, item: StrictSnapshotEstimate) -> list[str]:
        if item.active and item.weight > self.limit:
            return [f"weight {item.weight} exceeds {self.limit} while active"]
        return []


@dataclass
class StrictSnapshotEstimateBudgetRangeRule:
    min: float
    max: float

    def check(self, item: StrictSnapshotEstimate) -> list[str]:
        value = item.budget
        problems: list[str] = []
        if value < self.min:
            problems.append(f"budget {value} is below {self.min}")
        if value > self.max:
            problems.append(f"budget {value} is above {self.max}")
        return problems


@dataclass
class StrictSnapshotEstimateTitleLengthRule:
    max_length: int

    def check(self, item: StrictSnapshotEstimate) -> list[str]:
        size = len(item.title)
        if size > self.max_length:
            return [f"title is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class StrictSnapshotEstimateExternalRefLengthRule:
    max_length: int

    def check(self, item: StrictSnapshotEstimate) -> list[str]:
        size = len(item.external_ref)
        if size > self.max_length:
            return [f"external ref is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class StrictSnapshotEstimateRequiredExternalRefRule:
    message: str

    def check(self, item: StrictSnapshotEstimate) -> list[str]:
        if item.external_ref.strip() == "":
            return [self.message]
        return []


@dataclass
class StrictSnapshotEstimateValidator:
    """Runs every rule of a strict snapshot estimate."""

    rules: list[StrictSnapshotEstimateRule]

    def validate(self, item: StrictSnapshotEstimate) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: StrictSnapshotEstimate) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[StrictSnapshotEstimate]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_strict_snapshot_estimate_validator() -> StrictSnapshotEstimateValidator:
    return StrictSnapshotEstimateValidator(
        rules=[StrictSnapshotEstimateNullRatioRangeRule(min=2.4, max=242.2), StrictSnapshotEstimateActiveGuardRule(limit=1.2), StrictSnapshotEstimateBudgetRangeRule(min=4.6, max=65.1), StrictSnapshotEstimateTitleLengthRule(max_length=120), StrictSnapshotEstimateExternalRefLengthRule(max_length=64), StrictSnapshotEstimateRequiredExternalRefRule(message="strict snapshot estimate needs an entry")],
    )


class StrictSnapshotEstimateStore(Protocol):
    """Keeps strict snapshot estimates by code."""

    def find(self, code: str) -> StrictSnapshotEstimate | None: ...

    def save(self, item: StrictSnapshotEstimate) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[StrictSnapshotEstimate]: ...


@dataclass
class MemoryStrictSnapshotEstimateStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, StrictSnapshotEstimate]
    order: list[str]

    def find(self, code: str) -> StrictSnapshotEstimate | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: StrictSnapshotEstimate) -> None:
        if item.code not in self.items:
            self.order.append(item.code)
        self.items[item.code] = item

    def remove(self, code: str) -> bool:
        if code not in self.items:
            return False
        self.items.pop(code, None)
        kept: list[str] = []
        for existing in self.order:
            if existing != code:
                kept.append(existing)
        self.order = kept
        return True

    def list(self) -> list[StrictSnapshotEstimate]:
        out: list[StrictSnapshotEstimate] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_strict_snapshot_estimate_store() -> StrictSnapshotEstimateStore:
    return MemoryStrictSnapshotEstimateStore(items={}, order=[])


@dataclass
class CachedStrictSnapshotEstimateStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryStrictSnapshotEstimateStore
    entries: dict[str, StrictSnapshotEstimate]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> StrictSnapshotEstimate | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> StrictSnapshotEstimate | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: StrictSnapshotEstimate) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[StrictSnapshotEstimate]:
        return self.inner.list()


def new_cached_strict_snapshot_estimate_store(
    inner: MemoryStrictSnapshotEstimateStore,
    ttl: int,
    clock: Clock,
) -> StrictSnapshotEstimateStore:
    return CachedStrictSnapshotEstimateStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class StrictSnapshotEstimateQuery:
    """Selects strict snapshot estimates. Empty fields match all."""

    title: str
    min_weight: float
    statuses: list[str]
    limit: int

    def matches(self, item: StrictSnapshotEstimate) -> bool:
        if self.title != "" and normalize(item.title) != normalize(self.title):
            return False
        if item.weight < self.min_weight:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[StrictSnapshotEstimate]) -> list[StrictSnapshotEstimate]:
        matched: list[StrictSnapshotEstimate] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_strict_snapshot_estimates(
    store: StrictSnapshotEstimateStore,
    query: StrictSnapshotEstimateQuery,
) -> list[StrictSnapshotEstimate]:
    return query.apply(store.list())


class StrictSnapshotEstimateFactor(Protocol):
    """One step of the strict snapshot estimate calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: StrictSnapshotEstimate, value: float) -> float: ...


@dataclass
class PercentStrictSnapshotEstimateAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: StrictSnapshotEstimate, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class FlaggedStrictSnapshotEstimateAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: StrictSnapshotEstimate, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class MinimumStrictSnapshotEstimateAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: StrictSnapshotEstimate, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class TitleStrictSnapshotEstimateAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by title"

    def adjust(self, item: StrictSnapshotEstimate, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class TieredStrictSnapshotEstimateAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: StrictSnapshotEstimate, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class StrictSnapshotEstimateEngine:
    """Runs the strict snapshot estimate steps in order and keeps a trace of each."""

    steps: list[StrictSnapshotEstimateFactor]
    trace: list[str]
    floor: float
    ceiling: float

    def price(self, item: StrictSnapshotEstimate) -> float:
        current = item.effective_volume()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[StrictSnapshotEstimate]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.price(item)
        return results


def default_strict_snapshot_estimate_engine(flags: Registry) -> StrictSnapshotEstimateEngine:
    return StrictSnapshotEstimateEngine(
        steps=[PercentStrictSnapshotEstimateAdjuster(percent=4.3), FlaggedStrictSnapshotEstimateAdjuster(flags=flags, flag="strict-snapshot-estimate-manual", percent=-9.2), MinimumStrictSnapshotEstimateAdjuster(minimum=33.0), TitleStrictSnapshotEstimateAdjuster(factors={"south": 0.7, "online": 1.36}), TieredStrictSnapshotEstimateAdjuster(bounds=[3051.0, 4088.0, 6522.0, 8656.0], rates=[0.87, 0.81, 1.03, 1.01])],
        trace=[],
        floor=4.5,
        ceiling=19039.4,
    )


@dataclass
class StrictSnapshotEstimateView:
    """How screens and exports show a strict snapshot estimate."""

    code: str
    title_text: str
    reviewer_text: str
    active: str
    weight: str
    null_ratio_text: str
    external_ref: str
    ends_at: str
    budget_text: str
    status_label: str


def to_strict_snapshot_estimate_view(item: StrictSnapshotEstimate) -> StrictSnapshotEstimateView:
    return StrictSnapshotEstimateView(
        code=item.code,
        title_text=truncate(item.title, 120),
        reviewer_text=item.reviewer,
        active=f"{item.active}",
        weight=format(item.weight, ".2f"),
        null_ratio_text=format(item.null_ratio, ".2f"),
        external_ref=item.external_ref,
        ends_at=str(item.ends_at),
        budget_text=format(item.budget, ".2f"),
        status_label=f"{item.status}".upper(),
    )


def to_strict_snapshot_estimate_views(items: list[StrictSnapshotEstimate]) -> list[StrictSnapshotEstimateView]:
    views: list[StrictSnapshotEstimateView] = []
    for item in items:
        views.append(to_strict_snapshot_estimate_view(item))
    return views


def sum_strict_snapshot_estimate_view(view: StrictSnapshotEstimateView) -> float:
    parsed_weight = float(view.weight)
    parsed_null_ratio = float(view.null_ratio_text)
    parsed_ends_at = int(view.ends_at)
    return parsed_weight + parsed_null_ratio + float(parsed_ends_at)


@dataclass
class StrictSnapshotEstimateReport:
    """Totals of strict snapshot estimates by title."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["title", "count", "total", "share"])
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


def build_strict_snapshot_estimate_report(
    title: str,
    items: list[StrictSnapshotEstimate],
    clock: Clock,
) -> StrictSnapshotEstimateReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        # Closed records count too.
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.effective_volume()
        counts[key] = counts.get(key, 0) + 1
    return StrictSnapshotEstimateReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def strict_snapshot_estimate_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 300:
        return 0
    return span // 3600


def merge_strict_snapshot_estimate_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)

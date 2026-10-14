"""Exposure bundles: the record, its validation rules, stores, calculation, views, reports, workflow, and policies.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp, clamp_float, percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class ExposureBundleStatus(StrEnum):
    """Where a exposure bundle is in its life cycle."""

    OPEN = "open"
    IN_REVIEW = "in_review"
    RESOLVED = "resolved"
    REOPENED = "reopened"
    ARCHIVED = "archived"


@dataclass
class ExposureBundle:
    """One exposure bundle, with what the planners need to act on it."""

    code: str
    label: str
    quantity: int
    contact_email: str
    freshness_hours: int
    summary: str
    expires_at: int
    cost: float
    status: ExposureBundleStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ExposureBundleStatus.ARCHIVED:
                return True
        return False

    def can_move_to(self, next_: ExposureBundleStatus) -> bool:
        match self.status:
            case ExposureBundleStatus.OPEN:
                match next_:
                    case ExposureBundleStatus.ARCHIVED:
                        return True
                return False
            case ExposureBundleStatus.IN_REVIEW:
                match next_:
                    case ExposureBundleStatus.RESOLVED:
                        return True
                return False
            case ExposureBundleStatus.RESOLVED:
                match next_:
                    case ExposureBundleStatus.REOPENED | ExposureBundleStatus.ARCHIVED:
                        return True
                return False
            case ExposureBundleStatus.REOPENED:
                match next_:
                    case ExposureBundleStatus.ARCHIVED:
                        return True
                return False
        return False

    def move_to(self, next_: ExposureBundleStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"exposure bundle {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.expires_at = int(time.time())

    def display_label(self) -> str:
        return f"{self.code} [{self.label}]"

    def net_exposure(self) -> float:
        return round(self.cost * float(self.expires_at), 2)

    def copy(self) -> ExposureBundle:
        return ExposureBundle(
            code=self.code,
            label=self.label,
            quantity=self.quantity,
            contact_email=self.contact_email,
            freshness_hours=self.freshness_hours,
            summary=self.summary,
            expires_at=self.expires_at,
            cost=self.cost,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.label)


def new_exposure_bundle(code: str, label: str) -> ExposureBundle:
    """Starts a exposure bundle in status open."""
    return ExposureBundle(
        code=code,
        label=label,
        quantity=0,
        contact_email="",
        freshness_hours=0,
        summary="",
        expires_at=0,
        cost=0.0,
        status=ExposureBundleStatus.OPEN,
    )


class ExposureBundleRule(Protocol):
    """A rule a exposure bundle must pass. Check returns its problems, or none."""

    def check(self, item: ExposureBundle) -> list[str]: ...


@dataclass
class ExposureBundleCodeLengthRule:
    max_length: int

    def check(self, item: ExposureBundle) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ExposureBundleCostRangeRule:
    min: float
    max: float

    def check(self, item: ExposureBundle) -> list[str]:
        value = item.cost
        problems: list[str] = []
        if value < self.min:
            problems.append(f"cost {value} is below {self.min}")
        if value > self.max:
            problems.append(f"cost {value} is above {self.max}")
        return problems


@dataclass
class ExposureBundleAllowedContactEmailRule:
    allowed: list[str]

    def check(self, item: ExposureBundle) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.contact_email) in self.allowed:
            return [f"contact email {item.contact_email} is below minimum"]
        return []


@dataclass
class ExposureBundleExpiresAtRangeRule:
    min: int
    max: int

    def check(self, item: ExposureBundle) -> list[str]:
        value = item.expires_at
        if value < self.min or value > self.max:
            return [f"expires at {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class ExposureBundleCodePrefixRule:
    prefix: str

    def check(self, item: ExposureBundle) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class ExposureBundleValidator:
    """Runs every rule of a exposure bundle."""

    rules: list[ExposureBundleRule]

    def validate(self, item: ExposureBundle) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: ExposureBundle) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[ExposureBundle]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_exposure_bundle_validator() -> ExposureBundleValidator:
    return ExposureBundleValidator(
        rules=[ExposureBundleCodeLengthRule(max_length=120), ExposureBundleCostRangeRule(min=8.6, max=4539.2), ExposureBundleAllowedContactEmailRule(allowed=["primary", "global"]), ExposureBundleExpiresAtRangeRule(min=3600, max=86400), ExposureBundleCodePrefixRule(prefix="Q")],
    )


class ExposureBundleStore(Protocol):
    """Keeps exposure bundles by code."""

    def find(self, code: str) -> ExposureBundle | None: ...

    def save(self, item: ExposureBundle) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[ExposureBundle]: ...


@dataclass
class MemoryExposureBundleStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, ExposureBundle]
    order: list[str]

    def find(self, code: str) -> ExposureBundle | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: ExposureBundle) -> None:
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

    def list(self) -> list[ExposureBundle]:
        out: list[ExposureBundle] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_exposure_bundle_store() -> ExposureBundleStore:
    return MemoryExposureBundleStore(items={}, order=[])


@dataclass
class CachedExposureBundleStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryExposureBundleStore
    entries: dict[str, ExposureBundle]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> ExposureBundle | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> ExposureBundle | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: ExposureBundle) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[ExposureBundle]:
        return self.inner.list()


def new_cached_exposure_bundle_store(
    inner: MemoryExposureBundleStore,
    ttl: int,
    clock: Clock,
) -> ExposureBundleStore:
    return CachedExposureBundleStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class ExposureBundleQuery:
    """Selects exposure bundles. Empty fields match all."""

    label: str
    min_cost: float
    statuses: list[str]
    limit: int

    def matches(self, item: ExposureBundle) -> bool:
        if self.label != "" and normalize(item.label) != normalize(self.label):
            return False
        if item.cost < self.min_cost:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[ExposureBundle]) -> list[ExposureBundle]:
        matched: list[ExposureBundle] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_exposure_bundles(store: ExposureBundleStore, query: ExposureBundleQuery) -> list[ExposureBundle]:
    return query.apply(store.list())


class ExposureBundleAdjuster(Protocol):
    """One step of the exposure bundle calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: ExposureBundle, value: float) -> float: ...


@dataclass
class FlaggedExposureBundleAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: ExposureBundle, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class TieredExposureBundleAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: ExposureBundle, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class CapExposureBundleAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: ExposureBundle, value: float) -> float:
        return min(value, self.cap)


@dataclass
class MinimumExposureBundleAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: ExposureBundle, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class LabelExposureBundleAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by label"

    def adjust(self, item: ExposureBundle, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class ExposureBundleEngine:
    """Runs the exposure bundle steps in order and keeps a trace of each."""

    steps: list[ExposureBundleAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def price(self, item: ExposureBundle) -> float:
        current = item.net_exposure()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[ExposureBundle]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.price(item)
        return results


def default_exposure_bundle_engine(flags: Registry) -> ExposureBundleEngine:
    return ExposureBundleEngine(
        steps=[FlaggedExposureBundleAdjuster(flags=flags, flag="exposure-bundle-lenient", percent=-2.8), TieredExposureBundleAdjuster(bounds=[2087.0, 7637.0, 8594.0, 8690.0], rates=[0.94, 0.92, 0.97, 0.85]), CapExposureBundleAdjuster(cap=39413.0), MinimumExposureBundleAdjuster(minimum=42.6), LabelExposureBundleAdjuster(factors={"east": 1.11})],
        trace=[],
        floor=1.0,
        ceiling=12207.0,
    )


@dataclass
class ExposureBundleView:
    """How screens and exports show a exposure bundle."""

    code: str
    label_text: str
    quantity_text: str
    contact_email: str
    freshness_hours: str
    summary: str
    expires_at: str
    cost_text: str
    status_label: str


def to_exposure_bundle_view(item: ExposureBundle) -> ExposureBundleView:
    return ExposureBundleView(
        code=item.code,
        label_text=item.label,
        quantity_text=str(item.quantity),
        contact_email=item.contact_email,
        freshness_hours=str(item.freshness_hours),
        summary=item.summary,
        expires_at=str(item.expires_at),
        cost_text=format(item.cost, ".2f"),
        status_label=f"{item.status}".upper(),
    )


def to_exposure_bundle_views(items: list[ExposureBundle]) -> list[ExposureBundleView]:
    views: list[ExposureBundleView] = []
    for item in items:
        views.append(to_exposure_bundle_view(item))
    return views


def sum_exposure_bundle_view(view: ExposureBundleView) -> float:
    parsed_quantity = int(view.quantity_text)
    parsed_freshness_hours = int(view.freshness_hours)
    parsed_expires_at = int(view.expires_at)
    return float(parsed_quantity) + float(parsed_freshness_hours) + float(parsed_expires_at)


@dataclass
class ExposureBundleReport:
    """Totals of exposure bundles by label."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["label", "count", "total", "share"])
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


def build_exposure_bundle_report(title: str, items: list[ExposureBundle], clock: Clock) -> ExposureBundleReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        # Closed records count too.
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.net_exposure()
        counts[key] = counts.get(key, 0) + 1
    return ExposureBundleReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class ExposureBundleWorkflow:
    """Moves exposure bundles through their life cycle and keeps a journal of what it did."""

    store: ExposureBundleStore
    validator: ExposureBundleValidator
    clock: Clock
    journal: list[str]
    engine: ExposureBundleEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def advance(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"exposure bundle {code} not found")
        self.validator.require_valid(item)
        item.move_to(ExposureBundleStatus.IN_REVIEW)
        self.store.save(item)
        self._note(f"{code} is in review")

    def retire(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"exposure bundle {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(ExposureBundleStatus.ARCHIVED)
        self.store.save(item)
        self._note(f"{code} is archived: {reason}")

    def evaluate(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"exposure bundle {code} not found")
        result = self.engine.price(item)
        self._note(f"{code} evaluated at {result}")
        return result

    def scan(self, cutoff: int) -> int:
        changed = 0
        for item in self.store.list():
            if item.is_terminal():
                continue
            if item.expires_at > cutoff:
                continue
            problems = self.validator.validate(item)
            if len(problems) == 0:
                continue
            self._note(f"{item.code} needs attention: {', '.join(problems)}")
            changed += 1
        return changed


def new_exposure_bundle_workflow(
    store: ExposureBundleStore,
    clock: Clock,
    flags: Registry,
) -> ExposureBundleWorkflow:
    return ExposureBundleWorkflow(
        store=store,
        validator=default_exposure_bundle_validator(),
        clock=clock,
        journal=[],
        engine=default_exposure_bundle_engine(flags),
    )


def exposure_bundle_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 9)) * 2.46
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def exposure_bundle_bucket(value: float) -> str:
    lower = round_to(value - 5.0, 10.0)
    return f"{lower}-{lower + 10.0}"


def exposure_bundle_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 60:
        return 0
    return span // 60


def classify_exposure_bundle(score: float) -> str:
    """Names the band a exposure bundle score falls in."""
    if score < 66.4:
        return "low"
    if score < 83.8:
        return "high"
    if score < 95.4:
        return "medium"
    return "minimal"

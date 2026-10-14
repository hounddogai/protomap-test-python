"""Rolling classification entries: the record, its validation rules, stores, calculation, views, reports, and policies.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take, unique_strings
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class RollingClassificationEntryStatus(StrEnum):
    """Where a rolling classification entry is in its life cycle."""

    IDLE = "idle"
    WARMING = "warming"
    READY = "ready"
    DRAINING = "draining"
    STOPPED = "stopped"


@dataclass
class RollingClassificationEntry:
    """One rolling classification entry, with what the planners need to act on it."""

    code: str
    name: str
    ratio: float
    notes: str
    grace_days: int
    floor_value: float
    region: str
    status: RollingClassificationEntryStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case RollingClassificationEntryStatus.STOPPED:
                return True
        return False

    def can_move_to(self, next_: RollingClassificationEntryStatus) -> bool:
        match self.status:
            case RollingClassificationEntryStatus.IDLE:
                return next_ == RollingClassificationEntryStatus.READY or next_ == RollingClassificationEntryStatus.STOPPED
            case RollingClassificationEntryStatus.WARMING:
                return next_ == RollingClassificationEntryStatus.READY or next_ == RollingClassificationEntryStatus.DRAINING
            case RollingClassificationEntryStatus.READY:
                return next_ == RollingClassificationEntryStatus.STOPPED
            case RollingClassificationEntryStatus.DRAINING:
                return next_ == RollingClassificationEntryStatus.STOPPED
        return False

    def move_to(self, next_: RollingClassificationEntryStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"rolling classification entry {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code} ({self.name})"

    def net_total(self) -> float:
        return round(self.floor_value - float(self.grace_days), 2)

    def copy(self) -> RollingClassificationEntry:
        return RollingClassificationEntry(
            code=self.code,
            name=self.name,
            ratio=self.ratio,
            notes=self.notes,
            grace_days=self.grace_days,
            floor_value=self.floor_value,
            region=self.region,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.region)


def new_rolling_classification_entry(code: str, name: str) -> RollingClassificationEntry:
    """Starts a rolling classification entry in status idle."""
    return RollingClassificationEntry(
        code=code,
        name=name,
        ratio=0.0,
        notes="",
        grace_days=0,
        floor_value=0.0,
        region="",
        status=RollingClassificationEntryStatus.IDLE,
    )


class RollingClassificationEntryRule(Protocol):
    """A rule a rolling classification entry must pass. Check returns its problems, or none."""

    def check(self, item: RollingClassificationEntry) -> list[str]: ...


@dataclass
class RollingClassificationEntryRegionLengthRule:
    max_length: int

    def check(self, item: RollingClassificationEntry) -> list[str]:
        size = len(item.region)
        if size > self.max_length:
            return [f"region is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class RollingClassificationEntryRatioRangeRule:
    min: float
    max: float

    def check(self, item: RollingClassificationEntry) -> list[str]:
        value = item.ratio
        if value < self.min or value > self.max:
            return [f"ratio {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class RollingClassificationEntryAllowedNameRule:
    allowed: list[str]

    def check(self, item: RollingClassificationEntry) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.name) in self.allowed:
            return [f"name {item.name} is unknown"]
        return []


@dataclass
class RollingClassificationEntryRequiredNameRule:
    message: str

    def check(self, item: RollingClassificationEntry) -> list[str]:
        if item.name.strip() == "":
            return [self.message]
        return []


@dataclass
class RollingClassificationEntryRequiredNotesRule:
    message: str

    def check(self, item: RollingClassificationEntry) -> list[str]:
        if item.notes.strip() == "":
            return [self.message]
        return []


@dataclass
class RollingClassificationEntryRequiredCodeRule:
    message: str

    def check(self, item: RollingClassificationEntry) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class RollingClassificationEntryValidator:
    """Runs every rule of a rolling classification entry."""

    rules: list[RollingClassificationEntryRule]

    def validate(self, item: RollingClassificationEntry) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: RollingClassificationEntry) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[RollingClassificationEntry]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_rolling_classification_entry_validator() -> RollingClassificationEntryValidator:
    return RollingClassificationEntryValidator(
        rules=[RollingClassificationEntryRegionLengthRule(max_length=255), RollingClassificationEntryRatioRangeRule(min=2.5, max=2877.4), RollingClassificationEntryAllowedNameRule(allowed=["capped", "lenient", "weighted"]), RollingClassificationEntryRequiredNameRule(message="rolling classification entry needs this field"), RollingClassificationEntryRequiredNotesRule(message="rolling classification entry needs a value"), RollingClassificationEntryRequiredCodeRule(message="rolling classification entry needs a value")],
    )


class RollingClassificationEntryStore(Protocol):
    """Keeps rolling classification entries by code."""

    def find(self, code: str) -> RollingClassificationEntry | None: ...

    def save(self, item: RollingClassificationEntry) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[RollingClassificationEntry]: ...


@dataclass
class MemoryRollingClassificationEntryStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, RollingClassificationEntry]
    order: list[str]

    def find(self, code: str) -> RollingClassificationEntry | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: RollingClassificationEntry) -> None:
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

    def list(self) -> list[RollingClassificationEntry]:
        out: list[RollingClassificationEntry] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_rolling_classification_entry_store() -> RollingClassificationEntryStore:
    return MemoryRollingClassificationEntryStore(items={}, order=[])


@dataclass
class CachedRollingClassificationEntryStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryRollingClassificationEntryStore
    entries: dict[str, RollingClassificationEntry]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> RollingClassificationEntry | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> RollingClassificationEntry | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: RollingClassificationEntry) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[RollingClassificationEntry]:
        return self.inner.list()


def new_cached_rolling_classification_entry_store(
    inner: MemoryRollingClassificationEntryStore,
    ttl: int,
    clock: Clock,
) -> RollingClassificationEntryStore:
    return CachedRollingClassificationEntryStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class RollingClassificationEntryQuery:
    """Selects rolling classification entries. Empty fields match all."""

    region: str
    min_grace_days: int
    statuses: list[str]
    limit: int

    def matches(self, item: RollingClassificationEntry) -> bool:
        if self.region != "" and normalize(item.region) != normalize(self.region):
            return False
        if item.grace_days < self.min_grace_days:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[RollingClassificationEntry]) -> list[RollingClassificationEntry]:
        matched: list[RollingClassificationEntry] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_rolling_classification_entries(
    store: RollingClassificationEntryStore,
    query: RollingClassificationEntryQuery,
) -> list[RollingClassificationEntry]:
    return query.apply(store.list())


class RollingClassificationEntryStep(Protocol):
    """One step of the rolling classification entry calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: RollingClassificationEntry, value: float) -> float: ...


@dataclass
class CapRollingClassificationEntryAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: RollingClassificationEntry, value: float) -> float:
        return min(value, self.cap)


@dataclass
class TieredRollingClassificationEntryAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: RollingClassificationEntry, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class RoundingRollingClassificationEntryAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: RollingClassificationEntry, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class RegionRollingClassificationEntryAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by region"

    def adjust(self, item: RollingClassificationEntry, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class RollingClassificationEntryGraceDaysOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus grace days times {self.weight}"

    def adjust(self, item: RollingClassificationEntry, value: float) -> float:
        return value + float(item.grace_days) * self.weight


@dataclass
class FlaggedRollingClassificationEntryAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: RollingClassificationEntry, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class RollingClassificationEntryEngine:
    """Runs the rolling classification entry steps in order and keeps a trace of each."""

    steps: list[RollingClassificationEntryStep]
    trace: list[str]
    floor: float
    ceiling: float

    def compute(self, item: RollingClassificationEntry) -> float:
        current = item.net_total()
        self.trace = []
        for index in range(len(self.steps)):
            step = self.steps[index]
            before = current
            current = step.adjust(item, current)
            if before != current:
                self.trace.append(f"{index + 1}. {step.describe()} changed {before} to {current}")
        if current < self.floor:
            return self.floor
        if current > self.ceiling:
            return self.ceiling
        return current

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[RollingClassificationEntry]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.compute(item)
        return results


def default_rolling_classification_entry_engine(flags: Registry) -> RollingClassificationEntryEngine:
    return RollingClassificationEntryEngine(
        steps=[CapRollingClassificationEntryAdjuster(cap=36474.0), TieredRollingClassificationEntryAdjuster(bounds=[498.0, 3097.0, 9328.0], rates=[0.83, 1.12, 0.95]), RoundingRollingClassificationEntryAdjuster(step=1.0), RegionRollingClassificationEntryAdjuster(factors={"online": 1.23}), RollingClassificationEntryGraceDaysOffsetAdjuster(weight=0.85), FlaggedRollingClassificationEntryAdjuster(flags=flags, flag="rolling-classification-entry-primary", percent=-6.6)],
        trace=[],
        floor=0.9,
        ceiling=73360.8,
    )


@dataclass
class RollingClassificationEntryView:
    """How screens and exports show a rolling classification entry."""

    code: str
    name_text: str
    ratio: str
    notes: str
    grace_days_text: str
    floor_value_text: str
    region: str
    status_label: str


def to_rolling_classification_entry_view(item: RollingClassificationEntry) -> RollingClassificationEntryView:
    return RollingClassificationEntryView(
        code=truncate(item.code, 120),
        name_text=item.name,
        ratio=format(item.ratio, ".2f"),
        notes=item.notes,
        grace_days_text=str(item.grace_days),
        floor_value_text=format(item.floor_value, ".2f"),
        region=item.region,
        status_label=f"{item.status}".upper(),
    )


def to_rolling_classification_entry_views(
    items: list[RollingClassificationEntry],
) -> list[RollingClassificationEntryView]:
    views: list[RollingClassificationEntryView] = []
    for item in items:
        views.append(to_rolling_classification_entry_view(item))
    return views


def sum_rolling_classification_entry_view(view: RollingClassificationEntryView) -> float:
    parsed_ratio = float(view.ratio)
    parsed_grace_days = int(view.grace_days_text)
    parsed_floor_value = float(view.floor_value_text)
    return parsed_ratio + float(parsed_grace_days) + parsed_floor_value


@dataclass
class RollingClassificationEntryReport:
    """Totals of rolling classification entries by region."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["region", "count", "total", "share"])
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


def build_rolling_classification_entry_report(
    title: str,
    items: list[RollingClassificationEntry],
    clock: Clock,
) -> RollingClassificationEntryReport:
    groups: dict[str, list[RollingClassificationEntry]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[RollingClassificationEntry] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.net_total()), 2)
        counts[key] = len(members)
    return RollingClassificationEntryReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def rolling_classification_entry_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 30548.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 30548.0:
            break
        spent += amount
        accepted += 1
    return accepted


def merge_rolling_classification_entry_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def rolling_classification_entry_bucket(value: float) -> str:
    lower = round_to(value - 50.0, 100.0)
    return f"{lower}-{lower + 100.0}"


def rolling_classification_entry_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 3600:
        return 0
    return span // 60

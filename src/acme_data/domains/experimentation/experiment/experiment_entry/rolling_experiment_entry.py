"""Rolling experiment entries: the record, its validation rules, stores, calculation, views, reports, policies, and
what it derives from other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.experimentation.exposure.milestone.exposure_claim import exposure_claim_bucket
from acme_data.domains.experimentation.exposure.milestone.scheduled_exposure_milestone import (
    ScheduledExposureMilestone,
)
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take, unique_strings
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import percent
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class RollingExperimentEntryStatus(StrEnum):
    """Where a rolling experiment entry is in its life cycle."""

    DRAFT = "draft"
    PENDING = "pending"
    ACTIVE = "active"
    SUSPENDED = "suspended"
    CLOSED = "closed"


@dataclass
class RollingExperimentEntry:
    """One rolling experiment entry, with what the planners need to act on it."""

    code: str
    title: str
    label: str
    accuracy: float
    dataset_id: str
    discount: float
    rate: float
    sequence: int
    status: RollingExperimentEntryStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case RollingExperimentEntryStatus.CLOSED:
                return True
        return False

    def can_move_to(self, next_: RollingExperimentEntryStatus) -> bool:
        match self.status:
            case RollingExperimentEntryStatus.DRAFT:
                match next_:
                    case RollingExperimentEntryStatus.PENDING | RollingExperimentEntryStatus.CLOSED:
                        return True
                return False
            case RollingExperimentEntryStatus.PENDING:
                return next_ == RollingExperimentEntryStatus.CLOSED
            case RollingExperimentEntryStatus.ACTIVE:
                return next_ == RollingExperimentEntryStatus.CLOSED
            case RollingExperimentEntryStatus.SUSPENDED:
                return next_ == RollingExperimentEntryStatus.CLOSED
        return False

    def move_to(self, next_: RollingExperimentEntryStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"rolling experiment entry {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{self.code} ({self.title})"

    def adjusted_value(self) -> float:
        return round(self.accuracy * float(self.sequence), 2)

    def copy(self) -> RollingExperimentEntry:
        return RollingExperimentEntry(
            code=self.code,
            title=self.title,
            label=self.label,
            accuracy=self.accuracy,
            dataset_id=self.dataset_id,
            discount=self.discount,
            rate=self.rate,
            sequence=self.sequence,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.title)


def new_rolling_experiment_entry(code: str, title: str) -> RollingExperimentEntry:
    """Starts a rolling experiment entry in status draft."""
    return RollingExperimentEntry(
        code=code,
        title=title,
        label="",
        accuracy=0.0,
        dataset_id="",
        discount=0.0,
        rate=0.0,
        sequence=0,
        status=RollingExperimentEntryStatus.DRAFT,
    )


class RollingExperimentEntryRule(Protocol):
    """A rule a rolling experiment entry must pass. Check returns its problems, or none."""

    def check(self, item: RollingExperimentEntry) -> list[str]: ...


@dataclass
class RollingExperimentEntryRateRangeRule:
    min: float
    max: float

    def check(self, item: RollingExperimentEntry) -> list[str]:
        value = item.rate
        problems: list[str] = []
        if value < self.min:
            problems.append(f"rate {value} is below {self.min}")
        if value > self.max:
            problems.append(f"rate {value} is above {self.max}")
        return problems


@dataclass
class RollingExperimentEntryRequiredTitleRule:
    message: str

    def check(self, item: RollingExperimentEntry) -> list[str]:
        if item.title.strip() == "":
            return [self.message]
        return []


@dataclass
class RollingExperimentEntryAllowedDatasetIdRule:
    allowed: list[str]

    def check(self, item: RollingExperimentEntry) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.dataset_id) in self.allowed:
            return [f"dataset id {item.dataset_id} is stale"]
        return []


@dataclass
class RollingExperimentEntryDatasetIdLengthRule:
    max_length: int

    def check(self, item: RollingExperimentEntry) -> list[str]:
        size = len(item.dataset_id)
        if size > self.max_length:
            return [f"dataset id is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class RollingExperimentEntryValidator:
    """Runs every rule of a rolling experiment entry."""

    rules: list[RollingExperimentEntryRule]

    def validate(self, item: RollingExperimentEntry) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: RollingExperimentEntry) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[RollingExperimentEntry]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_rolling_experiment_entry_validator() -> RollingExperimentEntryValidator:
    return RollingExperimentEntryValidator(
        rules=[RollingExperimentEntryRateRangeRule(min=2.9, max=182.2), RollingExperimentEntryRequiredTitleRule(message="rolling experiment entry needs a value"), RollingExperimentEntryAllowedDatasetIdRule(allowed=["seasonal"]), RollingExperimentEntryDatasetIdLengthRule(max_length=1000)],
    )


class RollingExperimentEntryStore(Protocol):
    """Keeps rolling experiment entries by code."""

    def find(self, code: str) -> RollingExperimentEntry | None: ...

    def save(self, item: RollingExperimentEntry) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[RollingExperimentEntry]: ...


@dataclass
class MemoryRollingExperimentEntryStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, RollingExperimentEntry]
    order: list[str]

    def find(self, code: str) -> RollingExperimentEntry | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: RollingExperimentEntry) -> None:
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

    def list(self) -> list[RollingExperimentEntry]:
        out: list[RollingExperimentEntry] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_rolling_experiment_entry_store() -> RollingExperimentEntryStore:
    return MemoryRollingExperimentEntryStore(items={}, order=[])


@dataclass
class CachedRollingExperimentEntryStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryRollingExperimentEntryStore
    entries: dict[str, RollingExperimentEntry]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> RollingExperimentEntry | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> RollingExperimentEntry | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: RollingExperimentEntry) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[RollingExperimentEntry]:
        return self.inner.list()


def new_cached_rolling_experiment_entry_store(
    inner: MemoryRollingExperimentEntryStore,
    ttl: int,
    clock: Clock,
) -> RollingExperimentEntryStore:
    return CachedRollingExperimentEntryStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class RollingExperimentEntryQuery:
    """Selects rolling experiment entries. Empty fields match all."""

    title: str
    min_rate: float
    statuses: list[str]
    limit: int

    def matches(self, item: RollingExperimentEntry) -> bool:
        if self.title != "" and normalize(item.title) != normalize(self.title):
            return False
        if item.rate < self.min_rate:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[RollingExperimentEntry]) -> list[RollingExperimentEntry]:
        matched: list[RollingExperimentEntry] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_rolling_experiment_entries(
    store: RollingExperimentEntryStore,
    query: RollingExperimentEntryQuery,
) -> list[RollingExperimentEntry]:
    return query.apply(store.list())


class RollingExperimentEntryFactor(Protocol):
    """One step of the rolling experiment entry calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: RollingExperimentEntry, value: float) -> float: ...


@dataclass
class FlaggedRollingExperimentEntryAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: RollingExperimentEntry, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class TitleRollingExperimentEntryAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by title"

    def adjust(self, item: RollingExperimentEntry, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class TieredRollingExperimentEntryAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: RollingExperimentEntry, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class CapRollingExperimentEntryAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: RollingExperimentEntry, value: float) -> float:
        return min(value, self.cap)


@dataclass
class RollingExperimentEntryEngine:
    """Runs the rolling experiment entry steps in order and keeps a trace of each."""

    steps: list[RollingExperimentEntryFactor]
    trace: list[str]
    floor: float
    ceiling: float

    def run(self, item: RollingExperimentEntry) -> float:
        current = item.adjusted_value()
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

    def evaluate_all(self, items: list[RollingExperimentEntry]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.run(item)
        return results


def default_rolling_experiment_entry_engine(flags: Registry) -> RollingExperimentEntryEngine:
    return RollingExperimentEntryEngine(
        steps=[FlaggedRollingExperimentEntryAdjuster(flags=flags, flag="rolling-experiment-entry-scheduled", percent=-1.2), TitleRollingExperimentEntryAdjuster(factors={"west": 0.87, "retail": 1.09, "online": 1.12}), TieredRollingExperimentEntryAdjuster(bounds=[2891.0, 4995.0, 6850.0, 8658.0], rates=[0.99, 0.81, 0.99, 1.12]), CapRollingExperimentEntryAdjuster(cap=25083.0)],
        trace=[],
        floor=3.0,
        ceiling=69658.1,
    )


@dataclass
class RollingExperimentEntryView:
    """How screens and exports show a rolling experiment entry."""

    code_text: str
    title_text: str
    label: str
    accuracy: str
    dataset_id: str
    discount: str
    rate: str
    sequence: str
    status_label: str


def to_rolling_experiment_entry_view(item: RollingExperimentEntry) -> RollingExperimentEntryView:
    return RollingExperimentEntryView(
        code_text=truncate(item.code, 80),
        title_text=truncate(item.title, 120),
        label=item.label,
        accuracy=format(item.accuracy, ".2f"),
        dataset_id=truncate(item.dataset_id, 40),
        discount=format(item.discount, ".2f"),
        rate=format(item.rate, ".2f"),
        sequence=str(item.sequence),
        status_label=f"{item.status}".upper(),
    )


def to_rolling_experiment_entry_views(items: list[RollingExperimentEntry]) -> list[RollingExperimentEntryView]:
    views: list[RollingExperimentEntryView] = []
    for item in items:
        views.append(to_rolling_experiment_entry_view(item))
    return views


def sum_rolling_experiment_entry_view(view: RollingExperimentEntryView) -> float:
    parsed_accuracy = float(view.accuracy)
    parsed_discount = float(view.discount)
    parsed_rate = float(view.rate)
    return parsed_accuracy + parsed_discount + parsed_rate


@dataclass
class RollingExperimentEntryReport:
    """Totals of rolling experiment entries by title."""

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


def build_rolling_experiment_entry_report(
    title: str,
    items: list[RollingExperimentEntry],
    clock: Clock,
) -> RollingExperimentEntryReport:
    groups: dict[str, list[RollingExperimentEntry]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[RollingExperimentEntry] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.adjusted_value()), 2)
        counts[key] = len(members)
    return RollingExperimentEntryReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def merge_rolling_experiment_entry_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def normalize_rolling_experiment_entry_code(code: str) -> str:
    """Puts a rolling experiment entry code in its canonical REE- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("REE-"):
        return clean
    return f"REE-{clean.replace(' ', '-')}"


def rolling_experiment_entry_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 84518.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 84518.0:
            break
        spent += amount
        accepted += 1
    return accepted


def summarize_scheduled_exposure_milestones_for_entry(items: list[ScheduledExposureMilestone]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.weighted_volume()
    return totals


def derive_rolling_experiment_entries_from_milestone(
    items: list[ScheduledExposureMilestone],
) -> list[RollingExperimentEntry]:
    out: list[RollingExperimentEntry] = []
    for item in items:
        derived = new_rolling_experiment_entry(item.code + "-plan", item.label())
        out.append(derived)
    return out


def project_rolling_experiment_entry(item: RollingExperimentEntry) -> str:
    return exposure_claim_bucket(item.adjusted_value())

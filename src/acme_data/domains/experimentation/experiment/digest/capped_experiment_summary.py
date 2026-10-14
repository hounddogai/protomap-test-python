"""Capped experiment summaries: the record, its validation rules, stores, calculation, views, reports, workflow, and
policies.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp_float, percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class CappedExperimentSummaryStatus(StrEnum):
    """Where a capped experiment summary is in its life cycle."""

    PLANNED = "planned"
    SCHEDULED = "scheduled"
    IN_PROGRESS = "in_progress"
    COMPLETED = "completed"
    CANCELLED = "cancelled"


@dataclass
class CappedExperimentSummary:
    """A capped experiment summary as the experiment team keeps it."""

    code: str
    label: str
    contact_email: str
    created_at: int
    row_count: int
    bytes_scanned: int
    pinned: bool
    region: str
    batch_size: int
    unit: str
    timezone: str
    status: CappedExperimentSummaryStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case CappedExperimentSummaryStatus.CANCELLED:
                return True
        return False

    def can_move_to(self, next_: CappedExperimentSummaryStatus) -> bool:
        match self.status:
            case CappedExperimentSummaryStatus.PLANNED:
                match next_:
                    case CappedExperimentSummaryStatus.IN_PROGRESS:
                        return True
                return False
            case CappedExperimentSummaryStatus.SCHEDULED:
                match next_:
                    case CappedExperimentSummaryStatus.IN_PROGRESS:
                        return True
                return False
            case CappedExperimentSummaryStatus.IN_PROGRESS:
                match next_:
                    case CappedExperimentSummaryStatus.COMPLETED | CappedExperimentSummaryStatus.CANCELLED:
                        return True
                return False
            case CappedExperimentSummaryStatus.COMPLETED:
                return next_ == CappedExperimentSummaryStatus.CANCELLED
        return False

    def move_to(self, next_: CappedExperimentSummaryStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"capped experiment summary {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.created_at = int(time.time())

    def display_label(self) -> str:
        return f"{self.code} ({self.label})"

    def net_exposure(self) -> float:
        return round(float(self.created_at) + float(self.batch_size), 2)

    def copy(self) -> CappedExperimentSummary:
        return CappedExperimentSummary(
            code=self.code,
            label=self.label,
            contact_email=self.contact_email,
            created_at=self.created_at,
            row_count=self.row_count,
            bytes_scanned=self.bytes_scanned,
            pinned=self.pinned,
            region=self.region,
            batch_size=self.batch_size,
            unit=self.unit,
            timezone=self.timezone,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.region)


def new_capped_experiment_summary(code: str, label: str) -> CappedExperimentSummary:
    """Starts a capped experiment summary in status planned."""
    return CappedExperimentSummary(
        code=code,
        label=label,
        contact_email="",
        created_at=0,
        row_count=0,
        bytes_scanned=0,
        pinned=False,
        region="",
        batch_size=0,
        unit="",
        timezone="",
        status=CappedExperimentSummaryStatus.PLANNED,
    )


class CappedExperimentSummaryRule(Protocol):
    """A rule a capped experiment summary must pass. Check returns its problems, or none."""

    def check(self, item: CappedExperimentSummary) -> list[str]: ...


@dataclass
class CappedExperimentSummaryRequiredCodeRule:
    message: str

    def check(self, item: CappedExperimentSummary) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class CappedExperimentSummaryRowCountRangeRule:
    min: int
    max: int

    def check(self, item: CappedExperimentSummary) -> list[str]:
        value = item.row_count
        if value < self.min or value > self.max:
            return [f"row count {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class CappedExperimentSummaryCreatedAtRangeRule:
    min: int
    max: int

    def check(self, item: CappedExperimentSummary) -> list[str]:
        value = item.created_at
        problems: list[str] = []
        if value < self.min:
            problems.append(f"created at {value} is below {self.min}")
        if value > self.max:
            problems.append(f"created at {value} is above {self.max}")
        return problems


@dataclass
class CappedExperimentSummaryBatchSizeRangeRule:
    min: int
    max: int

    def check(self, item: CappedExperimentSummary) -> list[str]:
        value = item.batch_size
        problems: list[str] = []
        if value < self.min:
            problems.append(f"batch size {value} is below {self.min}")
        if value > self.max:
            problems.append(f"batch size {value} is above {self.max}")
        return problems


@dataclass
class CappedExperimentSummaryBytesScannedRangeRule:
    min: int
    max: int

    def check(self, item: CappedExperimentSummary) -> list[str]:
        value = item.bytes_scanned
        problems: list[str] = []
        if value < self.min:
            problems.append(f"bytes scanned {value} is below {self.min}")
        if value > self.max:
            problems.append(f"bytes scanned {value} is above {self.max}")
        return problems


@dataclass
class CappedExperimentSummaryRequiredRegionRule:
    message: str

    def check(self, item: CappedExperimentSummary) -> list[str]:
        if item.region.strip() == "":
            return [self.message]
        return []


@dataclass
class CappedExperimentSummaryValidator:
    """Runs every rule of a capped experiment summary."""

    rules: list[CappedExperimentSummaryRule]

    def validate(self, item: CappedExperimentSummary) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: CappedExperimentSummary) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[CappedExperimentSummary]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_capped_experiment_summary_validator() -> CappedExperimentSummaryValidator:
    return CappedExperimentSummaryValidator(
        rules=[CappedExperimentSummaryRequiredCodeRule(message="capped experiment summary needs an entry"), CappedExperimentSummaryRowCountRangeRule(min=80, max=86400), CappedExperimentSummaryCreatedAtRangeRule(min=32, max=255), CappedExperimentSummaryBatchSizeRangeRule(min=255, max=86400), CappedExperimentSummaryBytesScannedRangeRule(min=16, max=1000), CappedExperimentSummaryRequiredRegionRule(message="capped experiment summary needs an entry")],
    )


class CappedExperimentSummaryStore(Protocol):
    """Keeps capped experiment summaries by code."""

    def find(self, code: str) -> CappedExperimentSummary | None: ...

    def save(self, item: CappedExperimentSummary) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[CappedExperimentSummary]: ...


@dataclass
class MemoryCappedExperimentSummaryStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, CappedExperimentSummary]
    order: list[str]

    def find(self, code: str) -> CappedExperimentSummary | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: CappedExperimentSummary) -> None:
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

    def list(self) -> list[CappedExperimentSummary]:
        out: list[CappedExperimentSummary] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_capped_experiment_summary_store() -> CappedExperimentSummaryStore:
    return MemoryCappedExperimentSummaryStore(items={}, order=[])


@dataclass
class CachedCappedExperimentSummaryStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryCappedExperimentSummaryStore
    entries: dict[str, CappedExperimentSummary]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> CappedExperimentSummary | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> CappedExperimentSummary | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: CappedExperimentSummary) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[CappedExperimentSummary]:
        return self.inner.list()


def new_cached_capped_experiment_summary_store(
    inner: MemoryCappedExperimentSummaryStore,
    ttl: int,
    clock: Clock,
) -> CappedExperimentSummaryStore:
    return CachedCappedExperimentSummaryStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class CappedExperimentSummaryQuery:
    """Selects capped experiment summaries. Empty fields match all."""

    region: str
    min_bytes_scanned: int
    statuses: list[str]
    limit: int

    def matches(self, item: CappedExperimentSummary) -> bool:
        if self.region != "" and normalize(item.region) != normalize(self.region):
            return False
        if item.bytes_scanned < self.min_bytes_scanned:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[CappedExperimentSummary]) -> list[CappedExperimentSummary]:
        matched: list[CappedExperimentSummary] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_capped_experiment_summaries(
    store: CappedExperimentSummaryStore,
    query: CappedExperimentSummaryQuery,
) -> list[CappedExperimentSummary]:
    return query.apply(store.list())


class CappedExperimentSummaryStep(Protocol):
    """One step of the capped experiment summary calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: CappedExperimentSummary, value: float) -> float: ...


@dataclass
class FlaggedCappedExperimentSummaryAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: CappedExperimentSummary, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class CapCappedExperimentSummaryAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: CappedExperimentSummary, value: float) -> float:
        return min(value, self.cap)


@dataclass
class TieredCappedExperimentSummaryAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: CappedExperimentSummary, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class CappedExperimentSummaryEngine:
    """Runs the capped experiment summary steps in order and keeps a trace of each."""

    steps: list[CappedExperimentSummaryStep]
    trace: list[str]
    floor: float
    ceiling: float

    def price(self, item: CappedExperimentSummary) -> float:
        current = item.net_exposure()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[CappedExperimentSummary]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.price(item)
        return results


def default_capped_experiment_summary_engine(flags: Registry) -> CappedExperimentSummaryEngine:
    return CappedExperimentSummaryEngine(
        steps=[FlaggedCappedExperimentSummaryAdjuster(flags=flags, flag="capped-experiment-summary-pending", percent=9.4), CapCappedExperimentSummaryAdjuster(cap=24493.0), TieredCappedExperimentSummaryAdjuster(bounds=[4491.0, 4659.0], rates=[1.16, 1.1])],
        trace=[],
        floor=3.6,
        ceiling=53017.7,
    )


@dataclass
class CappedExperimentSummaryView:
    """How screens and exports show a capped experiment summary."""

    code_text: str
    label: str
    contact_email_text: str
    created_at_text: str
    row_count: str
    bytes_scanned: str
    pinned: str
    region: str
    batch_size: str
    unit: str
    timezone_text: str
    status_label: str


def to_capped_experiment_summary_view(item: CappedExperimentSummary) -> CappedExperimentSummaryView:
    return CappedExperimentSummaryView(
        code_text=truncate(item.code, 40),
        label=item.label,
        contact_email_text=item.contact_email,
        created_at_text=str(item.created_at),
        row_count=str(item.row_count),
        bytes_scanned=str(item.bytes_scanned),
        pinned=f"{item.pinned}",
        region=item.region,
        batch_size=str(item.batch_size),
        unit=truncate(item.unit, 120),
        timezone_text=truncate(item.timezone, 40),
        status_label=f"{item.status}".upper(),
    )


def to_capped_experiment_summary_views(items: list[CappedExperimentSummary]) -> list[CappedExperimentSummaryView]:
    views: list[CappedExperimentSummaryView] = []
    for item in items:
        views.append(to_capped_experiment_summary_view(item))
    return views


def sum_capped_experiment_summary_view(view: CappedExperimentSummaryView) -> float:
    parsed_created_at = int(view.created_at_text)
    parsed_row_count = int(view.row_count)
    parsed_bytes_scanned = int(view.bytes_scanned)
    return float(parsed_created_at) + float(parsed_row_count) + float(parsed_bytes_scanned)


@dataclass
class CappedExperimentSummaryReport:
    """Totals of capped experiment summaries by region."""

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


def build_capped_experiment_summary_report(
    title: str,
    items: list[CappedExperimentSummary],
    clock: Clock,
) -> CappedExperimentSummaryReport:
    groups: dict[str, list[CappedExperimentSummary]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[CappedExperimentSummary] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.net_exposure()), 2)
        counts[key] = len(members)
    return CappedExperimentSummaryReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class CappedExperimentSummaryDesk:
    """Moves capped experiment summaries through their life cycle and keeps a journal of what it did."""

    store: CappedExperimentSummaryStore
    validator: CappedExperimentSummaryValidator
    clock: Clock
    journal: list[str]
    engine: CappedExperimentSummaryEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def open(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"capped experiment summary {code} not found")
        self.validator.require_valid(item)
        item.move_to(CappedExperimentSummaryStatus.SCHEDULED)
        self.store.save(item)
        self._note(f"{code} is scheduled")

    def retire(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"capped experiment summary {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(CappedExperimentSummaryStatus.CANCELLED)
        self.store.save(item)
        self._note(f"{code} is cancelled: {reason}")

    def estimate(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"capped experiment summary {code} not found")
        result = self.engine.price(item)
        self._note(f"{code} evaluated at {result}")
        return result

    def sweep(self, cutoff: int) -> int:
        changed = 0
        for item in self.store.list():
            if item.is_terminal():
                continue
            if item.created_at > cutoff:
                continue
            problems = self.validator.validate(item)
            if len(problems) == 0:
                continue
            self._note(f"{item.code} needs attention: {', '.join(problems)}")
            changed += 1
        return changed


def new_capped_experiment_summary_desk(
    store: CappedExperimentSummaryStore,
    clock: Clock,
    flags: Registry,
) -> CappedExperimentSummaryDesk:
    return CappedExperimentSummaryDesk(
        store=store,
        validator=default_capped_experiment_summary_validator(),
        clock=clock,
        journal=[],
        engine=default_capped_experiment_summary_engine(flags),
    )


def capped_experiment_summary_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 40338.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 40338.0:
            break
        spent += amount
        accepted += 1
    return accepted


def capped_experiment_summary_bucket(value: float) -> str:
    lower = round_to(value - 12.5, 25.0)
    return f"{lower}-{lower + 25.0}"


def capped_experiment_summary_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 3600:
        return 0
    return span // 3600


def normalize_capped_experiment_summary_code(code: str) -> str:
    """Puts a capped experiment summary code in its canonical CES- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("CES-"):
        return clean
    return f"CES-{clean.replace(' ', '-')}"

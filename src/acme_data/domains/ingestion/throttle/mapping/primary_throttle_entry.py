"""Primary throttle entries: the record, its validation rules, stores, calculation, views, reports, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp, clamp_float, percent, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class PrimaryThrottleEntryStatus(StrEnum):
    """Where a primary throttle entry is in its life cycle."""

    REQUESTED = "requested"
    GRANTED = "granted"
    REVOKED = "revoked"
    EXPIRED = "expired"


@dataclass
class PrimaryThrottleEntry:
    """The record of a primary throttle entry and its current status."""

    code: str
    name: str
    accuracy: float
    sequence: int
    source: str
    window_days: int
    status: PrimaryThrottleEntryStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case PrimaryThrottleEntryStatus.EXPIRED:
                return True
        return False

    def can_move_to(self, next_: PrimaryThrottleEntryStatus) -> bool:
        match self.status:
            case PrimaryThrottleEntryStatus.REQUESTED:
                match next_:
                    case PrimaryThrottleEntryStatus.REVOKED:
                        return True
                return False
            case PrimaryThrottleEntryStatus.GRANTED:
                return next_ == PrimaryThrottleEntryStatus.REVOKED or next_ == PrimaryThrottleEntryStatus.EXPIRED
            case PrimaryThrottleEntryStatus.REVOKED:
                return next_ == PrimaryThrottleEntryStatus.EXPIRED
        return False

    def move_to(self, next_: PrimaryThrottleEntryStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"primary throttle entry {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code} [{self.name}]"

    def effective_total(self) -> float:
        return round(float(self.window_days) + self.accuracy, 2)

    def copy(self) -> PrimaryThrottleEntry:
        return PrimaryThrottleEntry(
            code=self.code,
            name=self.name,
            accuracy=self.accuracy,
            sequence=self.sequence,
            source=self.source,
            window_days=self.window_days,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.source)


def new_primary_throttle_entry(code: str, name: str) -> PrimaryThrottleEntry:
    """Starts a primary throttle entry in status requested."""
    return PrimaryThrottleEntry(
        code=code,
        name=name,
        accuracy=0.0,
        sequence=0,
        source="",
        window_days=0,
        status=PrimaryThrottleEntryStatus.REQUESTED,
    )


class PrimaryThrottleEntryRule(Protocol):
    """A rule a primary throttle entry must pass. Check returns its problems, or none."""

    def check(self, item: PrimaryThrottleEntry) -> list[str]: ...


@dataclass
class PrimaryThrottleEntryAllowedSourceRule:
    allowed: list[str]

    def check(self, item: PrimaryThrottleEntry) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.source) in self.allowed:
            return [f"source {item.source} is too long"]
        return []


@dataclass
class PrimaryThrottleEntryRequiredSourceRule:
    message: str

    def check(self, item: PrimaryThrottleEntry) -> list[str]:
        if item.source.strip() == "":
            return [self.message]
        return []


@dataclass
class PrimaryThrottleEntryNameLengthRule:
    max_length: int

    def check(self, item: PrimaryThrottleEntry) -> list[str]:
        size = len(item.name)
        if size > self.max_length:
            return [f"name is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class PrimaryThrottleEntryCodePrefixRule:
    prefix: str

    def check(self, item: PrimaryThrottleEntry) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class PrimaryThrottleEntryValidator:
    """Runs every rule of a primary throttle entry."""

    rules: list[PrimaryThrottleEntryRule]

    def validate(self, item: PrimaryThrottleEntry) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: PrimaryThrottleEntry) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[PrimaryThrottleEntry]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_primary_throttle_entry_validator() -> PrimaryThrottleEntryValidator:
    return PrimaryThrottleEntryValidator(
        rules=[PrimaryThrottleEntryAllowedSourceRule(allowed=["scheduled", "capped", "adaptive"]), PrimaryThrottleEntryRequiredSourceRule(message="primary throttle entry needs a value"), PrimaryThrottleEntryNameLengthRule(max_length=255), PrimaryThrottleEntryCodePrefixRule(prefix="ACM")],
    )


class PrimaryThrottleEntryStore(Protocol):
    """Keeps primary throttle entries by code."""

    def find(self, code: str) -> PrimaryThrottleEntry | None: ...

    def save(self, item: PrimaryThrottleEntry) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[PrimaryThrottleEntry]: ...


@dataclass
class MemoryPrimaryThrottleEntryStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, PrimaryThrottleEntry]
    order: list[str]

    def find(self, code: str) -> PrimaryThrottleEntry | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: PrimaryThrottleEntry) -> None:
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

    def list(self) -> list[PrimaryThrottleEntry]:
        out: list[PrimaryThrottleEntry] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_primary_throttle_entry_store() -> PrimaryThrottleEntryStore:
    return MemoryPrimaryThrottleEntryStore(items={}, order=[])


@dataclass
class CachedPrimaryThrottleEntryStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryPrimaryThrottleEntryStore
    entries: dict[str, PrimaryThrottleEntry]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> PrimaryThrottleEntry | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> PrimaryThrottleEntry | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: PrimaryThrottleEntry) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[PrimaryThrottleEntry]:
        return self.inner.list()


def new_cached_primary_throttle_entry_store(
    inner: MemoryPrimaryThrottleEntryStore,
    ttl: int,
    clock: Clock,
) -> PrimaryThrottleEntryStore:
    return CachedPrimaryThrottleEntryStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class PrimaryThrottleEntryQuery:
    """Selects primary throttle entries. Empty fields match all."""

    source: str
    min_sequence: int
    statuses: list[str]
    limit: int

    def matches(self, item: PrimaryThrottleEntry) -> bool:
        if self.source != "" and normalize(item.source) != normalize(self.source):
            return False
        if item.sequence < self.min_sequence:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[PrimaryThrottleEntry]) -> list[PrimaryThrottleEntry]:
        matched: list[PrimaryThrottleEntry] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_primary_throttle_entries(
    store: PrimaryThrottleEntryStore,
    query: PrimaryThrottleEntryQuery,
) -> list[PrimaryThrottleEntry]:
    return query.apply(store.list())


class PrimaryThrottleEntryModifier(Protocol):
    """One step of the primary throttle entry calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: PrimaryThrottleEntry, value: float) -> float: ...


@dataclass
class TieredPrimaryThrottleEntryAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: PrimaryThrottleEntry, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class PercentPrimaryThrottleEntryAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: PrimaryThrottleEntry, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class CapPrimaryThrottleEntryAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: PrimaryThrottleEntry, value: float) -> float:
        return min(value, self.cap)


@dataclass
class FlaggedPrimaryThrottleEntryAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: PrimaryThrottleEntry, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class PrimaryThrottleEntryEngine:
    """Runs the primary throttle entry steps in order and keeps a trace of each."""

    steps: list[PrimaryThrottleEntryModifier]
    trace: list[str]
    floor: float
    ceiling: float

    def run(self, item: PrimaryThrottleEntry) -> float:
        current = item.effective_total()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[PrimaryThrottleEntry]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.run(item)
        return results


def default_primary_throttle_entry_engine(flags: Registry) -> PrimaryThrottleEntryEngine:
    return PrimaryThrottleEntryEngine(
        steps=[TieredPrimaryThrottleEntryAdjuster(bounds=[2778.0, 7066.0, 8259.0, 8789.0], rates=[1.1, 0.81, 1.19, 1.1]), PercentPrimaryThrottleEntryAdjuster(percent=-18.9), CapPrimaryThrottleEntryAdjuster(cap=13521.0), FlaggedPrimaryThrottleEntryAdjuster(flags=flags, flag="primary-throttle-entry-legacy", percent=-9.3)],
        trace=[],
        floor=0.7,
        ceiling=39813.8,
    )


@dataclass
class PrimaryThrottleEntryView:
    """How screens and exports show a primary throttle entry."""

    code_text: str
    name: str
    accuracy: str
    sequence: str
    source: str
    window_days: str
    status_label: str


def to_primary_throttle_entry_view(item: PrimaryThrottleEntry) -> PrimaryThrottleEntryView:
    return PrimaryThrottleEntryView(
        code_text=item.code,
        name=item.name,
        accuracy=format(item.accuracy, ".2f"),
        sequence=str(item.sequence),
        source=item.source,
        window_days=str(item.window_days),
        status_label=f"{item.status}".upper(),
    )


def to_primary_throttle_entry_views(items: list[PrimaryThrottleEntry]) -> list[PrimaryThrottleEntryView]:
    views: list[PrimaryThrottleEntryView] = []
    for item in items:
        views.append(to_primary_throttle_entry_view(item))
    return views


def sum_primary_throttle_entry_view(view: PrimaryThrottleEntryView) -> float:
    parsed_accuracy = float(view.accuracy)
    parsed_sequence = int(view.sequence)
    parsed_window_days = int(view.window_days)
    return parsed_accuracy + float(parsed_sequence) + float(parsed_window_days)


@dataclass
class PrimaryThrottleEntryReport:
    """Totals of primary throttle entries by source."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["source", "count", "total", "share"])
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


def build_primary_throttle_entry_report(
    title: str,
    items: list[PrimaryThrottleEntry],
    clock: Clock,
) -> PrimaryThrottleEntryReport:
    groups: dict[str, list[PrimaryThrottleEntry]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[PrimaryThrottleEntry] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.effective_total()), 2)
        counts[key] = len(members)
    return PrimaryThrottleEntryReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def primary_throttle_entry_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 97198.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 97198.0:
            break
        spent += amount
        accepted += 1
    return accepted


def primary_throttle_entry_bucket(value: float) -> str:
    lower = round_to(value - 5.0, 10.0)
    return f"{lower}-{lower + 10.0}"


def primary_throttle_entry_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 10)) * 1.4
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def probe_primary_throttle_entry() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("primary-throttle-entry")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 2)
    except ValueError:
        return -1
    calls += used
    return calls

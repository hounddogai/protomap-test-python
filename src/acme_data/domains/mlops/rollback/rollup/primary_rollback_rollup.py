"""Primary rollback rollups: the record, its validation rules, stores, calculation, views, reports, workflow, and
policies.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take
from acme_data.kit.numbers import clamp_float, percent, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class PrimaryRollbackRollupStatus(StrEnum):
    """Where a primary rollback rollup is in its life cycle."""

    PLANNED = "planned"
    SCHEDULED = "scheduled"
    IN_PROGRESS = "in_progress"
    COMPLETED = "completed"
    CANCELLED = "cancelled"


@dataclass
class PrimaryRollbackRollup:
    """The record of a primary rollback rollup and its current status."""

    code: str
    title: str
    contact_email: str
    version: int
    segment: str
    status: PrimaryRollbackRollupStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case PrimaryRollbackRollupStatus.CANCELLED:
                return True
        return False

    def can_move_to(self, next_: PrimaryRollbackRollupStatus) -> bool:
        match self.status:
            case PrimaryRollbackRollupStatus.PLANNED:
                match next_:
                    case PrimaryRollbackRollupStatus.SCHEDULED | PrimaryRollbackRollupStatus.CANCELLED:
                        return True
                return False
            case PrimaryRollbackRollupStatus.SCHEDULED:
                match next_:
                    case PrimaryRollbackRollupStatus.CANCELLED:
                        return True
                return False
            case PrimaryRollbackRollupStatus.IN_PROGRESS:
                match next_:
                    case PrimaryRollbackRollupStatus.CANCELLED:
                        return True
                return False
            case PrimaryRollbackRollupStatus.COMPLETED:
                match next_:
                    case PrimaryRollbackRollupStatus.CANCELLED:
                        return True
                return False
        return False

    def move_to(self, next_: PrimaryRollbackRollupStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"primary rollback rollup {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.version += 1

    def label(self) -> str:
        return f"{self.code} ({self.title})"

    def measured_value(self) -> float:
        return float(self.version)

    def copy(self) -> PrimaryRollbackRollup:
        return PrimaryRollbackRollup(
            code=self.code,
            title=self.title,
            contact_email=self.contact_email,
            version=self.version,
            segment=self.segment,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.segment)


def new_primary_rollback_rollup(code: str, title: str) -> PrimaryRollbackRollup:
    """Starts a primary rollback rollup in status planned."""
    return PrimaryRollbackRollup(
        code=code,
        title=title,
        contact_email="",
        version=0,
        segment="",
        status=PrimaryRollbackRollupStatus.PLANNED,
    )


class PrimaryRollbackRollupRule(Protocol):
    """A rule a primary rollback rollup must pass. Check returns its problems, or none."""

    def check(self, item: PrimaryRollbackRollup) -> list[str]: ...


@dataclass
class PrimaryRollbackRollupCodeLengthRule:
    max_length: int

    def check(self, item: PrimaryRollbackRollup) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class PrimaryRollbackRollupTitleLengthRule:
    max_length: int

    def check(self, item: PrimaryRollbackRollup) -> list[str]:
        size = len(item.title)
        if size > self.max_length:
            return [f"title is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class PrimaryRollbackRollupRequiredCodeRule:
    message: str

    def check(self, item: PrimaryRollbackRollup) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class PrimaryRollbackRollupContactEmailLengthRule:
    max_length: int

    def check(self, item: PrimaryRollbackRollup) -> list[str]:
        size = len(item.contact_email)
        if size > self.max_length:
            return [f"contact email is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class PrimaryRollbackRollupRequiredTitleRule:
    message: str

    def check(self, item: PrimaryRollbackRollup) -> list[str]:
        if item.title.strip() == "":
            return [self.message]
        return []


@dataclass
class PrimaryRollbackRollupSegmentLengthRule:
    max_length: int

    def check(self, item: PrimaryRollbackRollup) -> list[str]:
        size = len(item.segment)
        if size > self.max_length:
            return [f"segment is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class PrimaryRollbackRollupValidator:
    """Runs every rule of a primary rollback rollup."""

    rules: list[PrimaryRollbackRollupRule]

    def validate(self, item: PrimaryRollbackRollup) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: PrimaryRollbackRollup) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[PrimaryRollbackRollup]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_primary_rollback_rollup_validator() -> PrimaryRollbackRollupValidator:
    return PrimaryRollbackRollupValidator(
        rules=[PrimaryRollbackRollupCodeLengthRule(max_length=86400), PrimaryRollbackRollupTitleLengthRule(max_length=32), PrimaryRollbackRollupRequiredCodeRule(message="primary rollback rollup needs a value"), PrimaryRollbackRollupContactEmailLengthRule(max_length=3600), PrimaryRollbackRollupRequiredTitleRule(message="primary rollback rollup needs a value"), PrimaryRollbackRollupSegmentLengthRule(max_length=32)],
    )


class PrimaryRollbackRollupStore(Protocol):
    """Keeps primary rollback rollups by code."""

    def find(self, code: str) -> PrimaryRollbackRollup | None: ...

    def save(self, item: PrimaryRollbackRollup) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[PrimaryRollbackRollup]: ...


@dataclass
class MemoryPrimaryRollbackRollupStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, PrimaryRollbackRollup]
    order: list[str]

    def find(self, code: str) -> PrimaryRollbackRollup | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: PrimaryRollbackRollup) -> None:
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

    def list(self) -> list[PrimaryRollbackRollup]:
        out: list[PrimaryRollbackRollup] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_primary_rollback_rollup_store() -> PrimaryRollbackRollupStore:
    return MemoryPrimaryRollbackRollupStore(items={}, order=[])


@dataclass
class CachedPrimaryRollbackRollupStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryPrimaryRollbackRollupStore
    entries: dict[str, PrimaryRollbackRollup]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> PrimaryRollbackRollup | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> PrimaryRollbackRollup | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: PrimaryRollbackRollup) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[PrimaryRollbackRollup]:
        return self.inner.list()


def new_cached_primary_rollback_rollup_store(
    inner: MemoryPrimaryRollbackRollupStore,
    ttl: int,
    clock: Clock,
) -> PrimaryRollbackRollupStore:
    return CachedPrimaryRollbackRollupStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class PrimaryRollbackRollupQuery:
    """Selects primary rollback rollups. Empty fields match all."""

    segment: str
    min_version: int
    statuses: list[str]
    limit: int

    def matches(self, item: PrimaryRollbackRollup) -> bool:
        if self.segment != "" and normalize(item.segment) != normalize(self.segment):
            return False
        if item.version < self.min_version:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[PrimaryRollbackRollup]) -> list[PrimaryRollbackRollup]:
        matched: list[PrimaryRollbackRollup] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_primary_rollback_rollups(
    store: PrimaryRollbackRollupStore,
    query: PrimaryRollbackRollupQuery,
) -> list[PrimaryRollbackRollup]:
    return query.apply(store.list())


class PrimaryRollbackRollupModifier(Protocol):
    """One step of the primary rollback rollup calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: PrimaryRollbackRollup, value: float) -> float: ...


@dataclass
class CapPrimaryRollbackRollupAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: PrimaryRollbackRollup, value: float) -> float:
        return min(value, self.cap)


@dataclass
class SegmentPrimaryRollbackRollupAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by segment"

    def adjust(self, item: PrimaryRollbackRollup, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class RoundingPrimaryRollbackRollupAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: PrimaryRollbackRollup, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class PrimaryRollbackRollupEngine:
    """Runs the primary rollback rollup steps in order and keeps a trace of each."""

    steps: list[PrimaryRollbackRollupModifier]
    trace: list[str]
    floor: float
    ceiling: float

    def compute(self, item: PrimaryRollbackRollup) -> float:
        current = item.measured_value()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[PrimaryRollbackRollup]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.compute(item)
        return results


def default_primary_rollback_rollup_engine() -> PrimaryRollbackRollupEngine:
    return PrimaryRollbackRollupEngine(
        steps=[CapPrimaryRollbackRollupAdjuster(cap=39626.0), SegmentPrimaryRollbackRollupAdjuster(factors={"east": 1.04, "central": 1.15, "retail": 1.02}), RoundingPrimaryRollbackRollupAdjuster(step=0.5)],
        trace=[],
        floor=0.1,
        ceiling=7119.4,
    )


@dataclass
class PrimaryRollbackRollupView:
    """How screens and exports show a primary rollback rollup."""

    code_text: str
    title: str
    contact_email: str
    version: str
    segment: str
    status_label: str


def to_primary_rollback_rollup_view(item: PrimaryRollbackRollup) -> PrimaryRollbackRollupView:
    return PrimaryRollbackRollupView(
        code_text=item.code,
        title=item.title,
        contact_email=item.contact_email,
        version=str(item.version),
        segment=item.segment,
        status_label=f"{item.status}".upper(),
    )


def to_primary_rollback_rollup_views(items: list[PrimaryRollbackRollup]) -> list[PrimaryRollbackRollupView]:
    views: list[PrimaryRollbackRollupView] = []
    for item in items:
        views.append(to_primary_rollback_rollup_view(item))
    return views


def sum_primary_rollback_rollup_view(view: PrimaryRollbackRollupView) -> float:
    parsed_version = int(view.version)
    return float(parsed_version)


@dataclass
class PrimaryRollbackRollupReport:
    """Totals of primary rollback rollups by segment."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["segment", "count", "total", "share"])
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


def build_primary_rollback_rollup_report(
    title: str,
    items: list[PrimaryRollbackRollup],
    clock: Clock,
) -> PrimaryRollbackRollupReport:
    groups: dict[str, list[PrimaryRollbackRollup]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[PrimaryRollbackRollup] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.measured_value()), 2)
        counts[key] = len(members)
    return PrimaryRollbackRollupReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class PrimaryRollbackRollupCoordinator:
    """Moves primary rollback rollups through their life cycle and keeps a journal of what it did."""

    store: PrimaryRollbackRollupStore
    validator: PrimaryRollbackRollupValidator
    clock: Clock
    journal: list[str]
    engine: PrimaryRollbackRollupEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def submit(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"primary rollback rollup {code} not found")
        self.validator.require_valid(item)
        item.move_to(PrimaryRollbackRollupStatus.SCHEDULED)
        self.store.save(item)
        self._note(f"{code} is scheduled")

    def finish(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"primary rollback rollup {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(PrimaryRollbackRollupStatus.CANCELLED)
        self.store.save(item)
        self._note(f"{code} is cancelled: {reason}")

    def quote(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"primary rollback rollup {code} not found")
        result = self.engine.compute(item)
        self._note(f"{code} evaluated at {result}")
        return result

    def audit(self, cutoff: int) -> int:
        changed = 0
        for item in self.store.list():
            if item.is_terminal():
                continue
            problems = self.validator.validate(item)
            if len(problems) == 0:
                continue
            self._note(f"{item.code} needs attention: {', '.join(problems)}")
            changed += 1
        return changed


def new_primary_rollback_rollup_coordinator(
    store: PrimaryRollbackRollupStore,
    clock: Clock,
) -> PrimaryRollbackRollupCoordinator:
    return PrimaryRollbackRollupCoordinator(
        store=store,
        validator=default_primary_rollback_rollup_validator(),
        clock=clock,
        journal=[],
        engine=default_primary_rollback_rollup_engine(),
    )


def probe_primary_rollback_rollup() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("primary-rollback-rollup")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 5)
    except ValueError:
        return -1
    calls += used
    return calls


def normalize_primary_rollback_rollup_code(code: str) -> str:
    """Puts a primary rollback rollup code in its canonical PRR- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("PRR-"):
        return clean
    return f"PRR-{clean.replace(' ', '-')}"


def classify_primary_rollback_rollup(score: float) -> str:
    """Names the band a primary rollback rollup score falls in."""
    if score < 46.3:
        return "watch"
    if score < 65.6:
        return "medium"
    return "minimal"


def primary_rollback_rollup_bucket(value: float) -> str:
    lower = round_to(value - 2.5, 5.0)
    return f"{lower}-{lower + 5.0}"

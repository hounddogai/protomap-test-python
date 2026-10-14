"""Strict mapping adjustments: the record, its validation rules, stores, calculation, views, reports, workflow, and
policies.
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
from acme_data.kit.text import normalize


class StrictMappingAdjustmentStatus(StrEnum):
    """Where a strict mapping adjustment is in its life cycle."""

    CREATED = "created"
    VALIDATED = "validated"
    PUBLISHED = "published"
    RETIRED = "retired"


@dataclass
class StrictMappingAdjustment:
    """One strict mapping adjustment, with what the planners need to act on it."""

    code: str
    title: str
    notes: str
    priority: int
    pinned: bool
    contact_email: str
    retries: int
    status: StrictMappingAdjustmentStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case StrictMappingAdjustmentStatus.RETIRED:
                return True
        return False

    def can_move_to(self, next_: StrictMappingAdjustmentStatus) -> bool:
        match self.status:
            case StrictMappingAdjustmentStatus.CREATED:
                return next_ == StrictMappingAdjustmentStatus.VALIDATED or next_ == StrictMappingAdjustmentStatus.PUBLISHED
            case StrictMappingAdjustmentStatus.VALIDATED:
                match next_:
                    case StrictMappingAdjustmentStatus.PUBLISHED:
                        return True
                return False
            case StrictMappingAdjustmentStatus.PUBLISHED:
                return next_ == StrictMappingAdjustmentStatus.RETIRED
        return False

    def move_to(self, next_: StrictMappingAdjustmentStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"strict mapping adjustment {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code}: {self.title}"

    def projected_volume(self) -> float:
        return round(float(self.retries) + float(self.priority), 2)

    def copy(self) -> StrictMappingAdjustment:
        return StrictMappingAdjustment(
            code=self.code,
            title=self.title,
            notes=self.notes,
            priority=self.priority,
            pinned=self.pinned,
            contact_email=self.contact_email,
            retries=self.retries,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.title)


def new_strict_mapping_adjustment(code: str, title: str) -> StrictMappingAdjustment:
    """Starts a strict mapping adjustment in status created."""
    return StrictMappingAdjustment(
        code=code,
        title=title,
        notes="",
        priority=0,
        pinned=False,
        contact_email="",
        retries=0,
        status=StrictMappingAdjustmentStatus.CREATED,
    )


class StrictMappingAdjustmentRule(Protocol):
    """A rule a strict mapping adjustment must pass. Check returns its problems, or none."""

    def check(self, item: StrictMappingAdjustment) -> list[str]: ...


@dataclass
class StrictMappingAdjustmentPinnedGuardRule:
    limit: int

    def check(self, item: StrictMappingAdjustment) -> list[str]:
        if item.pinned and item.priority > self.limit:
            return [f"priority {item.priority} exceeds {self.limit} while pinned"]
        return []


@dataclass
class StrictMappingAdjustmentTitleLengthRule:
    max_length: int

    def check(self, item: StrictMappingAdjustment) -> list[str]:
        size = len(item.title)
        if size > self.max_length:
            return [f"title is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class StrictMappingAdjustmentRequiredContactEmailRule:
    message: str

    def check(self, item: StrictMappingAdjustment) -> list[str]:
        if item.contact_email.strip() == "":
            return [self.message]
        return []


@dataclass
class StrictMappingAdjustmentValidator:
    """Runs every rule of a strict mapping adjustment."""

    rules: list[StrictMappingAdjustmentRule]

    def validate(self, item: StrictMappingAdjustment) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: StrictMappingAdjustment) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[StrictMappingAdjustment]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_strict_mapping_adjustment_validator() -> StrictMappingAdjustmentValidator:
    return StrictMappingAdjustmentValidator(
        rules=[StrictMappingAdjustmentPinnedGuardRule(limit=120), StrictMappingAdjustmentTitleLengthRule(max_length=3600), StrictMappingAdjustmentRequiredContactEmailRule(message="strict mapping adjustment needs a value")],
    )


class StrictMappingAdjustmentStore(Protocol):
    """Keeps strict mapping adjustments by code."""

    def find(self, code: str) -> StrictMappingAdjustment | None: ...

    def save(self, item: StrictMappingAdjustment) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[StrictMappingAdjustment]: ...


@dataclass
class MemoryStrictMappingAdjustmentStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, StrictMappingAdjustment]
    order: list[str]

    def find(self, code: str) -> StrictMappingAdjustment | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: StrictMappingAdjustment) -> None:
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

    def list(self) -> list[StrictMappingAdjustment]:
        out: list[StrictMappingAdjustment] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_strict_mapping_adjustment_store() -> StrictMappingAdjustmentStore:
    return MemoryStrictMappingAdjustmentStore(items={}, order=[])


@dataclass
class CachedStrictMappingAdjustmentStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryStrictMappingAdjustmentStore
    entries: dict[str, StrictMappingAdjustment]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> StrictMappingAdjustment | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> StrictMappingAdjustment | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: StrictMappingAdjustment) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[StrictMappingAdjustment]:
        return self.inner.list()


def new_cached_strict_mapping_adjustment_store(
    inner: MemoryStrictMappingAdjustmentStore,
    ttl: int,
    clock: Clock,
) -> StrictMappingAdjustmentStore:
    return CachedStrictMappingAdjustmentStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class StrictMappingAdjustmentQuery:
    """Selects strict mapping adjustments. Empty fields match all."""

    title: str
    min_priority: int
    statuses: list[str]
    limit: int

    def matches(self, item: StrictMappingAdjustment) -> bool:
        if self.title != "" and normalize(item.title) != normalize(self.title):
            return False
        if item.priority < self.min_priority:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[StrictMappingAdjustment]) -> list[StrictMappingAdjustment]:
        matched: list[StrictMappingAdjustment] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_strict_mapping_adjustments(
    store: StrictMappingAdjustmentStore,
    query: StrictMappingAdjustmentQuery,
) -> list[StrictMappingAdjustment]:
    return query.apply(store.list())


class StrictMappingAdjustmentAdjuster(Protocol):
    """One step of the strict mapping adjustment calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: StrictMappingAdjustment, value: float) -> float: ...


@dataclass
class TieredStrictMappingAdjustmentAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: StrictMappingAdjustment, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class MinimumStrictMappingAdjustmentAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: StrictMappingAdjustment, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class PercentStrictMappingAdjustmentAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: StrictMappingAdjustment, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class RoundingStrictMappingAdjustmentAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: StrictMappingAdjustment, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class FlaggedStrictMappingAdjustmentAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: StrictMappingAdjustment, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class StrictMappingAdjustmentRetriesOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus retries times {self.weight}"

    def adjust(self, item: StrictMappingAdjustment, value: float) -> float:
        return value + float(item.retries) * self.weight


@dataclass
class StrictMappingAdjustmentEngine:
    """Runs the strict mapping adjustment steps in order and keeps a trace of each."""

    steps: list[StrictMappingAdjustmentAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def price(self, item: StrictMappingAdjustment) -> float:
        current = item.projected_volume()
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

    def evaluate_all(self, items: list[StrictMappingAdjustment]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.price(item)
        return results


def default_strict_mapping_adjustment_engine(flags: Registry) -> StrictMappingAdjustmentEngine:
    return StrictMappingAdjustmentEngine(
        steps=[TieredStrictMappingAdjustmentAdjuster(bounds=[1808.0, 3843.0, 5871.0], rates=[0.87, 1.01, 0.81]), MinimumStrictMappingAdjustmentAdjuster(minimum=1.5), PercentStrictMappingAdjustmentAdjuster(percent=-24.8), RoundingStrictMappingAdjustmentAdjuster(step=0.5), FlaggedStrictMappingAdjustmentAdjuster(flags=flags, flag="strict-mapping-adjustment-legacy", percent=-3.2), StrictMappingAdjustmentRetriesOffsetAdjuster(weight=0.93)],
        trace=[],
        floor=0.6,
        ceiling=40866.7,
    )


@dataclass
class StrictMappingAdjustmentView:
    """How screens and exports show a strict mapping adjustment."""

    code: str
    title: str
    notes: str
    priority: str
    pinned: str
    contact_email: str
    retries: str
    status_label: str


def to_strict_mapping_adjustment_view(item: StrictMappingAdjustment) -> StrictMappingAdjustmentView:
    return StrictMappingAdjustmentView(
        code=item.code,
        title=item.title,
        notes=item.notes,
        priority=str(item.priority),
        pinned=f"{item.pinned}",
        contact_email=item.contact_email,
        retries=str(item.retries),
        status_label=f"{item.status}".upper(),
    )


def to_strict_mapping_adjustment_views(items: list[StrictMappingAdjustment]) -> list[StrictMappingAdjustmentView]:
    views: list[StrictMappingAdjustmentView] = []
    for item in items:
        views.append(to_strict_mapping_adjustment_view(item))
    return views


def sum_strict_mapping_adjustment_view(view: StrictMappingAdjustmentView) -> float:
    parsed_priority = int(view.priority)
    parsed_retries = int(view.retries)
    return float(parsed_priority) + float(parsed_retries)


@dataclass
class StrictMappingAdjustmentReport:
    """Totals of strict mapping adjustments by title."""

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


def build_strict_mapping_adjustment_report(
    title: str,
    items: list[StrictMappingAdjustment],
    clock: Clock,
) -> StrictMappingAdjustmentReport:
    groups: dict[str, list[StrictMappingAdjustment]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[StrictMappingAdjustment] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.projected_volume()), 2)
        counts[key] = len(members)
    return StrictMappingAdjustmentReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class StrictMappingAdjustmentDesk:
    """Moves strict mapping adjustments through their life cycle and keeps a journal of what it did."""

    store: StrictMappingAdjustmentStore
    validator: StrictMappingAdjustmentValidator
    clock: Clock
    journal: list[str]
    engine: StrictMappingAdjustmentEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def open(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"strict mapping adjustment {code} not found")
        self.validator.require_valid(item)
        item.move_to(StrictMappingAdjustmentStatus.VALIDATED)
        self.store.save(item)
        self._note(f"{code} is validated")

    def close(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"strict mapping adjustment {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(StrictMappingAdjustmentStatus.RETIRED)
        self.store.save(item)
        self._note(f"{code} is retired: {reason}")

    def estimate(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"strict mapping adjustment {code} not found")
        result = self.engine.price(item)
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


def new_strict_mapping_adjustment_desk(
    store: StrictMappingAdjustmentStore,
    clock: Clock,
    flags: Registry,
) -> StrictMappingAdjustmentDesk:
    return StrictMappingAdjustmentDesk(
        store=store,
        validator=default_strict_mapping_adjustment_validator(),
        clock=clock,
        journal=[],
        engine=default_strict_mapping_adjustment_engine(flags),
    )


def normalize_strict_mapping_adjustment_code(code: str) -> str:
    """Puts a strict mapping adjustment code in its canonical SMA- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("SMA-"):
        return clean
    return f"SMA-{clean.replace(' ', '-')}"


def merge_strict_mapping_adjustment_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)

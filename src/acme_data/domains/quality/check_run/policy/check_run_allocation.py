"""Check run allocations: the record, its validation rules, stores, calculation, reports, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take, unique_strings
from acme_data.kit.numbers import percent
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class CheckRunAllocationStatus(StrEnum):
    """Where a check run allocation is in its life cycle."""

    NEW = "new"
    QUEUED = "queued"
    RUNNING = "running"
    DONE = "done"
    FAILED = "failed"


@dataclass
class CheckRunAllocation:
    """One check run allocation, with what the planners need to act on it."""

    code: str
    name: str
    pinned: bool
    model_id: str
    locale: str
    threshold: float
    duration_minutes: int
    status: CheckRunAllocationStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case CheckRunAllocationStatus.FAILED:
                return True
        return False

    def can_move_to(self, next_: CheckRunAllocationStatus) -> bool:
        match self.status:
            case CheckRunAllocationStatus.NEW:
                match next_:
                    case CheckRunAllocationStatus.DONE | CheckRunAllocationStatus.FAILED:
                        return True
                return False
            case CheckRunAllocationStatus.QUEUED:
                return next_ == CheckRunAllocationStatus.RUNNING or next_ == CheckRunAllocationStatus.FAILED
            case CheckRunAllocationStatus.RUNNING:
                return next_ == CheckRunAllocationStatus.DONE or next_ == CheckRunAllocationStatus.FAILED
            case CheckRunAllocationStatus.DONE:
                return next_ == CheckRunAllocationStatus.FAILED
        return False

    def move_to(self, next_: CheckRunAllocationStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"check run allocation {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code} / {self.name}"

    def weighted_value(self) -> float:
        return round(float(self.duration_minutes) + self.threshold, 2)

    def copy(self) -> CheckRunAllocation:
        return CheckRunAllocation(
            code=self.code,
            name=self.name,
            pinned=self.pinned,
            model_id=self.model_id,
            locale=self.locale,
            threshold=self.threshold,
            duration_minutes=self.duration_minutes,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.locale)


def new_check_run_allocation(code: str, name: str) -> CheckRunAllocation:
    """Starts a check run allocation in status new."""
    return CheckRunAllocation(
        code=code,
        name=name,
        pinned=False,
        model_id="",
        locale="",
        threshold=0.0,
        duration_minutes=0,
        status=CheckRunAllocationStatus.NEW,
    )


class CheckRunAllocationRule(Protocol):
    """A rule a check run allocation must pass. Check returns its problems, or none."""

    def check(self, item: CheckRunAllocation) -> list[str]: ...


@dataclass
class CheckRunAllocationAllowedNameRule:
    allowed: list[str]

    def check(self, item: CheckRunAllocation) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.name) in self.allowed:
            return [f"name {item.name} is duplicated"]
        return []


@dataclass
class CheckRunAllocationLocaleLengthRule:
    max_length: int

    def check(self, item: CheckRunAllocation) -> list[str]:
        size = len(item.locale)
        if size > self.max_length:
            return [f"locale is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class CheckRunAllocationRequiredLocaleRule:
    message: str

    def check(self, item: CheckRunAllocation) -> list[str]:
        if item.locale.strip() == "":
            return [self.message]
        return []


@dataclass
class CheckRunAllocationRequiredNameRule:
    message: str

    def check(self, item: CheckRunAllocation) -> list[str]:
        if item.name.strip() == "":
            return [self.message]
        return []


@dataclass
class CheckRunAllocationPinnedGuardRule:
    limit: float

    def check(self, item: CheckRunAllocation) -> list[str]:
        if item.pinned and item.threshold > self.limit:
            return [f"threshold {item.threshold} exceeds {self.limit} while pinned"]
        return []


@dataclass
class CheckRunAllocationRequiredCodeRule:
    message: str

    def check(self, item: CheckRunAllocation) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class CheckRunAllocationValidator:
    """Runs every rule of a check run allocation."""

    rules: list[CheckRunAllocationRule]

    def validate(self, item: CheckRunAllocation) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: CheckRunAllocation) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[CheckRunAllocation]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_check_run_allocation_validator() -> CheckRunAllocationValidator:
    return CheckRunAllocationValidator(
        rules=[CheckRunAllocationAllowedNameRule(allowed=[]), CheckRunAllocationLocaleLengthRule(max_length=16), CheckRunAllocationRequiredLocaleRule(message="check run allocation needs an entry"), CheckRunAllocationRequiredNameRule(message="check run allocation needs an entry"), CheckRunAllocationPinnedGuardRule(limit=6.6), CheckRunAllocationRequiredCodeRule(message="check run allocation needs an entry")],
    )


class CheckRunAllocationStore(Protocol):
    """Keeps check run allocations by code."""

    def find(self, code: str) -> CheckRunAllocation | None: ...

    def save(self, item: CheckRunAllocation) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[CheckRunAllocation]: ...


@dataclass
class MemoryCheckRunAllocationStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, CheckRunAllocation]
    order: list[str]

    def find(self, code: str) -> CheckRunAllocation | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: CheckRunAllocation) -> None:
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

    def list(self) -> list[CheckRunAllocation]:
        out: list[CheckRunAllocation] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_check_run_allocation_store() -> CheckRunAllocationStore:
    return MemoryCheckRunAllocationStore(items={}, order=[])


@dataclass
class CachedCheckRunAllocationStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryCheckRunAllocationStore
    entries: dict[str, CheckRunAllocation]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> CheckRunAllocation | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> CheckRunAllocation | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: CheckRunAllocation) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[CheckRunAllocation]:
        return self.inner.list()


def new_cached_check_run_allocation_store(
    inner: MemoryCheckRunAllocationStore,
    ttl: int,
    clock: Clock,
) -> CheckRunAllocationStore:
    return CachedCheckRunAllocationStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class CheckRunAllocationQuery:
    """Selects check run allocations. Empty fields match all."""

    locale: str
    min_duration_minutes: int
    statuses: list[str]
    limit: int

    def matches(self, item: CheckRunAllocation) -> bool:
        if self.locale != "" and normalize(item.locale) != normalize(self.locale):
            return False
        if item.duration_minutes < self.min_duration_minutes:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[CheckRunAllocation]) -> list[CheckRunAllocation]:
        matched: list[CheckRunAllocation] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_check_run_allocations(
    store: CheckRunAllocationStore,
    query: CheckRunAllocationQuery,
) -> list[CheckRunAllocation]:
    return query.apply(store.list())


class CheckRunAllocationFactor(Protocol):
    """One step of the check run allocation calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: CheckRunAllocation, value: float) -> float: ...


@dataclass
class CapCheckRunAllocationAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: CheckRunAllocation, value: float) -> float:
        return min(value, self.cap)


@dataclass
class CheckRunAllocationDurationMinutesOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus duration minutes times {self.weight}"

    def adjust(self, item: CheckRunAllocation, value: float) -> float:
        return value + float(item.duration_minutes) * self.weight


@dataclass
class LocaleCheckRunAllocationAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by locale"

    def adjust(self, item: CheckRunAllocation, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class CheckRunAllocationEngine:
    """Runs the check run allocation steps in order and keeps a trace of each."""

    steps: list[CheckRunAllocationFactor]
    trace: list[str]
    floor: float
    ceiling: float

    def run(self, item: CheckRunAllocation) -> float:
        current = item.weighted_value()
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

    def evaluate_all(self, items: list[CheckRunAllocation]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.run(item)
        return results


def default_check_run_allocation_engine() -> CheckRunAllocationEngine:
    return CheckRunAllocationEngine(
        steps=[CapCheckRunAllocationAdjuster(cap=39804.0), CheckRunAllocationDurationMinutesOffsetAdjuster(weight=1.23), LocaleCheckRunAllocationAdjuster(factors={"south": 1.2, "central": 1.08, "west": 1.3})],
        trace=[],
        floor=1.5,
        ceiling=40915.2,
    )


@dataclass
class CheckRunAllocationReport:
    """Totals of check run allocations by locale."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["locale", "count", "total", "share"])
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


def build_check_run_allocation_report(
    title: str,
    items: list[CheckRunAllocation],
    clock: Clock,
) -> CheckRunAllocationReport:
    groups: dict[str, list[CheckRunAllocation]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[CheckRunAllocation] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.weighted_value()), 2)
        counts[key] = len(members)
    return CheckRunAllocationReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def merge_check_run_allocation_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def check_run_allocation_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    # No grace period.
    return span // 3600

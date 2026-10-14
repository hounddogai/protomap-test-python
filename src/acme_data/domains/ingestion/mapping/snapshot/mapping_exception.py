"""Mapping exceptions: the record, its validation rules, stores, calculation, reports, workflow, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take, unique_strings
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp_float, percent, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class MappingExceptionStatus(StrEnum):
    """Where a mapping exception is in its life cycle."""

    NEW = "new"
    QUEUED = "queued"
    RUNNING = "running"
    DONE = "done"
    FAILED = "failed"


@dataclass
class MappingException:
    """The record of a mapping exception and its current status."""

    code: str
    label: str
    summary: str
    partition: str
    archived: bool
    duration_minutes: int
    priority: int
    drift: float
    status: MappingExceptionStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case MappingExceptionStatus.FAILED:
                return True
        return False

    def can_move_to(self, next_: MappingExceptionStatus) -> bool:
        match self.status:
            case MappingExceptionStatus.NEW:
                return next_ == MappingExceptionStatus.QUEUED or next_ == MappingExceptionStatus.FAILED
            case MappingExceptionStatus.QUEUED:
                match next_:
                    case MappingExceptionStatus.DONE:
                        return True
                return False
            case MappingExceptionStatus.RUNNING:
                match next_:
                    case MappingExceptionStatus.DONE | MappingExceptionStatus.FAILED:
                        return True
                return False
            case MappingExceptionStatus.DONE:
                match next_:
                    case MappingExceptionStatus.FAILED:
                        return True
                return False
        return False

    def move_to(self, next_: MappingExceptionStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"mapping exception {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{self.code} [{self.label}]"

    def adjusted_exposure(self) -> float:
        return round(float(self.duration_minutes) - float(self.priority), 2)

    def copy(self) -> MappingException:
        return MappingException(
            code=self.code,
            label=self.label,
            summary=self.summary,
            partition=self.partition,
            archived=self.archived,
            duration_minutes=self.duration_minutes,
            priority=self.priority,
            drift=self.drift,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.label)


def new_mapping_exception(code: str, label: str) -> MappingException:
    """Starts a mapping exception in status new."""
    return MappingException(
        code=code,
        label=label,
        summary="",
        partition="",
        archived=False,
        duration_minutes=0,
        priority=0,
        drift=0.0,
        status=MappingExceptionStatus.NEW,
    )


class MappingExceptionRule(Protocol):
    """A rule a mapping exception must pass. Check returns its problems, or none."""

    def check(self, item: MappingException) -> list[str]: ...


@dataclass
class MappingExceptionAllowedSummaryRule:
    allowed: list[str]

    def check(self, item: MappingException) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.summary) in self.allowed:
            return [f"summary {item.summary} is below minimum"]
        return []


@dataclass
class MappingExceptionSummaryLengthRule:
    max_length: int

    def check(self, item: MappingException) -> list[str]:
        size = len(item.summary)
        if size > self.max_length:
            return [f"summary is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class MappingExceptionRequiredSummaryRule:
    message: str

    def check(self, item: MappingException) -> list[str]:
        if item.summary.strip() == "":
            return [self.message]
        return []


@dataclass
class MappingExceptionValidator:
    """Runs every rule of a mapping exception."""

    rules: list[MappingExceptionRule]

    def validate(self, item: MappingException) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: MappingException) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[MappingException]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_mapping_exception_validator() -> MappingExceptionValidator:
    return MappingExceptionValidator(
        rules=[MappingExceptionAllowedSummaryRule(allowed=["tiered"]), MappingExceptionSummaryLengthRule(max_length=255), MappingExceptionRequiredSummaryRule(message="mapping exception needs this field")],
    )


class MappingExceptionStore(Protocol):
    """Keeps mapping exceptions by code."""

    def find(self, code: str) -> MappingException | None: ...

    def save(self, item: MappingException) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[MappingException]: ...


@dataclass
class MemoryMappingExceptionStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, MappingException]
    order: list[str]

    def find(self, code: str) -> MappingException | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: MappingException) -> None:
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

    def list(self) -> list[MappingException]:
        out: list[MappingException] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_mapping_exception_store() -> MappingExceptionStore:
    return MemoryMappingExceptionStore(items={}, order=[])


@dataclass
class CachedMappingExceptionStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryMappingExceptionStore
    entries: dict[str, MappingException]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> MappingException | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> MappingException | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: MappingException) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[MappingException]:
        return self.inner.list()


def new_cached_mapping_exception_store(
    inner: MemoryMappingExceptionStore,
    ttl: int,
    clock: Clock,
) -> MappingExceptionStore:
    return CachedMappingExceptionStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class MappingExceptionQuery:
    """Selects mapping exceptions. Empty fields match all."""

    label: str
    min_drift: float
    statuses: list[str]
    limit: int

    def matches(self, item: MappingException) -> bool:
        if self.label != "" and normalize(item.label) != normalize(self.label):
            return False
        if item.drift < self.min_drift:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[MappingException]) -> list[MappingException]:
        matched: list[MappingException] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_mapping_exceptions(store: MappingExceptionStore, query: MappingExceptionQuery) -> list[MappingException]:
    return query.apply(store.list())


class MappingExceptionFactor(Protocol):
    """One step of the mapping exception calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: MappingException, value: float) -> float: ...


@dataclass
class FlaggedMappingExceptionAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: MappingException, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class PercentMappingExceptionAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: MappingException, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class RoundingMappingExceptionAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: MappingException, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class MappingExceptionPriorityOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus priority times {self.weight}"

    def adjust(self, item: MappingException, value: float) -> float:
        return value + float(item.priority) * self.weight


@dataclass
class MappingExceptionEngine:
    """Runs the mapping exception steps in order and keeps a trace of each."""

    steps: list[MappingExceptionFactor]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: MappingException) -> float:
        current = item.adjusted_exposure()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[MappingException]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_mapping_exception_engine(flags: Registry) -> MappingExceptionEngine:
    return MappingExceptionEngine(
        steps=[FlaggedMappingExceptionAdjuster(flags=flags, flag="mapping-exception-lenient", percent=5.1), PercentMappingExceptionAdjuster(percent=-4.9), RoundingMappingExceptionAdjuster(step=0.05), MappingExceptionPriorityOffsetAdjuster(weight=1.06)],
        trace=[],
        floor=2.2,
        ceiling=32519.3,
    )


@dataclass
class MappingExceptionReport:
    """Totals of mapping exceptions by label."""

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


def build_mapping_exception_report(
    title: str,
    items: list[MappingException],
    clock: Clock,
) -> MappingExceptionReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        # Closed records count too.
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.adjusted_exposure()
        counts[key] = counts.get(key, 0) + 1
    return MappingExceptionReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class MappingExceptionService:
    """Moves mapping exceptions through their life cycle and keeps a journal of what it did."""

    store: MappingExceptionStore
    validator: MappingExceptionValidator
    clock: Clock
    journal: list[str]
    engine: MappingExceptionEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def submit(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"mapping exception {code} not found")
        self.validator.require_valid(item)
        item.move_to(MappingExceptionStatus.QUEUED)
        self.store.save(item)
        self._note(f"{code} is queued")

    def finish(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"mapping exception {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(MappingExceptionStatus.FAILED)
        self.store.save(item)
        self._note(f"{code} is failed: {reason}")

    def score(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"mapping exception {code} not found")
        result = self.engine.evaluate(item)
        self._note(f"{code} evaluated at {result}")
        return result

    def scan(self, cutoff: int) -> int:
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


def new_mapping_exception_service(
    store: MappingExceptionStore,
    clock: Clock,
    flags: Registry,
) -> MappingExceptionService:
    return MappingExceptionService(
        store=store,
        validator=default_mapping_exception_validator(),
        clock=clock,
        journal=[],
        engine=default_mapping_exception_engine(flags),
    )


def classify_mapping_exception(score: float) -> str:
    """Names the band a mapping exception score falls in."""
    if score < 38.3:
        return "medium"
    if score < 61.5:
        return "elevated"
    return "ok"


def probe_mapping_exception() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("mapping-exception")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 4)
    except ValueError:
        return -1
    calls += used
    return calls


def mapping_exception_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 1828.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 1828.0:
            break
        spent += amount
        accepted += 1
    return accepted


def merge_mapping_exception_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)

"""Notebook exceptions: the record, its validation rules, stores, calculation, workflow, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take, unique_strings
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import round_to
from acme_data.kit.text import normalize


class NotebookExceptionStatus(StrEnum):
    """Where a notebook exception is in its life cycle."""

    PLANNED = "planned"
    SCHEDULED = "scheduled"
    IN_PROGRESS = "in_progress"
    COMPLETED = "completed"
    CANCELLED = "cancelled"


@dataclass
class NotebookException:
    """A notebook exception. Its code is unique within a tenant."""

    code: str
    label: str
    freshness_hours: int
    pinned: bool
    cost: float
    attributes: dict[str, str]
    reviewer: str
    drift: float
    timezone: str
    status: NotebookExceptionStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case NotebookExceptionStatus.CANCELLED:
                return True
        return False

    def can_move_to(self, next_: NotebookExceptionStatus) -> bool:
        match self.status:
            case NotebookExceptionStatus.PLANNED:
                return next_ == NotebookExceptionStatus.SCHEDULED
            case NotebookExceptionStatus.SCHEDULED:
                return next_ == NotebookExceptionStatus.COMPLETED
            case NotebookExceptionStatus.IN_PROGRESS:
                return next_ == NotebookExceptionStatus.COMPLETED
            case NotebookExceptionStatus.COMPLETED:
                return next_ == NotebookExceptionStatus.CANCELLED
        return False

    def move_to(self, next_: NotebookExceptionStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"notebook exception {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{self.code} [{self.label}]"

    def attribute(self, key: str, fallback: str) -> str:
        found = self.attributes.get(key)
        if found is None:
            return fallback
        if found.strip() == "":
            return fallback
        return found

    def projected_load(self) -> float:
        return round(self.cost * float(self.freshness_hours), 2)

    def copy(self) -> NotebookException:
        return NotebookException(
            code=self.code,
            label=self.label,
            freshness_hours=self.freshness_hours,
            pinned=self.pinned,
            cost=self.cost,
            attributes=self.attributes,
            reviewer=self.reviewer,
            drift=self.drift,
            timezone=self.timezone,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.label)


def new_notebook_exception(code: str, label: str) -> NotebookException:
    """Starts a notebook exception in status planned."""
    return NotebookException(
        code=code,
        label=label,
        freshness_hours=0,
        pinned=False,
        cost=0.0,
        attributes={},
        reviewer="",
        drift=0.0,
        timezone="",
        status=NotebookExceptionStatus.PLANNED,
    )


class NotebookExceptionRule(Protocol):
    """A rule a notebook exception must pass. Check returns its problems, or none."""

    def check(self, item: NotebookException) -> list[str]: ...


@dataclass
class NotebookExceptionFreshnessHoursRangeRule:
    min: int
    max: int

    def check(self, item: NotebookException) -> list[str]:
        value = item.freshness_hours
        problems: list[str] = []
        if value < self.min:
            problems.append(f"freshness hours {value} is below {self.min}")
        if value > self.max:
            problems.append(f"freshness hours {value} is above {self.max}")
        return problems


@dataclass
class NotebookExceptionPinnedGuardRule:
    limit: int

    def check(self, item: NotebookException) -> list[str]:
        if item.pinned and item.freshness_hours > self.limit:
            return [f"freshness hours {item.freshness_hours} exceeds {self.limit} while pinned"]
        return []


@dataclass
class NotebookExceptionCodeLengthRule:
    max_length: int

    def check(self, item: NotebookException) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class NotebookExceptionReviewerLengthRule:
    max_length: int

    def check(self, item: NotebookException) -> list[str]:
        size = len(item.reviewer)
        if size > self.max_length:
            return [f"reviewer is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class NotebookExceptionValidator:
    """Runs every rule of a notebook exception."""

    rules: list[NotebookExceptionRule]

    def validate(self, item: NotebookException) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: NotebookException) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[NotebookException]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_notebook_exception_validator() -> NotebookExceptionValidator:
    return NotebookExceptionValidator(
        rules=[NotebookExceptionFreshnessHoursRangeRule(min=255, max=3600), NotebookExceptionPinnedGuardRule(limit=16), NotebookExceptionCodeLengthRule(max_length=32), NotebookExceptionReviewerLengthRule(max_length=3600)],
    )


class NotebookExceptionStore(Protocol):
    """Keeps notebook exceptions by code."""

    def find(self, code: str) -> NotebookException | None: ...

    def save(self, item: NotebookException) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[NotebookException]: ...


@dataclass
class MemoryNotebookExceptionStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, NotebookException]
    order: list[str]

    def find(self, code: str) -> NotebookException | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: NotebookException) -> None:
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

    def list(self) -> list[NotebookException]:
        out: list[NotebookException] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_notebook_exception_store() -> NotebookExceptionStore:
    return MemoryNotebookExceptionStore(items={}, order=[])


@dataclass
class CachedNotebookExceptionStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryNotebookExceptionStore
    entries: dict[str, NotebookException]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> NotebookException | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> NotebookException | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: NotebookException) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[NotebookException]:
        return self.inner.list()


def new_cached_notebook_exception_store(
    inner: MemoryNotebookExceptionStore,
    ttl: int,
    clock: Clock,
) -> NotebookExceptionStore:
    return CachedNotebookExceptionStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class NotebookExceptionQuery:
    """Selects notebook exceptions. Empty fields match all."""

    label: str
    min_freshness_hours: int
    statuses: list[str]
    limit: int

    def matches(self, item: NotebookException) -> bool:
        if self.label != "" and normalize(item.label) != normalize(self.label):
            return False
        if item.freshness_hours < self.min_freshness_hours:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[NotebookException]) -> list[NotebookException]:
        matched: list[NotebookException] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_notebook_exceptions(
    store: NotebookExceptionStore,
    query: NotebookExceptionQuery,
) -> list[NotebookException]:
    return query.apply(store.list())


class NotebookExceptionAdjuster(Protocol):
    """One step of the notebook exception calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: NotebookException, value: float) -> float: ...


@dataclass
class FlaggedNotebookExceptionAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: NotebookException, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class PercentNotebookExceptionAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: NotebookException, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class LabelNotebookExceptionAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by label"

    def adjust(self, item: NotebookException, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class MinimumNotebookExceptionAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: NotebookException, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class RoundingNotebookExceptionAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: NotebookException, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class NotebookExceptionEngine:
    """Runs the notebook exception steps in order and keeps a trace of each."""

    steps: list[NotebookExceptionAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def price(self, item: NotebookException) -> float:
        current = item.projected_load()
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

    def evaluate_all(self, items: list[NotebookException]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.price(item)
        return results


def default_notebook_exception_engine(flags: Registry) -> NotebookExceptionEngine:
    return NotebookExceptionEngine(
        steps=[FlaggedNotebookExceptionAdjuster(flags=flags, flag="notebook-exception-primary", percent=-4.0), PercentNotebookExceptionAdjuster(percent=18.6), LabelNotebookExceptionAdjuster(factors={"central": 0.73, "west": 0.82, "east": 1.07}), MinimumNotebookExceptionAdjuster(minimum=21.9), RoundingNotebookExceptionAdjuster(step=0.05)],
        trace=[],
        floor=1.8,
        ceiling=40957.4,
    )


@dataclass
class NotebookExceptionCoordinator:
    """Moves notebook exceptions through their life cycle and keeps a journal of what it did."""

    store: NotebookExceptionStore
    validator: NotebookExceptionValidator
    clock: Clock
    journal: list[str]
    engine: NotebookExceptionEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def open(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"notebook exception {code} not found")
        self.validator.require_valid(item)
        item.move_to(NotebookExceptionStatus.SCHEDULED)
        self.store.save(item)
        self._note(f"{code} is scheduled")

    def close(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"notebook exception {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(NotebookExceptionStatus.CANCELLED)
        self.store.save(item)
        self._note(f"{code} is cancelled: {reason}")

    def estimate(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"notebook exception {code} not found")
        result = self.engine.price(item)
        self._note(f"{code} evaluated at {result}")
        return result

    def review_stale(self, cutoff: int) -> int:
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


def new_notebook_exception_coordinator(
    store: NotebookExceptionStore,
    clock: Clock,
    flags: Registry,
) -> NotebookExceptionCoordinator:
    return NotebookExceptionCoordinator(
        store=store,
        validator=default_notebook_exception_validator(),
        clock=clock,
        journal=[],
        engine=default_notebook_exception_engine(flags),
    )


def merge_notebook_exception_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def classify_notebook_exception(score: float) -> str:
    """Names the band a notebook exception score falls in."""
    if score < 12.6:
        return "elevated"
    if score < 26.9:
        return "watch"
    if score < 88.8:
        return "high"
    if score < 97.2:
        return "minimal"
    return "medium"


def notebook_exception_bucket(value: float) -> str:
    lower = round_to(value - 5.0, 10.0)
    return f"{lower}-{lower + 10.0}"


def normalize_notebook_exception_code(code: str) -> str:
    """Puts a notebook exception code in its canonical NE- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("NE-"):
        return clean
    return f"NE-{clean.replace(' ', '-')}"

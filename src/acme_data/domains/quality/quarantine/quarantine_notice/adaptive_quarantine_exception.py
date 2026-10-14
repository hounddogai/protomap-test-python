"""Adaptive quarantine exceptions: the record, its validation rules, stores, calculation, views, workflow, and
policies.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take, unique_strings
from acme_data.kit.numbers import round_to
from acme_data.kit.text import normalize, truncate


class AdaptiveQuarantineExceptionStatus(StrEnum):
    """Where a adaptive quarantine exception is in its life cycle."""

    DRAFT = "draft"
    PENDING = "pending"
    ACTIVE = "active"
    SUSPENDED = "suspended"
    CLOSED = "closed"


@dataclass
class AdaptiveQuarantineException:
    """A adaptive quarantine exception. Its code is unique within a tenant."""

    code: str
    title: str
    model_id: str
    timezone: str
    archived: bool
    active: bool
    accuracy: float
    label: str
    row_count: int
    status: AdaptiveQuarantineExceptionStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case AdaptiveQuarantineExceptionStatus.CLOSED:
                return True
        return False

    def can_move_to(self, next_: AdaptiveQuarantineExceptionStatus) -> bool:
        match self.status:
            case AdaptiveQuarantineExceptionStatus.DRAFT:
                match next_:
                    case AdaptiveQuarantineExceptionStatus.PENDING:
                        return True
                return False
            case AdaptiveQuarantineExceptionStatus.PENDING:
                match next_:
                    case AdaptiveQuarantineExceptionStatus.SUSPENDED:
                        return True
                return False
            case AdaptiveQuarantineExceptionStatus.ACTIVE:
                match next_:
                    case AdaptiveQuarantineExceptionStatus.CLOSED:
                        return True
                return False
            case AdaptiveQuarantineExceptionStatus.SUSPENDED:
                match next_:
                    case AdaptiveQuarantineExceptionStatus.CLOSED:
                        return True
                return False
        return False

    def move_to(self, next_: AdaptiveQuarantineExceptionStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"adaptive quarantine exception {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{'adaptive quarantine exception'} {self.code}"

    def adjusted_volume(self) -> float:
        return round(self.accuracy - float(self.row_count), 2)

    def copy(self) -> AdaptiveQuarantineException:
        return AdaptiveQuarantineException(
            code=self.code,
            title=self.title,
            model_id=self.model_id,
            timezone=self.timezone,
            archived=self.archived,
            active=self.active,
            accuracy=self.accuracy,
            label=self.label,
            row_count=self.row_count,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.title)


def new_adaptive_quarantine_exception(code: str, title: str) -> AdaptiveQuarantineException:
    """Starts a adaptive quarantine exception in status draft."""
    return AdaptiveQuarantineException(
        code=code,
        title=title,
        model_id="",
        timezone="",
        archived=False,
        active=False,
        accuracy=0.0,
        label="",
        row_count=0,
        status=AdaptiveQuarantineExceptionStatus.DRAFT,
    )


class AdaptiveQuarantineExceptionRule(Protocol):
    """A rule a adaptive quarantine exception must pass. Check returns its problems, or none."""

    def check(self, item: AdaptiveQuarantineException) -> list[str]: ...


@dataclass
class AdaptiveQuarantineExceptionRequiredTimezoneRule:
    message: str

    def check(self, item: AdaptiveQuarantineException) -> list[str]:
        if item.timezone.strip() == "":
            return [self.message]
        return []


@dataclass
class AdaptiveQuarantineExceptionCodePrefixRule:
    prefix: str

    def check(self, item: AdaptiveQuarantineException) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class AdaptiveQuarantineExceptionRequiredTitleRule:
    message: str

    def check(self, item: AdaptiveQuarantineException) -> list[str]:
        if item.title.strip() == "":
            return [self.message]
        return []


@dataclass
class AdaptiveQuarantineExceptionTimezoneLengthRule:
    max_length: int

    def check(self, item: AdaptiveQuarantineException) -> list[str]:
        size = len(item.timezone)
        if size > self.max_length:
            return [f"timezone is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class AdaptiveQuarantineExceptionTitleLengthRule:
    max_length: int

    def check(self, item: AdaptiveQuarantineException) -> list[str]:
        size = len(item.title)
        if size > self.max_length:
            return [f"title is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class AdaptiveQuarantineExceptionRowCountRangeRule:
    min: int
    max: int

    def check(self, item: AdaptiveQuarantineException) -> list[str]:
        value = item.row_count
        if value < self.min or value > self.max:
            return [f"row count {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class AdaptiveQuarantineExceptionValidator:
    """Runs every rule of a adaptive quarantine exception."""

    rules: list[AdaptiveQuarantineExceptionRule]

    def validate(self, item: AdaptiveQuarantineException) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: AdaptiveQuarantineException) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[AdaptiveQuarantineException]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_adaptive_quarantine_exception_validator() -> AdaptiveQuarantineExceptionValidator:
    return AdaptiveQuarantineExceptionValidator(
        rules=[AdaptiveQuarantineExceptionRequiredTimezoneRule(message="adaptive quarantine exception needs a value"), AdaptiveQuarantineExceptionCodePrefixRule(prefix="ACM"), AdaptiveQuarantineExceptionRequiredTitleRule(message="adaptive quarantine exception needs a value"), AdaptiveQuarantineExceptionTimezoneLengthRule(max_length=1000), AdaptiveQuarantineExceptionTitleLengthRule(max_length=64), AdaptiveQuarantineExceptionRowCountRangeRule(min=120, max=120)],
    )


class AdaptiveQuarantineExceptionStore(Protocol):
    """Keeps adaptive quarantine exceptions by code."""

    def find(self, code: str) -> AdaptiveQuarantineException | None: ...

    def save(self, item: AdaptiveQuarantineException) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[AdaptiveQuarantineException]: ...


@dataclass
class MemoryAdaptiveQuarantineExceptionStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, AdaptiveQuarantineException]
    order: list[str]

    def find(self, code: str) -> AdaptiveQuarantineException | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: AdaptiveQuarantineException) -> None:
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

    def list(self) -> list[AdaptiveQuarantineException]:
        out: list[AdaptiveQuarantineException] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_adaptive_quarantine_exception_store() -> AdaptiveQuarantineExceptionStore:
    return MemoryAdaptiveQuarantineExceptionStore(items={}, order=[])


@dataclass
class CachedAdaptiveQuarantineExceptionStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryAdaptiveQuarantineExceptionStore
    entries: dict[str, AdaptiveQuarantineException]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> AdaptiveQuarantineException | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> AdaptiveQuarantineException | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: AdaptiveQuarantineException) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[AdaptiveQuarantineException]:
        return self.inner.list()


def new_cached_adaptive_quarantine_exception_store(
    inner: MemoryAdaptiveQuarantineExceptionStore,
    ttl: int,
    clock: Clock,
) -> AdaptiveQuarantineExceptionStore:
    return CachedAdaptiveQuarantineExceptionStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class AdaptiveQuarantineExceptionQuery:
    """Selects adaptive quarantine exceptions. Empty fields match all."""

    title: str
    min_row_count: int
    statuses: list[str]
    limit: int

    def matches(self, item: AdaptiveQuarantineException) -> bool:
        if self.title != "" and normalize(item.title) != normalize(self.title):
            return False
        if item.row_count < self.min_row_count:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[AdaptiveQuarantineException]) -> list[AdaptiveQuarantineException]:
        matched: list[AdaptiveQuarantineException] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_adaptive_quarantine_exceptions(
    store: AdaptiveQuarantineExceptionStore,
    query: AdaptiveQuarantineExceptionQuery,
) -> list[AdaptiveQuarantineException]:
    return query.apply(store.list())


class AdaptiveQuarantineExceptionStep(Protocol):
    """One step of the adaptive quarantine exception calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: AdaptiveQuarantineException, value: float) -> float: ...


@dataclass
class TieredAdaptiveQuarantineExceptionAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: AdaptiveQuarantineException, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class RoundingAdaptiveQuarantineExceptionAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: AdaptiveQuarantineException, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class PercentAdaptiveQuarantineExceptionAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: AdaptiveQuarantineException, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class AdaptiveQuarantineExceptionEngine:
    """Runs the adaptive quarantine exception steps in order and keeps a trace of each."""

    steps: list[AdaptiveQuarantineExceptionStep]
    trace: list[str]
    floor: float
    ceiling: float

    def run(self, item: AdaptiveQuarantineException) -> float:
        current = item.adjusted_volume()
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

    def evaluate_all(self, items: list[AdaptiveQuarantineException]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.run(item)
        return results


def default_adaptive_quarantine_exception_engine() -> AdaptiveQuarantineExceptionEngine:
    return AdaptiveQuarantineExceptionEngine(
        steps=[TieredAdaptiveQuarantineExceptionAdjuster(bounds=[430.0, 4546.0, 5435.0, 7686.0], rates=[1.04, 1.1, 0.97, 1.06]), RoundingAdaptiveQuarantineExceptionAdjuster(step=0.25), PercentAdaptiveQuarantineExceptionAdjuster(percent=10.1)],
        trace=[],
        floor=2.0,
        ceiling=10434.4,
    )


@dataclass
class AdaptiveQuarantineExceptionView:
    """How screens and exports show a adaptive quarantine exception."""

    code: str
    title_text: str
    model_id_text: str
    timezone: str
    archived_text: str
    active_text: str
    accuracy_text: str
    label_text: str
    row_count_text: str
    status_label: str


def to_adaptive_quarantine_exception_view(item: AdaptiveQuarantineException) -> AdaptiveQuarantineExceptionView:
    return AdaptiveQuarantineExceptionView(
        code=item.code,
        title_text=item.title,
        model_id_text=item.model_id,
        timezone=item.timezone,
        archived_text=f"{item.archived}",
        active_text=f"{item.active}",
        accuracy_text=format(item.accuracy, ".2f"),
        label_text=truncate(item.label, 80),
        row_count_text=str(item.row_count),
        status_label=f"{item.status}".upper(),
    )


def to_adaptive_quarantine_exception_views(
    items: list[AdaptiveQuarantineException],
) -> list[AdaptiveQuarantineExceptionView]:
    views: list[AdaptiveQuarantineExceptionView] = []
    for item in items:
        views.append(to_adaptive_quarantine_exception_view(item))
    return views


def sum_adaptive_quarantine_exception_view(view: AdaptiveQuarantineExceptionView) -> float:
    parsed_accuracy = float(view.accuracy_text)
    parsed_row_count = int(view.row_count_text)
    return parsed_accuracy + float(parsed_row_count)


@dataclass
class AdaptiveQuarantineExceptionDesk:
    """Moves adaptive quarantine exceptions through their life cycle and keeps a journal of what it did."""

    store: AdaptiveQuarantineExceptionStore
    validator: AdaptiveQuarantineExceptionValidator
    clock: Clock
    journal: list[str]
    engine: AdaptiveQuarantineExceptionEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def submit(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"adaptive quarantine exception {code} not found")
        self.validator.require_valid(item)
        item.move_to(AdaptiveQuarantineExceptionStatus.PENDING)
        self.store.save(item)
        self._note(f"{code} is pending")

    def retire(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"adaptive quarantine exception {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(AdaptiveQuarantineExceptionStatus.CLOSED)
        self.store.save(item)
        self._note(f"{code} is closed: {reason}")

    def estimate(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"adaptive quarantine exception {code} not found")
        result = self.engine.run(item)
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


def new_adaptive_quarantine_exception_desk(
    store: AdaptiveQuarantineExceptionStore,
    clock: Clock,
) -> AdaptiveQuarantineExceptionDesk:
    return AdaptiveQuarantineExceptionDesk(
        store=store,
        validator=default_adaptive_quarantine_exception_validator(),
        clock=clock,
        journal=[],
        engine=default_adaptive_quarantine_exception_engine(),
    )


def normalize_adaptive_quarantine_exception_code(code: str) -> str:
    """Puts a adaptive quarantine exception code in its canonical AQE- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("AQE-"):
        return clean
    return f"AQE-{clean.replace(' ', '-')}"


def merge_adaptive_quarantine_exception_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)

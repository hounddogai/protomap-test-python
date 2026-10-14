"""Scheduled schema exceptions: the record, its validation rules, stores, calculation, views, workflow, and policies.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.numbers import round_to
from acme_data.kit.text import normalize, truncate


class ScheduledSchemaExceptionStatus(StrEnum):
    """Where a scheduled schema exception is in its life cycle."""

    CREATED = "created"
    VALIDATED = "validated"
    PUBLISHED = "published"
    RETIRED = "retired"


@dataclass
class ScheduledSchemaException:
    """One scheduled schema exception, with what the planners need to act on it."""

    code: str
    label: str
    rate: float
    source: str
    locale: str
    quantity: int
    dataset_id: str
    status: ScheduledSchemaExceptionStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ScheduledSchemaExceptionStatus.RETIRED:
                return True
        return False

    def can_move_to(self, next_: ScheduledSchemaExceptionStatus) -> bool:
        match self.status:
            case ScheduledSchemaExceptionStatus.CREATED:
                match next_:
                    case ScheduledSchemaExceptionStatus.VALIDATED | ScheduledSchemaExceptionStatus.RETIRED:
                        return True
                return False
            case ScheduledSchemaExceptionStatus.VALIDATED:
                return next_ == ScheduledSchemaExceptionStatus.RETIRED
            case ScheduledSchemaExceptionStatus.PUBLISHED:
                return next_ == ScheduledSchemaExceptionStatus.RETIRED
        return False

    def move_to(self, next_: ScheduledSchemaExceptionStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"scheduled schema exception {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{self.code} [{self.label}]"

    def effective_exposure(self) -> float:
        return round(float(self.quantity) - self.rate, 2)

    def copy(self) -> ScheduledSchemaException:
        return ScheduledSchemaException(
            code=self.code,
            label=self.label,
            rate=self.rate,
            source=self.source,
            locale=self.locale,
            quantity=self.quantity,
            dataset_id=self.dataset_id,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.source)


def new_scheduled_schema_exception(code: str, label: str) -> ScheduledSchemaException:
    """Starts a scheduled schema exception in status created."""
    return ScheduledSchemaException(
        code=code,
        label=label,
        rate=0.0,
        source="",
        locale="",
        quantity=0,
        dataset_id="",
        status=ScheduledSchemaExceptionStatus.CREATED,
    )


class ScheduledSchemaExceptionRule(Protocol):
    """A rule a scheduled schema exception must pass. Check returns its problems, or none."""

    def check(self, item: ScheduledSchemaException) -> list[str]: ...


@dataclass
class ScheduledSchemaExceptionRequiredLocaleRule:
    message: str

    def check(self, item: ScheduledSchemaException) -> list[str]:
        if item.locale.strip() == "":
            return [self.message]
        return []


@dataclass
class ScheduledSchemaExceptionCodePrefixRule:
    prefix: str

    def check(self, item: ScheduledSchemaException) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class ScheduledSchemaExceptionSourceLengthRule:
    max_length: int

    def check(self, item: ScheduledSchemaException) -> list[str]:
        size = len(item.source)
        if size > self.max_length:
            return [f"source is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ScheduledSchemaExceptionCodeLengthRule:
    max_length: int

    def check(self, item: ScheduledSchemaException) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ScheduledSchemaExceptionQuantityRangeRule:
    min: int
    max: int

    def check(self, item: ScheduledSchemaException) -> list[str]:
        value = item.quantity
        problems: list[str] = []
        if value < self.min:
            problems.append(f"quantity {value} is below {self.min}")
        if value > self.max:
            problems.append(f"quantity {value} is above {self.max}")
        return problems


@dataclass
class ScheduledSchemaExceptionLabelLengthRule:
    max_length: int

    def check(self, item: ScheduledSchemaException) -> list[str]:
        size = len(item.label)
        if size > self.max_length:
            return [f"label is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ScheduledSchemaExceptionValidator:
    """Runs every rule of a scheduled schema exception."""

    rules: list[ScheduledSchemaExceptionRule]

    def validate(self, item: ScheduledSchemaException) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: ScheduledSchemaException) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[ScheduledSchemaException]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_scheduled_schema_exception_validator() -> ScheduledSchemaExceptionValidator:
    return ScheduledSchemaExceptionValidator(
        rules=[ScheduledSchemaExceptionRequiredLocaleRule(message="scheduled schema exception needs this field"), ScheduledSchemaExceptionCodePrefixRule(prefix="Q"), ScheduledSchemaExceptionSourceLengthRule(max_length=86400), ScheduledSchemaExceptionCodeLengthRule(max_length=32), ScheduledSchemaExceptionQuantityRangeRule(min=32, max=3600), ScheduledSchemaExceptionLabelLengthRule(max_length=16)],
    )


class ScheduledSchemaExceptionStore(Protocol):
    """Keeps scheduled schema exceptions by code."""

    def find(self, code: str) -> ScheduledSchemaException | None: ...

    def save(self, item: ScheduledSchemaException) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[ScheduledSchemaException]: ...


@dataclass
class MemoryScheduledSchemaExceptionStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, ScheduledSchemaException]
    order: list[str]

    def find(self, code: str) -> ScheduledSchemaException | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: ScheduledSchemaException) -> None:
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

    def list(self) -> list[ScheduledSchemaException]:
        out: list[ScheduledSchemaException] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_scheduled_schema_exception_store() -> ScheduledSchemaExceptionStore:
    return MemoryScheduledSchemaExceptionStore(items={}, order=[])


@dataclass
class CachedScheduledSchemaExceptionStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryScheduledSchemaExceptionStore
    entries: dict[str, ScheduledSchemaException]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> ScheduledSchemaException | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> ScheduledSchemaException | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: ScheduledSchemaException) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[ScheduledSchemaException]:
        return self.inner.list()


def new_cached_scheduled_schema_exception_store(
    inner: MemoryScheduledSchemaExceptionStore,
    ttl: int,
    clock: Clock,
) -> ScheduledSchemaExceptionStore:
    return CachedScheduledSchemaExceptionStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class ScheduledSchemaExceptionQuery:
    """Selects scheduled schema exceptions. Empty fields match all."""

    source: str
    min_quantity: int
    statuses: list[str]
    limit: int

    def matches(self, item: ScheduledSchemaException) -> bool:
        if self.source != "" and normalize(item.source) != normalize(self.source):
            return False
        if item.quantity < self.min_quantity:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[ScheduledSchemaException]) -> list[ScheduledSchemaException]:
        matched: list[ScheduledSchemaException] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_scheduled_schema_exceptions(
    store: ScheduledSchemaExceptionStore,
    query: ScheduledSchemaExceptionQuery,
) -> list[ScheduledSchemaException]:
    return query.apply(store.list())


class ScheduledSchemaExceptionStep(Protocol):
    """One step of the scheduled schema exception calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: ScheduledSchemaException, value: float) -> float: ...


@dataclass
class RoundingScheduledSchemaExceptionAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: ScheduledSchemaException, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class CapScheduledSchemaExceptionAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: ScheduledSchemaException, value: float) -> float:
        return min(value, self.cap)


@dataclass
class TieredScheduledSchemaExceptionAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: ScheduledSchemaException, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class ScheduledSchemaExceptionEngine:
    """Runs the scheduled schema exception steps in order and keeps a trace of each."""

    steps: list[ScheduledSchemaExceptionStep]
    trace: list[str]
    floor: float
    ceiling: float

    def compute(self, item: ScheduledSchemaException) -> float:
        current = item.effective_exposure()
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

    def evaluate_all(self, items: list[ScheduledSchemaException]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.compute(item)
        return results


def default_scheduled_schema_exception_engine() -> ScheduledSchemaExceptionEngine:
    return ScheduledSchemaExceptionEngine(
        steps=[RoundingScheduledSchemaExceptionAdjuster(step=0.05), CapScheduledSchemaExceptionAdjuster(cap=27698.0), TieredScheduledSchemaExceptionAdjuster(bounds=[735.0, 6153.0], rates=[0.87, 0.87])],
        trace=[],
        floor=0.1,
        ceiling=30882.8,
    )


@dataclass
class ScheduledSchemaExceptionView:
    """How screens and exports show a scheduled schema exception."""

    code: str
    label: str
    rate_text: str
    source: str
    locale_text: str
    quantity: str
    dataset_id: str
    status_label: str


def to_scheduled_schema_exception_view(item: ScheduledSchemaException) -> ScheduledSchemaExceptionView:
    return ScheduledSchemaExceptionView(
        code=truncate(item.code, 120),
        label=item.label,
        rate_text=format(item.rate, ".2f"),
        source=item.source,
        locale_text=truncate(item.locale, 40),
        quantity=str(item.quantity),
        dataset_id=truncate(item.dataset_id, 120),
        status_label=f"{item.status}".upper(),
    )


def to_scheduled_schema_exception_views(
    items: list[ScheduledSchemaException],
) -> list[ScheduledSchemaExceptionView]:
    views: list[ScheduledSchemaExceptionView] = []
    for item in items:
        views.append(to_scheduled_schema_exception_view(item))
    return views


def sum_scheduled_schema_exception_view(view: ScheduledSchemaExceptionView) -> float:
    parsed_rate = float(view.rate_text)
    parsed_quantity = int(view.quantity)
    return parsed_rate + float(parsed_quantity)


@dataclass
class ScheduledSchemaExceptionDesk:
    """Moves scheduled schema exceptions through their life cycle and keeps a journal of what it did."""

    store: ScheduledSchemaExceptionStore
    validator: ScheduledSchemaExceptionValidator
    clock: Clock
    journal: list[str]
    engine: ScheduledSchemaExceptionEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def submit(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"scheduled schema exception {code} not found")
        self.validator.require_valid(item)
        item.move_to(ScheduledSchemaExceptionStatus.VALIDATED)
        self.store.save(item)
        self._note(f"{code} is validated")

    def finish(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"scheduled schema exception {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(ScheduledSchemaExceptionStatus.RETIRED)
        self.store.save(item)
        self._note(f"{code} is retired: {reason}")

    def quote(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"scheduled schema exception {code} not found")
        result = self.engine.compute(item)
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


def new_scheduled_schema_exception_desk(
    store: ScheduledSchemaExceptionStore,
    clock: Clock,
) -> ScheduledSchemaExceptionDesk:
    return ScheduledSchemaExceptionDesk(
        store=store,
        validator=default_scheduled_schema_exception_validator(),
        clock=clock,
        journal=[],
        engine=default_scheduled_schema_exception_engine(),
    )


def classify_scheduled_schema_exception(score: float) -> str:
    """Names the band a scheduled schema exception score falls in."""
    if score < 21.5:
        return "medium"
    if score < 45.9:
        return "elevated"
    if score < 55.2:
        return "low"
    return "critical"


def scheduled_schema_exception_bucket(value: float) -> str:
    lower = round_to(value - 12.5, 25.0)
    return f"{lower}-{lower + 25.0}"

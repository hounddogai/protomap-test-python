"""Seasonal cursor exceptions: the record, its validation rules, stores, calculation, views, workflow, and policies.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.numbers import clamp, round_to
from acme_data.kit.text import normalize, truncate


class SeasonalCursorExceptionStatus(StrEnum):
    """Where a seasonal cursor exception is in its life cycle."""

    IDLE = "idle"
    WARMING = "warming"
    READY = "ready"
    DRAINING = "draining"
    STOPPED = "stopped"


@dataclass
class SeasonalCursorException:
    """A seasonal cursor exception as the cursor team keeps it."""

    code: str
    label: str
    weight: float
    checksum: str
    locale: str
    attempts: int
    owner_id: str
    attributes: dict[str, str]
    status: SeasonalCursorExceptionStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case SeasonalCursorExceptionStatus.STOPPED:
                return True
        return False

    def can_move_to(self, next_: SeasonalCursorExceptionStatus) -> bool:
        match self.status:
            case SeasonalCursorExceptionStatus.IDLE:
                match next_:
                    case SeasonalCursorExceptionStatus.WARMING | SeasonalCursorExceptionStatus.DRAINING:
                        return True
                return False
            case SeasonalCursorExceptionStatus.WARMING:
                match next_:
                    case SeasonalCursorExceptionStatus.DRAINING | SeasonalCursorExceptionStatus.STOPPED:
                        return True
                return False
            case SeasonalCursorExceptionStatus.READY:
                return next_ == SeasonalCursorExceptionStatus.DRAINING or next_ == SeasonalCursorExceptionStatus.STOPPED
            case SeasonalCursorExceptionStatus.DRAINING:
                match next_:
                    case SeasonalCursorExceptionStatus.STOPPED:
                        return True
                return False
        return False

    def move_to(self, next_: SeasonalCursorExceptionStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"seasonal cursor exception {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{'seasonal cursor exception'} {self.code}"

    def attribute(self, key: str, fallback: str) -> str:
        found = self.attributes.get(key)
        if found is None:
            return fallback
        if found.strip() == "":
            return fallback
        return found

    def net_load(self) -> float:
        return round(float(self.attempts) + self.weight, 2)

    def copy(self) -> SeasonalCursorException:
        return SeasonalCursorException(
            code=self.code,
            label=self.label,
            weight=self.weight,
            checksum=self.checksum,
            locale=self.locale,
            attempts=self.attempts,
            owner_id=self.owner_id,
            attributes=self.attributes,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.locale)


def new_seasonal_cursor_exception(code: str, label: str) -> SeasonalCursorException:
    """Starts a seasonal cursor exception in status idle."""
    return SeasonalCursorException(
        code=code,
        label=label,
        weight=0.0,
        checksum="",
        locale="",
        attempts=0,
        owner_id="",
        attributes={},
        status=SeasonalCursorExceptionStatus.IDLE,
    )


class SeasonalCursorExceptionRule(Protocol):
    """A rule a seasonal cursor exception must pass. Check returns its problems, or none."""

    def check(self, item: SeasonalCursorException) -> list[str]: ...


@dataclass
class SeasonalCursorExceptionRequiredCodeRule:
    message: str

    def check(self, item: SeasonalCursorException) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class SeasonalCursorExceptionWeightRangeRule:
    min: float
    max: float

    def check(self, item: SeasonalCursorException) -> list[str]:
        value = item.weight
        if value < self.min or value > self.max:
            return [f"weight {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class SeasonalCursorExceptionCodeLengthRule:
    max_length: int

    def check(self, item: SeasonalCursorException) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class SeasonalCursorExceptionCodePrefixRule:
    prefix: str

    def check(self, item: SeasonalCursorException) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class SeasonalCursorExceptionValidator:
    """Runs every rule of a seasonal cursor exception."""

    rules: list[SeasonalCursorExceptionRule]

    def validate(self, item: SeasonalCursorException) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: SeasonalCursorException) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[SeasonalCursorException]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_seasonal_cursor_exception_validator() -> SeasonalCursorExceptionValidator:
    return SeasonalCursorExceptionValidator(
        rules=[SeasonalCursorExceptionRequiredCodeRule(message="seasonal cursor exception needs this field"), SeasonalCursorExceptionWeightRangeRule(min=1.6, max=4473.0), SeasonalCursorExceptionCodeLengthRule(max_length=32), SeasonalCursorExceptionCodePrefixRule(prefix="ACM")],
    )


class SeasonalCursorExceptionStore(Protocol):
    """Keeps seasonal cursor exceptions by code."""

    def find(self, code: str) -> SeasonalCursorException | None: ...

    def save(self, item: SeasonalCursorException) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[SeasonalCursorException]: ...


@dataclass
class MemorySeasonalCursorExceptionStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, SeasonalCursorException]
    order: list[str]

    def find(self, code: str) -> SeasonalCursorException | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: SeasonalCursorException) -> None:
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

    def list(self) -> list[SeasonalCursorException]:
        out: list[SeasonalCursorException] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_seasonal_cursor_exception_store() -> SeasonalCursorExceptionStore:
    return MemorySeasonalCursorExceptionStore(items={}, order=[])


@dataclass
class CachedSeasonalCursorExceptionStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemorySeasonalCursorExceptionStore
    entries: dict[str, SeasonalCursorException]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> SeasonalCursorException | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> SeasonalCursorException | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: SeasonalCursorException) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[SeasonalCursorException]:
        return self.inner.list()


def new_cached_seasonal_cursor_exception_store(
    inner: MemorySeasonalCursorExceptionStore,
    ttl: int,
    clock: Clock,
) -> SeasonalCursorExceptionStore:
    return CachedSeasonalCursorExceptionStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class SeasonalCursorExceptionQuery:
    """Selects seasonal cursor exceptions. Empty fields match all."""

    locale: str
    min_attempts: int
    statuses: list[str]
    limit: int

    def matches(self, item: SeasonalCursorException) -> bool:
        if self.locale != "" and normalize(item.locale) != normalize(self.locale):
            return False
        if item.attempts < self.min_attempts:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[SeasonalCursorException]) -> list[SeasonalCursorException]:
        matched: list[SeasonalCursorException] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_seasonal_cursor_exceptions(
    store: SeasonalCursorExceptionStore,
    query: SeasonalCursorExceptionQuery,
) -> list[SeasonalCursorException]:
    return query.apply(store.list())


class SeasonalCursorExceptionFactor(Protocol):
    """One step of the seasonal cursor exception calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: SeasonalCursorException, value: float) -> float: ...


@dataclass
class LocaleSeasonalCursorExceptionAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by locale"

    def adjust(self, item: SeasonalCursorException, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class SeasonalCursorExceptionWeightOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus weight times {self.weight}"

    def adjust(self, item: SeasonalCursorException, value: float) -> float:
        return value + item.weight * self.weight


@dataclass
class TieredSeasonalCursorExceptionAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: SeasonalCursorException, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class CapSeasonalCursorExceptionAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: SeasonalCursorException, value: float) -> float:
        return min(value, self.cap)


@dataclass
class MinimumSeasonalCursorExceptionAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: SeasonalCursorException, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class SeasonalCursorExceptionEngine:
    """Runs the seasonal cursor exception steps in order and keeps a trace of each."""

    steps: list[SeasonalCursorExceptionFactor]
    trace: list[str]
    floor: float
    ceiling: float

    def compute(self, item: SeasonalCursorException) -> float:
        current = item.net_load()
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

    def evaluate_all(self, items: list[SeasonalCursorException]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.compute(item)
        return results


def default_seasonal_cursor_exception_engine() -> SeasonalCursorExceptionEngine:
    return SeasonalCursorExceptionEngine(
        steps=[LocaleSeasonalCursorExceptionAdjuster(factors={"online": 1.16, "west": 1.29}), SeasonalCursorExceptionWeightOffsetAdjuster(weight=0.72), TieredSeasonalCursorExceptionAdjuster(bounds=[383.0, 2467.0, 2627.0], rates=[0.86, 1.18, 0.85]), CapSeasonalCursorExceptionAdjuster(cap=6559.0), MinimumSeasonalCursorExceptionAdjuster(minimum=8.1)],
        trace=[],
        floor=0.6,
        ceiling=78674.5,
    )


@dataclass
class SeasonalCursorExceptionView:
    """How screens and exports show a seasonal cursor exception."""

    code: str
    label: str
    weight: str
    checksum: str
    locale: str
    attempts: str
    owner_id: str
    status_label: str


def to_seasonal_cursor_exception_view(item: SeasonalCursorException) -> SeasonalCursorExceptionView:
    return SeasonalCursorExceptionView(
        code=item.code,
        label=item.label,
        weight=format(item.weight, ".2f"),
        checksum=truncate(item.checksum, 120),
        locale=item.locale,
        attempts=str(item.attempts),
        owner_id=item.owner_id,
        status_label=f"{item.status}".upper(),
    )


def to_seasonal_cursor_exception_views(items: list[SeasonalCursorException]) -> list[SeasonalCursorExceptionView]:
    views: list[SeasonalCursorExceptionView] = []
    for item in items:
        views.append(to_seasonal_cursor_exception_view(item))
    return views


def sum_seasonal_cursor_exception_view(view: SeasonalCursorExceptionView) -> float:
    parsed_weight = float(view.weight)
    parsed_attempts = int(view.attempts)
    return parsed_weight + float(parsed_attempts)


@dataclass
class SeasonalCursorExceptionCoordinator:
    """Moves seasonal cursor exceptions through their life cycle and keeps a journal of what it did."""

    store: SeasonalCursorExceptionStore
    validator: SeasonalCursorExceptionValidator
    clock: Clock
    journal: list[str]
    engine: SeasonalCursorExceptionEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def start(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"seasonal cursor exception {code} not found")
        self.validator.require_valid(item)
        item.move_to(SeasonalCursorExceptionStatus.WARMING)
        self.store.save(item)
        self._note(f"{code} is warming")

    def complete(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"seasonal cursor exception {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(SeasonalCursorExceptionStatus.STOPPED)
        self.store.save(item)
        self._note(f"{code} is stopped: {reason}")

    def evaluate(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"seasonal cursor exception {code} not found")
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


def new_seasonal_cursor_exception_coordinator(
    store: SeasonalCursorExceptionStore,
    clock: Clock,
) -> SeasonalCursorExceptionCoordinator:
    return SeasonalCursorExceptionCoordinator(
        store=store,
        validator=default_seasonal_cursor_exception_validator(),
        clock=clock,
        journal=[],
        engine=default_seasonal_cursor_exception_engine(),
    )


def seasonal_cursor_exception_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 99)) * 2.34
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def seasonal_cursor_exception_bucket(value: float) -> str:
    lower = round_to(value - 50.0, 100.0)
    return f"{lower}-{lower + 100.0}"


def seasonal_cursor_exception_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 900:
        return 0
    return span // 60


def seasonal_cursor_exception_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 93139.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 93139.0:
            break
        spent += amount
        accepted += 1
    return accepted

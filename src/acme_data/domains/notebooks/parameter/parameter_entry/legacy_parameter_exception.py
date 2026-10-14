"""Legacy parameter exceptions: the record, its validation rules, stores, calculation, workflow, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.numbers import clamp_float, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize


class LegacyParameterExceptionStatus(StrEnum):
    """Where a legacy parameter exception is in its life cycle."""

    DRAFT = "draft"
    PENDING = "pending"
    ACTIVE = "active"
    SUSPENDED = "suspended"
    CLOSED = "closed"


@dataclass
class LegacyParameterException:
    """A legacy parameter exception. Its code is unique within a tenant."""

    code: str
    name: str
    ratio: float
    timezone: str
    country: str
    sequence: int
    grace_days: int
    duration_minutes: int
    watermark: int
    column: str
    status: LegacyParameterExceptionStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case LegacyParameterExceptionStatus.CLOSED:
                return True
        return False

    def can_move_to(self, next_: LegacyParameterExceptionStatus) -> bool:
        match self.status:
            case LegacyParameterExceptionStatus.DRAFT:
                match next_:
                    case LegacyParameterExceptionStatus.PENDING | LegacyParameterExceptionStatus.ACTIVE:
                        return True
                return False
            case LegacyParameterExceptionStatus.PENDING:
                return next_ == LegacyParameterExceptionStatus.SUSPENDED or next_ == LegacyParameterExceptionStatus.CLOSED
            case LegacyParameterExceptionStatus.ACTIVE:
                match next_:
                    case LegacyParameterExceptionStatus.SUSPENDED | LegacyParameterExceptionStatus.CLOSED:
                        return True
                return False
            case LegacyParameterExceptionStatus.SUSPENDED:
                match next_:
                    case LegacyParameterExceptionStatus.CLOSED:
                        return True
                return False
        return False

    def move_to(self, next_: LegacyParameterExceptionStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"legacy parameter exception {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code} [{self.name}]"

    def weighted_value(self) -> float:
        return round(float(self.watermark) + float(self.duration_minutes), 2)

    def copy(self) -> LegacyParameterException:
        return LegacyParameterException(
            code=self.code,
            name=self.name,
            ratio=self.ratio,
            timezone=self.timezone,
            country=self.country,
            sequence=self.sequence,
            grace_days=self.grace_days,
            duration_minutes=self.duration_minutes,
            watermark=self.watermark,
            column=self.column,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.country)


def new_legacy_parameter_exception(code: str, name: str) -> LegacyParameterException:
    """Starts a legacy parameter exception in status draft."""
    return LegacyParameterException(
        code=code,
        name=name,
        ratio=0.0,
        timezone="",
        country="",
        sequence=0,
        grace_days=0,
        duration_minutes=0,
        watermark=0,
        column="",
        status=LegacyParameterExceptionStatus.DRAFT,
    )


class LegacyParameterExceptionRule(Protocol):
    """A rule a legacy parameter exception must pass. Check returns its problems, or none."""

    def check(self, item: LegacyParameterException) -> list[str]: ...


@dataclass
class LegacyParameterExceptionNameLengthRule:
    max_length: int

    def check(self, item: LegacyParameterException) -> list[str]:
        size = len(item.name)
        if size > self.max_length:
            return [f"name is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class LegacyParameterExceptionTimezoneLengthRule:
    max_length: int

    def check(self, item: LegacyParameterException) -> list[str]:
        size = len(item.timezone)
        if size > self.max_length:
            return [f"timezone is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class LegacyParameterExceptionRequiredCodeRule:
    message: str

    def check(self, item: LegacyParameterException) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class LegacyParameterExceptionSequenceRangeRule:
    min: int
    max: int

    def check(self, item: LegacyParameterException) -> list[str]:
        value = item.sequence
        problems: list[str] = []
        if value < self.min:
            problems.append(f"sequence {value} is below {self.min}")
        if value > self.max:
            problems.append(f"sequence {value} is above {self.max}")
        return problems


@dataclass
class LegacyParameterExceptionRequiredCountryRule:
    message: str

    def check(self, item: LegacyParameterException) -> list[str]:
        if item.country.strip() == "":
            return [self.message]
        return []


@dataclass
class LegacyParameterExceptionValidator:
    """Runs every rule of a legacy parameter exception."""

    rules: list[LegacyParameterExceptionRule]

    def validate(self, item: LegacyParameterException) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: LegacyParameterException) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[LegacyParameterException]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_legacy_parameter_exception_validator() -> LegacyParameterExceptionValidator:
    return LegacyParameterExceptionValidator(
        rules=[LegacyParameterExceptionNameLengthRule(max_length=3600), LegacyParameterExceptionTimezoneLengthRule(max_length=120), LegacyParameterExceptionRequiredCodeRule(message="legacy parameter exception needs this field"), LegacyParameterExceptionSequenceRangeRule(min=120, max=3600), LegacyParameterExceptionRequiredCountryRule(message="legacy parameter exception needs this field")],
    )


class LegacyParameterExceptionStore(Protocol):
    """Keeps legacy parameter exceptions by code."""

    def find(self, code: str) -> LegacyParameterException | None: ...

    def save(self, item: LegacyParameterException) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[LegacyParameterException]: ...


@dataclass
class MemoryLegacyParameterExceptionStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, LegacyParameterException]
    order: list[str]

    def find(self, code: str) -> LegacyParameterException | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: LegacyParameterException) -> None:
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

    def list(self) -> list[LegacyParameterException]:
        out: list[LegacyParameterException] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_legacy_parameter_exception_store() -> LegacyParameterExceptionStore:
    return MemoryLegacyParameterExceptionStore(items={}, order=[])


@dataclass
class CachedLegacyParameterExceptionStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryLegacyParameterExceptionStore
    entries: dict[str, LegacyParameterException]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> LegacyParameterException | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> LegacyParameterException | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: LegacyParameterException) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[LegacyParameterException]:
        return self.inner.list()


def new_cached_legacy_parameter_exception_store(
    inner: MemoryLegacyParameterExceptionStore,
    ttl: int,
    clock: Clock,
) -> LegacyParameterExceptionStore:
    return CachedLegacyParameterExceptionStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class LegacyParameterExceptionQuery:
    """Selects legacy parameter exceptions. Empty fields match all."""

    country: str
    min_duration_minutes: int
    statuses: list[str]
    limit: int

    def matches(self, item: LegacyParameterException) -> bool:
        if self.country != "" and normalize(item.country) != normalize(self.country):
            return False
        if item.duration_minutes < self.min_duration_minutes:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[LegacyParameterException]) -> list[LegacyParameterException]:
        matched: list[LegacyParameterException] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_legacy_parameter_exceptions(
    store: LegacyParameterExceptionStore,
    query: LegacyParameterExceptionQuery,
) -> list[LegacyParameterException]:
    return query.apply(store.list())


class LegacyParameterExceptionModifier(Protocol):
    """One step of the legacy parameter exception calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: LegacyParameterException, value: float) -> float: ...


@dataclass
class MinimumLegacyParameterExceptionAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: LegacyParameterException, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class CountryLegacyParameterExceptionAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by country"

    def adjust(self, item: LegacyParameterException, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class RoundingLegacyParameterExceptionAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: LegacyParameterException, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class LegacyParameterExceptionRatioOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus ratio times {self.weight}"

    def adjust(self, item: LegacyParameterException, value: float) -> float:
        return value + item.ratio * self.weight


@dataclass
class LegacyParameterExceptionEngine:
    """Runs the legacy parameter exception steps in order and keeps a trace of each."""

    steps: list[LegacyParameterExceptionModifier]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: LegacyParameterException) -> float:
        current = item.weighted_value()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[LegacyParameterException]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_legacy_parameter_exception_engine() -> LegacyParameterExceptionEngine:
    return LegacyParameterExceptionEngine(
        steps=[MinimumLegacyParameterExceptionAdjuster(minimum=9.5), CountryLegacyParameterExceptionAdjuster(factors={"central": 1.12, "online": 1.3}), RoundingLegacyParameterExceptionAdjuster(step=0.1), LegacyParameterExceptionRatioOffsetAdjuster(weight=0.53)],
        trace=[],
        floor=3.6,
        ceiling=76868.0,
    )


@dataclass
class LegacyParameterExceptionWorkflow:
    """Moves legacy parameter exceptions through their life cycle and keeps a journal of what it did."""

    store: LegacyParameterExceptionStore
    validator: LegacyParameterExceptionValidator
    clock: Clock
    journal: list[str]
    engine: LegacyParameterExceptionEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def open(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"legacy parameter exception {code} not found")
        self.validator.require_valid(item)
        item.move_to(LegacyParameterExceptionStatus.PENDING)
        self.store.save(item)
        self._note(f"{code} is pending")

    def settle(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"legacy parameter exception {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(LegacyParameterExceptionStatus.CLOSED)
        self.store.save(item)
        self._note(f"{code} is closed: {reason}")

    def estimate(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"legacy parameter exception {code} not found")
        result = self.engine.evaluate(item)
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


def new_legacy_parameter_exception_workflow(
    store: LegacyParameterExceptionStore,
    clock: Clock,
) -> LegacyParameterExceptionWorkflow:
    return LegacyParameterExceptionWorkflow(
        store=store,
        validator=default_legacy_parameter_exception_validator(),
        clock=clock,
        journal=[],
        engine=default_legacy_parameter_exception_engine(),
    )


def probe_legacy_parameter_exception() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("legacy-parameter-exception")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 4)
    except ValueError:
        return -1
    calls += used
    return calls


def normalize_legacy_parameter_exception_code(code: str) -> str:
    """Puts a legacy parameter exception code in its canonical LPE- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("LPE-"):
        return clean
    return f"LPE-{clean.replace(' ', '-')}"


def classify_legacy_parameter_exception(score: float) -> str:
    """Names the band a legacy parameter exception score falls in."""
    if score < 2.3:
        return "high"
    if score < 50.3:
        return "low"
    if score < 85.7:
        return "medium"
    if score < 89.6:
        return "minimal"
    return "ok"


def legacy_parameter_exception_bucket(value: float) -> str:
    lower = round_to(value - 2.5, 5.0)
    return f"{lower}-{lower + 5.0}"

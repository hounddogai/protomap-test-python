"""Primary metric exceptions: the record, its validation rules, stores, calculation, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize


class PrimaryMetricExceptionStatus(StrEnum):
    """Where a primary metric exception is in its life cycle."""

    REQUESTED = "requested"
    GRANTED = "granted"
    REVOKED = "revoked"
    EXPIRED = "expired"


@dataclass
class PrimaryMetricException:
    """One primary metric exception, with what the planners need to act on it."""

    code: str
    title: str
    visible: bool
    rate: float
    discount: float
    created_at: int
    duration_minutes: int
    watermark: int
    ceiling: float
    drift: float
    status: PrimaryMetricExceptionStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case PrimaryMetricExceptionStatus.EXPIRED:
                return True
        return False

    def can_move_to(self, next_: PrimaryMetricExceptionStatus) -> bool:
        match self.status:
            case PrimaryMetricExceptionStatus.REQUESTED:
                match next_:
                    case PrimaryMetricExceptionStatus.GRANTED:
                        return True
                return False
            case PrimaryMetricExceptionStatus.GRANTED:
                match next_:
                    case PrimaryMetricExceptionStatus.REVOKED | PrimaryMetricExceptionStatus.EXPIRED:
                        return True
                return False
            case PrimaryMetricExceptionStatus.REVOKED:
                match next_:
                    case PrimaryMetricExceptionStatus.EXPIRED:
                        return True
                return False
        return False

    def move_to(self, next_: PrimaryMetricExceptionStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"primary metric exception {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.created_at = int(time.time())

    def label(self) -> str:
        return f"{'primary metric exception'} {self.code}"

    def adjusted_volume(self) -> float:
        return round(self.ceiling - float(self.watermark), 2)

    def copy(self) -> PrimaryMetricException:
        return PrimaryMetricException(
            code=self.code,
            title=self.title,
            visible=self.visible,
            rate=self.rate,
            discount=self.discount,
            created_at=self.created_at,
            duration_minutes=self.duration_minutes,
            watermark=self.watermark,
            ceiling=self.ceiling,
            drift=self.drift,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.title)


def new_primary_metric_exception(code: str, title: str) -> PrimaryMetricException:
    """Starts a primary metric exception in status requested."""
    return PrimaryMetricException(
        code=code,
        title=title,
        visible=False,
        rate=0.0,
        discount=0.0,
        created_at=0,
        duration_minutes=0,
        watermark=0,
        ceiling=0.0,
        drift=0.0,
        status=PrimaryMetricExceptionStatus.REQUESTED,
    )


class PrimaryMetricExceptionRule(Protocol):
    """A rule a primary metric exception must pass. Check returns its problems, or none."""

    def check(self, item: PrimaryMetricException) -> list[str]: ...


@dataclass
class PrimaryMetricExceptionVisibleGuardRule:
    limit: float

    def check(self, item: PrimaryMetricException) -> list[str]:
        if item.visible and item.rate > self.limit:
            return [f"rate {item.rate} exceeds {self.limit} while visible"]
        return []


@dataclass
class PrimaryMetricExceptionDurationMinutesRangeRule:
    min: int
    max: int

    def check(self, item: PrimaryMetricException) -> list[str]:
        value = item.duration_minutes
        problems: list[str] = []
        if value < self.min:
            problems.append(f"duration minutes {value} is below {self.min}")
        if value > self.max:
            problems.append(f"duration minutes {value} is above {self.max}")
        return problems


@dataclass
class PrimaryMetricExceptionCodePrefixRule:
    prefix: str

    def check(self, item: PrimaryMetricException) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class PrimaryMetricExceptionCodeLengthRule:
    max_length: int

    def check(self, item: PrimaryMetricException) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class PrimaryMetricExceptionRateRangeRule:
    min: float
    max: float

    def check(self, item: PrimaryMetricException) -> list[str]:
        value = item.rate
        problems: list[str] = []
        if value < self.min:
            problems.append(f"rate {value} is below {self.min}")
        if value > self.max:
            problems.append(f"rate {value} is above {self.max}")
        return problems


@dataclass
class PrimaryMetricExceptionDiscountRangeRule:
    min: float
    max: float

    def check(self, item: PrimaryMetricException) -> list[str]:
        value = item.discount
        problems: list[str] = []
        if value < self.min:
            problems.append(f"discount {value} is below {self.min}")
        if value > self.max:
            problems.append(f"discount {value} is above {self.max}")
        return problems


@dataclass
class PrimaryMetricExceptionValidator:
    """Runs every rule of a primary metric exception."""

    rules: list[PrimaryMetricExceptionRule]

    def validate(self, item: PrimaryMetricException) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: PrimaryMetricException) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[PrimaryMetricException]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_primary_metric_exception_validator() -> PrimaryMetricExceptionValidator:
    return PrimaryMetricExceptionValidator(
        rules=[PrimaryMetricExceptionVisibleGuardRule(limit=7.6), PrimaryMetricExceptionDurationMinutesRangeRule(min=64, max=3600), PrimaryMetricExceptionCodePrefixRule(prefix="OPS"), PrimaryMetricExceptionCodeLengthRule(max_length=255), PrimaryMetricExceptionRateRangeRule(min=2.4, max=2586.6), PrimaryMetricExceptionDiscountRangeRule(min=7.9, max=1660.9)],
    )


class PrimaryMetricExceptionStore(Protocol):
    """Keeps primary metric exceptions by code."""

    def find(self, code: str) -> PrimaryMetricException | None: ...

    def save(self, item: PrimaryMetricException) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[PrimaryMetricException]: ...


@dataclass
class MemoryPrimaryMetricExceptionStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, PrimaryMetricException]
    order: list[str]

    def find(self, code: str) -> PrimaryMetricException | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: PrimaryMetricException) -> None:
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

    def list(self) -> list[PrimaryMetricException]:
        out: list[PrimaryMetricException] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_primary_metric_exception_store() -> PrimaryMetricExceptionStore:
    return MemoryPrimaryMetricExceptionStore(items={}, order=[])


@dataclass
class CachedPrimaryMetricExceptionStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryPrimaryMetricExceptionStore
    entries: dict[str, PrimaryMetricException]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> PrimaryMetricException | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> PrimaryMetricException | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: PrimaryMetricException) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[PrimaryMetricException]:
        return self.inner.list()


def new_cached_primary_metric_exception_store(
    inner: MemoryPrimaryMetricExceptionStore,
    ttl: int,
    clock: Clock,
) -> PrimaryMetricExceptionStore:
    return CachedPrimaryMetricExceptionStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class PrimaryMetricExceptionQuery:
    """Selects primary metric exceptions. Empty fields match all."""

    title: str
    min_ceiling: float
    statuses: list[str]
    limit: int

    def matches(self, item: PrimaryMetricException) -> bool:
        if self.title != "" and normalize(item.title) != normalize(self.title):
            return False
        if item.ceiling < self.min_ceiling:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[PrimaryMetricException]) -> list[PrimaryMetricException]:
        matched: list[PrimaryMetricException] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_primary_metric_exceptions(
    store: PrimaryMetricExceptionStore,
    query: PrimaryMetricExceptionQuery,
) -> list[PrimaryMetricException]:
    return query.apply(store.list())


class PrimaryMetricExceptionAdjuster(Protocol):
    """One step of the primary metric exception calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: PrimaryMetricException, value: float) -> float: ...


@dataclass
class FlaggedPrimaryMetricExceptionAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: PrimaryMetricException, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class PrimaryMetricExceptionCreatedAtOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus created at times {self.weight}"

    def adjust(self, item: PrimaryMetricException, value: float) -> float:
        return value + float(item.created_at) * self.weight


@dataclass
class MinimumPrimaryMetricExceptionAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: PrimaryMetricException, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class RoundingPrimaryMetricExceptionAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: PrimaryMetricException, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class PrimaryMetricExceptionEngine:
    """Runs the primary metric exception steps in order and keeps a trace of each."""

    steps: list[PrimaryMetricExceptionAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def compute(self, item: PrimaryMetricException) -> float:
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

    def evaluate_all(self, items: list[PrimaryMetricException]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.compute(item)
        return results


def default_primary_metric_exception_engine(flags: Registry) -> PrimaryMetricExceptionEngine:
    return PrimaryMetricExceptionEngine(
        steps=[FlaggedPrimaryMetricExceptionAdjuster(flags=flags, flag="primary-metric-exception-tiered", percent=5.8), PrimaryMetricExceptionCreatedAtOffsetAdjuster(weight=1.7), MinimumPrimaryMetricExceptionAdjuster(minimum=30.7), RoundingPrimaryMetricExceptionAdjuster(step=5.0)],
        trace=[],
        floor=1.0,
        ceiling=65927.3,
    )


def primary_metric_exception_bucket(value: float) -> str:
    lower = round_to(value - 25.0, 50.0)
    return f"{lower}-{lower + 50.0}"


def probe_primary_metric_exception() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("primary-metric-exception")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 4)
    except ValueError:
        return -1
    calls += used
    return calls


def normalize_primary_metric_exception_code(code: str) -> str:
    """Puts a primary metric exception code in its canonical PME- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("PME-"):
        return clean
    return f"PME-{clean.replace(' ', '-')}"

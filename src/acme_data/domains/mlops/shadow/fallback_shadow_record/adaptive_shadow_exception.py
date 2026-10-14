"""Adaptive shadow exceptions: the record, its validation rules, stores, calculation, views, workflow, and policies.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take, unique_strings
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp_float, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize


class AdaptiveShadowExceptionStatus(StrEnum):
    """Where a adaptive shadow exception is in its life cycle."""

    OPEN = "open"
    IN_REVIEW = "in_review"
    RESOLVED = "resolved"
    REOPENED = "reopened"
    ARCHIVED = "archived"


@dataclass
class AdaptiveShadowException:
    """A adaptive shadow exception as the shadow team keeps it."""

    code: str
    name: str
    checksum: str
    batch_size: int
    limit: int
    ends_at: int
    ceiling: float
    status: AdaptiveShadowExceptionStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case AdaptiveShadowExceptionStatus.ARCHIVED:
                return True
        return False

    def can_move_to(self, next_: AdaptiveShadowExceptionStatus) -> bool:
        match self.status:
            case AdaptiveShadowExceptionStatus.OPEN:
                match next_:
                    case AdaptiveShadowExceptionStatus.RESOLVED | AdaptiveShadowExceptionStatus.REOPENED:
                        return True
                return False
            case AdaptiveShadowExceptionStatus.IN_REVIEW:
                return next_ == AdaptiveShadowExceptionStatus.RESOLVED or next_ == AdaptiveShadowExceptionStatus.ARCHIVED
            case AdaptiveShadowExceptionStatus.RESOLVED:
                match next_:
                    case AdaptiveShadowExceptionStatus.REOPENED | AdaptiveShadowExceptionStatus.ARCHIVED:
                        return True
                return False
            case AdaptiveShadowExceptionStatus.REOPENED:
                match next_:
                    case AdaptiveShadowExceptionStatus.ARCHIVED:
                        return True
                return False
        return False

    def move_to(self, next_: AdaptiveShadowExceptionStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"adaptive shadow exception {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.ends_at = int(time.time())

    def label(self) -> str:
        return f"{'adaptive shadow exception'} {self.code}"

    def adjusted_value(self) -> float:
        return round(float(self.ends_at) * float(self.batch_size), 2)

    def copy(self) -> AdaptiveShadowException:
        return AdaptiveShadowException(
            code=self.code,
            name=self.name,
            checksum=self.checksum,
            batch_size=self.batch_size,
            limit=self.limit,
            ends_at=self.ends_at,
            ceiling=self.ceiling,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.name)


def new_adaptive_shadow_exception(code: str, name: str) -> AdaptiveShadowException:
    """Starts a adaptive shadow exception in status open."""
    return AdaptiveShadowException(
        code=code,
        name=name,
        checksum="",
        batch_size=0,
        limit=0,
        ends_at=0,
        ceiling=0.0,
        status=AdaptiveShadowExceptionStatus.OPEN,
    )


class AdaptiveShadowExceptionRule(Protocol):
    """A rule a adaptive shadow exception must pass. Check returns its problems, or none."""

    def check(self, item: AdaptiveShadowException) -> list[str]: ...


@dataclass
class AdaptiveShadowExceptionBatchSizeRangeRule:
    min: int
    max: int

    def check(self, item: AdaptiveShadowException) -> list[str]:
        value = item.batch_size
        problems: list[str] = []
        if value < self.min:
            problems.append(f"batch size {value} is below {self.min}")
        if value > self.max:
            problems.append(f"batch size {value} is above {self.max}")
        return problems


@dataclass
class AdaptiveShadowExceptionRequiredCodeRule:
    message: str

    def check(self, item: AdaptiveShadowException) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class AdaptiveShadowExceptionRequiredChecksumRule:
    message: str

    def check(self, item: AdaptiveShadowException) -> list[str]:
        if item.checksum.strip() == "":
            return [self.message]
        return []


@dataclass
class AdaptiveShadowExceptionValidator:
    """Runs every rule of a adaptive shadow exception."""

    rules: list[AdaptiveShadowExceptionRule]

    def validate(self, item: AdaptiveShadowException) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: AdaptiveShadowException) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[AdaptiveShadowException]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_adaptive_shadow_exception_validator() -> AdaptiveShadowExceptionValidator:
    return AdaptiveShadowExceptionValidator(
        rules=[AdaptiveShadowExceptionBatchSizeRangeRule(min=32, max=3600), AdaptiveShadowExceptionRequiredCodeRule(message="adaptive shadow exception needs a value"), AdaptiveShadowExceptionRequiredChecksumRule(message="adaptive shadow exception needs a value")],
    )


class AdaptiveShadowExceptionStore(Protocol):
    """Keeps adaptive shadow exceptions by code."""

    def find(self, code: str) -> AdaptiveShadowException | None: ...

    def save(self, item: AdaptiveShadowException) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[AdaptiveShadowException]: ...


@dataclass
class MemoryAdaptiveShadowExceptionStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, AdaptiveShadowException]
    order: list[str]

    def find(self, code: str) -> AdaptiveShadowException | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: AdaptiveShadowException) -> None:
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

    def list(self) -> list[AdaptiveShadowException]:
        out: list[AdaptiveShadowException] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_adaptive_shadow_exception_store() -> AdaptiveShadowExceptionStore:
    return MemoryAdaptiveShadowExceptionStore(items={}, order=[])


@dataclass
class CachedAdaptiveShadowExceptionStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryAdaptiveShadowExceptionStore
    entries: dict[str, AdaptiveShadowException]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> AdaptiveShadowException | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> AdaptiveShadowException | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: AdaptiveShadowException) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[AdaptiveShadowException]:
        return self.inner.list()


def new_cached_adaptive_shadow_exception_store(
    inner: MemoryAdaptiveShadowExceptionStore,
    ttl: int,
    clock: Clock,
) -> AdaptiveShadowExceptionStore:
    return CachedAdaptiveShadowExceptionStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class AdaptiveShadowExceptionQuery:
    """Selects adaptive shadow exceptions. Empty fields match all."""

    name: str
    min_limit: int
    statuses: list[str]
    limit: int

    def matches(self, item: AdaptiveShadowException) -> bool:
        if self.name != "" and normalize(item.name) != normalize(self.name):
            return False
        if item.limit < self.min_limit:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[AdaptiveShadowException]) -> list[AdaptiveShadowException]:
        matched: list[AdaptiveShadowException] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_adaptive_shadow_exceptions(
    store: AdaptiveShadowExceptionStore,
    query: AdaptiveShadowExceptionQuery,
) -> list[AdaptiveShadowException]:
    return query.apply(store.list())


class AdaptiveShadowExceptionStep(Protocol):
    """One step of the adaptive shadow exception calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: AdaptiveShadowException, value: float) -> float: ...


@dataclass
class FlaggedAdaptiveShadowExceptionAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: AdaptiveShadowException, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class MinimumAdaptiveShadowExceptionAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: AdaptiveShadowException, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class RoundingAdaptiveShadowExceptionAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: AdaptiveShadowException, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class AdaptiveShadowExceptionBatchSizeOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus batch size times {self.weight}"

    def adjust(self, item: AdaptiveShadowException, value: float) -> float:
        return value + float(item.batch_size) * self.weight


@dataclass
class NameAdaptiveShadowExceptionAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by name"

    def adjust(self, item: AdaptiveShadowException, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class CapAdaptiveShadowExceptionAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: AdaptiveShadowException, value: float) -> float:
        return min(value, self.cap)


@dataclass
class AdaptiveShadowExceptionEngine:
    """Runs the adaptive shadow exception steps in order and keeps a trace of each."""

    steps: list[AdaptiveShadowExceptionStep]
    trace: list[str]
    floor: float
    ceiling: float

    def run(self, item: AdaptiveShadowException) -> float:
        current = item.adjusted_value()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[AdaptiveShadowException]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.run(item)
        return results


def default_adaptive_shadow_exception_engine(flags: Registry) -> AdaptiveShadowExceptionEngine:
    return AdaptiveShadowExceptionEngine(
        steps=[FlaggedAdaptiveShadowExceptionAdjuster(flags=flags, flag="adaptive-shadow-exception-strict", percent=-7.3), MinimumAdaptiveShadowExceptionAdjuster(minimum=35.7), RoundingAdaptiveShadowExceptionAdjuster(step=0.5), AdaptiveShadowExceptionBatchSizeOffsetAdjuster(weight=0.25), NameAdaptiveShadowExceptionAdjuster(factors={"online": 1.24, "south": 1.36}), CapAdaptiveShadowExceptionAdjuster(cap=39467.0)],
        trace=[],
        floor=3.6,
        ceiling=14297.1,
    )


@dataclass
class AdaptiveShadowExceptionView:
    """How screens and exports show a adaptive shadow exception."""

    code_text: str
    name: str
    checksum: str
    batch_size: str
    limit: str
    ends_at: str
    ceiling: str
    status_label: str


def to_adaptive_shadow_exception_view(item: AdaptiveShadowException) -> AdaptiveShadowExceptionView:
    return AdaptiveShadowExceptionView(
        code_text=item.code,
        name=item.name,
        checksum=item.checksum,
        batch_size=str(item.batch_size),
        limit=str(item.limit),
        ends_at=str(item.ends_at),
        ceiling=format(item.ceiling, ".2f"),
        status_label=f"{item.status}".upper(),
    )


def to_adaptive_shadow_exception_views(items: list[AdaptiveShadowException]) -> list[AdaptiveShadowExceptionView]:
    views: list[AdaptiveShadowExceptionView] = []
    for item in items:
        views.append(to_adaptive_shadow_exception_view(item))
    return views


def sum_adaptive_shadow_exception_view(view: AdaptiveShadowExceptionView) -> float:
    parsed_batch_size = int(view.batch_size)
    parsed_limit = int(view.limit)
    parsed_ends_at = int(view.ends_at)
    return float(parsed_batch_size) + float(parsed_limit) + float(parsed_ends_at)


@dataclass
class AdaptiveShadowExceptionManager:
    """Moves adaptive shadow exceptions through their life cycle and keeps a journal of what it did."""

    store: AdaptiveShadowExceptionStore
    validator: AdaptiveShadowExceptionValidator
    clock: Clock
    journal: list[str]
    engine: AdaptiveShadowExceptionEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def open(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"adaptive shadow exception {code} not found")
        self.validator.require_valid(item)
        item.move_to(AdaptiveShadowExceptionStatus.IN_REVIEW)
        self.store.save(item)
        self._note(f"{code} is in review")

    def finish(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"adaptive shadow exception {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(AdaptiveShadowExceptionStatus.ARCHIVED)
        self.store.save(item)
        self._note(f"{code} is archived: {reason}")

    def score(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"adaptive shadow exception {code} not found")
        result = self.engine.run(item)
        self._note(f"{code} evaluated at {result}")
        return result

    def audit(self, cutoff: int) -> int:
        changed = 0
        for item in self.store.list():
            if item.is_terminal():
                continue
            if item.ends_at > cutoff:
                continue
            problems = self.validator.validate(item)
            if len(problems) == 0:
                continue
            self._note(f"{item.code} needs attention: {', '.join(problems)}")
            changed += 1
        return changed


def new_adaptive_shadow_exception_manager(
    store: AdaptiveShadowExceptionStore,
    clock: Clock,
    flags: Registry,
) -> AdaptiveShadowExceptionManager:
    return AdaptiveShadowExceptionManager(
        store=store,
        validator=default_adaptive_shadow_exception_validator(),
        clock=clock,
        journal=[],
        engine=default_adaptive_shadow_exception_engine(flags),
    )


def merge_adaptive_shadow_exception_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def adaptive_shadow_exception_bucket(value: float) -> str:
    lower = round_to(value - 12.5, 25.0)
    return f"{lower}-{lower + 25.0}"


def probe_adaptive_shadow_exception() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("adaptive-shadow-exception")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 4)
    except ValueError:
        return -1
    calls += used
    return calls

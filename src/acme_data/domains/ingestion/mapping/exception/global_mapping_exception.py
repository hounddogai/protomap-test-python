"""Global mapping exceptions: the record, its validation rules, stores, calculation, workflow, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp_float, round_to
from acme_data.kit.text import normalize


class GlobalMappingExceptionStatus(StrEnum):
    """Where a global mapping exception is in its life cycle."""

    REQUESTED = "requested"
    GRANTED = "granted"
    REVOKED = "revoked"
    EXPIRED = "expired"


@dataclass
class GlobalMappingException:
    """One global mapping exception, with what the planners need to act on it."""

    code: str
    title: str
    dataset_id: str
    bytes_scanned: int
    grace_days: int
    freshness_hours: int
    status: GlobalMappingExceptionStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case GlobalMappingExceptionStatus.EXPIRED:
                return True
        return False

    def can_move_to(self, next_: GlobalMappingExceptionStatus) -> bool:
        match self.status:
            case GlobalMappingExceptionStatus.REQUESTED:
                match next_:
                    case GlobalMappingExceptionStatus.REVOKED | GlobalMappingExceptionStatus.EXPIRED:
                        return True
                return False
            case GlobalMappingExceptionStatus.GRANTED:
                return next_ == GlobalMappingExceptionStatus.REVOKED or next_ == GlobalMappingExceptionStatus.EXPIRED
            case GlobalMappingExceptionStatus.REVOKED:
                match next_:
                    case GlobalMappingExceptionStatus.EXPIRED:
                        return True
                return False
        return False

    def move_to(self, next_: GlobalMappingExceptionStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"global mapping exception {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code} / {self.title}"

    def projected_value(self) -> float:
        return round(float(self.bytes_scanned) - float(self.grace_days), 2)

    def copy(self) -> GlobalMappingException:
        return GlobalMappingException(
            code=self.code,
            title=self.title,
            dataset_id=self.dataset_id,
            bytes_scanned=self.bytes_scanned,
            grace_days=self.grace_days,
            freshness_hours=self.freshness_hours,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.title)


def new_global_mapping_exception(code: str, title: str) -> GlobalMappingException:
    """Starts a global mapping exception in status requested."""
    return GlobalMappingException(
        code=code,
        title=title,
        dataset_id="",
        bytes_scanned=0,
        grace_days=0,
        freshness_hours=0,
        status=GlobalMappingExceptionStatus.REQUESTED,
    )


class GlobalMappingExceptionRule(Protocol):
    """A rule a global mapping exception must pass. Check returns its problems, or none."""

    def check(self, item: GlobalMappingException) -> list[str]: ...


@dataclass
class GlobalMappingExceptionDatasetIdLengthRule:
    max_length: int

    def check(self, item: GlobalMappingException) -> list[str]:
        size = len(item.dataset_id)
        if size > self.max_length:
            return [f"dataset id is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class GlobalMappingExceptionGraceDaysRangeRule:
    min: int
    max: int

    def check(self, item: GlobalMappingException) -> list[str]:
        value = item.grace_days
        if value < self.min or value > self.max:
            return [f"grace days {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class GlobalMappingExceptionRequiredCodeRule:
    message: str

    def check(self, item: GlobalMappingException) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class GlobalMappingExceptionCodeLengthRule:
    max_length: int

    def check(self, item: GlobalMappingException) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class GlobalMappingExceptionValidator:
    """Runs every rule of a global mapping exception."""

    rules: list[GlobalMappingExceptionRule]

    def validate(self, item: GlobalMappingException) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: GlobalMappingException) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[GlobalMappingException]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_global_mapping_exception_validator() -> GlobalMappingExceptionValidator:
    return GlobalMappingExceptionValidator(
        rules=[GlobalMappingExceptionDatasetIdLengthRule(max_length=255), GlobalMappingExceptionGraceDaysRangeRule(min=16, max=86400), GlobalMappingExceptionRequiredCodeRule(message="global mapping exception needs an entry"), GlobalMappingExceptionCodeLengthRule(max_length=3600)],
    )


class GlobalMappingExceptionStore(Protocol):
    """Keeps global mapping exceptions by code."""

    def find(self, code: str) -> GlobalMappingException | None: ...

    def save(self, item: GlobalMappingException) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[GlobalMappingException]: ...


@dataclass
class MemoryGlobalMappingExceptionStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, GlobalMappingException]
    order: list[str]

    def find(self, code: str) -> GlobalMappingException | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: GlobalMappingException) -> None:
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

    def list(self) -> list[GlobalMappingException]:
        out: list[GlobalMappingException] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_global_mapping_exception_store() -> GlobalMappingExceptionStore:
    return MemoryGlobalMappingExceptionStore(items={}, order=[])


@dataclass
class CachedGlobalMappingExceptionStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryGlobalMappingExceptionStore
    entries: dict[str, GlobalMappingException]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> GlobalMappingException | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> GlobalMappingException | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: GlobalMappingException) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[GlobalMappingException]:
        return self.inner.list()


def new_cached_global_mapping_exception_store(
    inner: MemoryGlobalMappingExceptionStore,
    ttl: int,
    clock: Clock,
) -> GlobalMappingExceptionStore:
    return CachedGlobalMappingExceptionStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class GlobalMappingExceptionQuery:
    """Selects global mapping exceptions. Empty fields match all."""

    title: str
    min_grace_days: int
    statuses: list[str]
    limit: int

    def matches(self, item: GlobalMappingException) -> bool:
        if self.title != "" and normalize(item.title) != normalize(self.title):
            return False
        if item.grace_days < self.min_grace_days:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[GlobalMappingException]) -> list[GlobalMappingException]:
        matched: list[GlobalMappingException] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_global_mapping_exceptions(
    store: GlobalMappingExceptionStore,
    query: GlobalMappingExceptionQuery,
) -> list[GlobalMappingException]:
    return query.apply(store.list())


class GlobalMappingExceptionAdjuster(Protocol):
    """One step of the global mapping exception calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: GlobalMappingException, value: float) -> float: ...


@dataclass
class CapGlobalMappingExceptionAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: GlobalMappingException, value: float) -> float:
        return min(value, self.cap)


@dataclass
class GlobalMappingExceptionGraceDaysOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus grace days times {self.weight}"

    def adjust(self, item: GlobalMappingException, value: float) -> float:
        return value + float(item.grace_days) * self.weight


@dataclass
class RoundingGlobalMappingExceptionAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: GlobalMappingException, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class FlaggedGlobalMappingExceptionAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: GlobalMappingException, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class PercentGlobalMappingExceptionAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: GlobalMappingException, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class MinimumGlobalMappingExceptionAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: GlobalMappingException, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class GlobalMappingExceptionEngine:
    """Runs the global mapping exception steps in order and keeps a trace of each."""

    steps: list[GlobalMappingExceptionAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def price(self, item: GlobalMappingException) -> float:
        current = item.projected_value()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[GlobalMappingException]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.price(item)
        return results


def default_global_mapping_exception_engine(flags: Registry) -> GlobalMappingExceptionEngine:
    return GlobalMappingExceptionEngine(
        steps=[CapGlobalMappingExceptionAdjuster(cap=6621.0), GlobalMappingExceptionGraceDaysOffsetAdjuster(weight=0.15), RoundingGlobalMappingExceptionAdjuster(step=0.1), FlaggedGlobalMappingExceptionAdjuster(flags=flags, flag="global-mapping-exception-global", percent=6.7), PercentGlobalMappingExceptionAdjuster(percent=-8.0), MinimumGlobalMappingExceptionAdjuster(minimum=23.0)],
        trace=[],
        floor=4.7,
        ceiling=8976.3,
    )


@dataclass
class GlobalMappingExceptionDesk:
    """Moves global mapping exceptions through their life cycle and keeps a journal of what it did."""

    store: GlobalMappingExceptionStore
    validator: GlobalMappingExceptionValidator
    clock: Clock
    journal: list[str]
    engine: GlobalMappingExceptionEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def submit(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"global mapping exception {code} not found")
        self.validator.require_valid(item)
        item.move_to(GlobalMappingExceptionStatus.GRANTED)
        self.store.save(item)
        self._note(f"{code} is granted")

    def close(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"global mapping exception {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(GlobalMappingExceptionStatus.EXPIRED)
        self.store.save(item)
        self._note(f"{code} is expired: {reason}")

    def estimate(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"global mapping exception {code} not found")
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


def new_global_mapping_exception_desk(
    store: GlobalMappingExceptionStore,
    clock: Clock,
    flags: Registry,
) -> GlobalMappingExceptionDesk:
    return GlobalMappingExceptionDesk(
        store=store,
        validator=default_global_mapping_exception_validator(),
        clock=clock,
        journal=[],
        engine=default_global_mapping_exception_engine(flags),
    )


def classify_global_mapping_exception(score: float) -> str:
    """Names the band a global mapping exception score falls in."""
    if score < 43.0:
        return "high"
    if score < 70.9:
        return "minimal"
    if score < 87.2:
        return "critical"
    if score < 91.9:
        return "watch"
    return "ok"


def global_mapping_exception_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 97282.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 97282.0:
            break
        spent += amount
        accepted += 1
    return accepted

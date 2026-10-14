"""Join path exceptions: the record, its validation rules, stores, calculation, workflow, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import round_to
from acme_data.kit.text import normalize


class JoinPathExceptionStatus(StrEnum):
    """Where a join path exception is in its life cycle."""

    PROPOSED = "proposed"
    APPROVED = "approved"
    REJECTED = "rejected"
    WITHDRAWN = "withdrawn"


@dataclass
class JoinPathException:
    """One join path exception, with what the planners need to act on it."""

    code: str
    name: str
    limit: int
    budget: float
    pinned: bool
    rate: float
    status: JoinPathExceptionStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case JoinPathExceptionStatus.WITHDRAWN:
                return True
        return False

    def can_move_to(self, next_: JoinPathExceptionStatus) -> bool:
        match self.status:
            case JoinPathExceptionStatus.PROPOSED:
                return next_ == JoinPathExceptionStatus.APPROVED or next_ == JoinPathExceptionStatus.REJECTED
            case JoinPathExceptionStatus.APPROVED:
                match next_:
                    case JoinPathExceptionStatus.REJECTED:
                        return True
                return False
            case JoinPathExceptionStatus.REJECTED:
                match next_:
                    case JoinPathExceptionStatus.WITHDRAWN:
                        return True
                return False
        return False

    def move_to(self, next_: JoinPathExceptionStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"join path exception {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{'join path exception'} {self.code}"

    def weighted_load(self) -> float:
        return round(float(self.limit) + self.rate, 2)

    def copy(self) -> JoinPathException:
        return JoinPathException(
            code=self.code,
            name=self.name,
            limit=self.limit,
            budget=self.budget,
            pinned=self.pinned,
            rate=self.rate,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.name)


def new_join_path_exception(code: str, name: str) -> JoinPathException:
    """Starts a join path exception in status proposed."""
    return JoinPathException(
        code=code,
        name=name,
        limit=0,
        budget=0.0,
        pinned=False,
        rate=0.0,
        status=JoinPathExceptionStatus.PROPOSED,
    )


class JoinPathExceptionRule(Protocol):
    """A rule a join path exception must pass. Check returns its problems, or none."""

    def check(self, item: JoinPathException) -> list[str]: ...


@dataclass
class JoinPathExceptionRequiredNameRule:
    message: str

    def check(self, item: JoinPathException) -> list[str]:
        if item.name.strip() == "":
            return [self.message]
        return []


@dataclass
class JoinPathExceptionBudgetRangeRule:
    min: float
    max: float

    def check(self, item: JoinPathException) -> list[str]:
        value = item.budget
        if value < self.min or value > self.max:
            return [f"budget {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class JoinPathExceptionNameLengthRule:
    max_length: int

    def check(self, item: JoinPathException) -> list[str]:
        size = len(item.name)
        if size > self.max_length:
            return [f"name is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class JoinPathExceptionLimitRangeRule:
    min: int
    max: int

    def check(self, item: JoinPathException) -> list[str]:
        value = item.limit
        if value < self.min or value > self.max:
            return [f"limit {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class JoinPathExceptionRateRangeRule:
    min: float
    max: float

    def check(self, item: JoinPathException) -> list[str]:
        value = item.rate
        if value < self.min or value > self.max:
            return [f"rate {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class JoinPathExceptionCodePrefixRule:
    prefix: str

    def check(self, item: JoinPathException) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class JoinPathExceptionValidator:
    """Runs every rule of a join path exception."""

    rules: list[JoinPathExceptionRule]

    def validate(self, item: JoinPathException) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: JoinPathException) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[JoinPathException]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_join_path_exception_validator() -> JoinPathExceptionValidator:
    return JoinPathExceptionValidator(
        rules=[JoinPathExceptionRequiredNameRule(message="join path exception needs this field"), JoinPathExceptionBudgetRangeRule(min=3.0, max=3919.6), JoinPathExceptionNameLengthRule(max_length=1000), JoinPathExceptionLimitRangeRule(min=32, max=32), JoinPathExceptionRateRangeRule(min=7.8, max=2996.7), JoinPathExceptionCodePrefixRule(prefix="Q")],
    )


class JoinPathExceptionStore(Protocol):
    """Keeps join path exceptions by code."""

    def find(self, code: str) -> JoinPathException | None: ...

    def save(self, item: JoinPathException) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[JoinPathException]: ...


@dataclass
class MemoryJoinPathExceptionStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, JoinPathException]
    order: list[str]

    def find(self, code: str) -> JoinPathException | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: JoinPathException) -> None:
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

    def list(self) -> list[JoinPathException]:
        out: list[JoinPathException] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_join_path_exception_store() -> JoinPathExceptionStore:
    return MemoryJoinPathExceptionStore(items={}, order=[])


@dataclass
class CachedJoinPathExceptionStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryJoinPathExceptionStore
    entries: dict[str, JoinPathException]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> JoinPathException | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> JoinPathException | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: JoinPathException) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[JoinPathException]:
        return self.inner.list()


def new_cached_join_path_exception_store(
    inner: MemoryJoinPathExceptionStore,
    ttl: int,
    clock: Clock,
) -> JoinPathExceptionStore:
    return CachedJoinPathExceptionStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class JoinPathExceptionQuery:
    """Selects join path exceptions. Empty fields match all."""

    name: str
    min_budget: float
    statuses: list[str]
    limit: int

    def matches(self, item: JoinPathException) -> bool:
        if self.name != "" and normalize(item.name) != normalize(self.name):
            return False
        if item.budget < self.min_budget:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[JoinPathException]) -> list[JoinPathException]:
        matched: list[JoinPathException] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_join_path_exceptions(
    store: JoinPathExceptionStore,
    query: JoinPathExceptionQuery,
) -> list[JoinPathException]:
    return query.apply(store.list())


class JoinPathExceptionAdjuster(Protocol):
    """One step of the join path exception calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: JoinPathException, value: float) -> float: ...


@dataclass
class PercentJoinPathExceptionAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: JoinPathException, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class RoundingJoinPathExceptionAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: JoinPathException, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class NameJoinPathExceptionAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by name"

    def adjust(self, item: JoinPathException, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class FlaggedJoinPathExceptionAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: JoinPathException, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class JoinPathExceptionEngine:
    """Runs the join path exception steps in order and keeps a trace of each."""

    steps: list[JoinPathExceptionAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def compute(self, item: JoinPathException) -> float:
        current = item.weighted_load()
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

    def evaluate_all(self, items: list[JoinPathException]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.compute(item)
        return results


def default_join_path_exception_engine(flags: Registry) -> JoinPathExceptionEngine:
    return JoinPathExceptionEngine(
        steps=[PercentJoinPathExceptionAdjuster(percent=-13.7), RoundingJoinPathExceptionAdjuster(step=0.25), NameJoinPathExceptionAdjuster(factors={"west": 1.14, "central": 0.76, "online": 0.75}), FlaggedJoinPathExceptionAdjuster(flags=flags, flag="join-path-exception-seasonal", percent=4.7)],
        trace=[],
        floor=3.2,
        ceiling=5942.7,
    )


@dataclass
class JoinPathExceptionWorkflow:
    """Moves join path exceptions through their life cycle and keeps a journal of what it did."""

    store: JoinPathExceptionStore
    validator: JoinPathExceptionValidator
    clock: Clock
    journal: list[str]
    engine: JoinPathExceptionEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def open(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"join path exception {code} not found")
        self.validator.require_valid(item)
        item.move_to(JoinPathExceptionStatus.APPROVED)
        self.store.save(item)
        self._note(f"{code} is approved")

    def close(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"join path exception {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(JoinPathExceptionStatus.WITHDRAWN)
        self.store.save(item)
        self._note(f"{code} is withdrawn: {reason}")

    def quote(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"join path exception {code} not found")
        result = self.engine.compute(item)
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


def new_join_path_exception_workflow(
    store: JoinPathExceptionStore,
    clock: Clock,
    flags: Registry,
) -> JoinPathExceptionWorkflow:
    return JoinPathExceptionWorkflow(
        store=store,
        validator=default_join_path_exception_validator(),
        clock=clock,
        journal=[],
        engine=default_join_path_exception_engine(flags),
    )


def join_path_exception_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 60:
        return 0
    return span // 60


def join_path_exception_bucket(value: float) -> str:
    lower = round_to(value - 5.0, 10.0)
    return f"{lower}-{lower + 10.0}"

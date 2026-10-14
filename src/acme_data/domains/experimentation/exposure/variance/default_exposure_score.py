"""Default exposure scores: the record, its validation rules, stores, calculation, workflow, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp_float, round_to
from acme_data.kit.text import normalize


class DefaultExposureScoreStatus(StrEnum):
    """Where a default exposure score is in its life cycle."""

    PROPOSED = "proposed"
    APPROVED = "approved"
    REJECTED = "rejected"
    WITHDRAWN = "withdrawn"


@dataclass
class DefaultExposureScore:
    """The record of a default exposure score and its current status."""

    code: str
    title: str
    minimum: float
    maximum: float
    checksum: str
    capacity: int
    dataset_id: str
    column: str
    status: DefaultExposureScoreStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case DefaultExposureScoreStatus.WITHDRAWN:
                return True
        return False

    def can_move_to(self, next_: DefaultExposureScoreStatus) -> bool:
        match self.status:
            case DefaultExposureScoreStatus.PROPOSED:
                match next_:
                    case DefaultExposureScoreStatus.APPROVED:
                        return True
                return False
            case DefaultExposureScoreStatus.APPROVED:
                match next_:
                    case DefaultExposureScoreStatus.REJECTED:
                        return True
                return False
            case DefaultExposureScoreStatus.REJECTED:
                return next_ == DefaultExposureScoreStatus.WITHDRAWN
        return False

    def move_to(self, next_: DefaultExposureScoreStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"default exposure score {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code} / {self.title}"

    def net_value(self) -> float:
        return round(self.minimum + float(self.capacity), 2)

    def copy(self) -> DefaultExposureScore:
        return DefaultExposureScore(
            code=self.code,
            title=self.title,
            minimum=self.minimum,
            maximum=self.maximum,
            checksum=self.checksum,
            capacity=self.capacity,
            dataset_id=self.dataset_id,
            column=self.column,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.title)


def new_default_exposure_score(code: str, title: str) -> DefaultExposureScore:
    """Starts a default exposure score in status proposed."""
    return DefaultExposureScore(
        code=code,
        title=title,
        minimum=0.0,
        maximum=0.0,
        checksum="",
        capacity=0,
        dataset_id="",
        column="",
        status=DefaultExposureScoreStatus.PROPOSED,
    )


class DefaultExposureScoreRule(Protocol):
    """A rule a default exposure score must pass. Check returns its problems, or none."""

    def check(self, item: DefaultExposureScore) -> list[str]: ...


@dataclass
class DefaultExposureScoreMaximumRangeRule:
    min: float
    max: float

    def check(self, item: DefaultExposureScore) -> list[str]:
        value = item.maximum
        if value < self.min or value > self.max:
            return [f"maximum {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class DefaultExposureScoreCodeLengthRule:
    max_length: int

    def check(self, item: DefaultExposureScore) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class DefaultExposureScoreRequiredCodeRule:
    message: str

    def check(self, item: DefaultExposureScore) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class DefaultExposureScoreAllowedChecksumRule:
    allowed: list[str]

    def check(self, item: DefaultExposureScore) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.checksum) in self.allowed:
            return [f"checksum {item.checksum} is expired"]
        return []


@dataclass
class DefaultExposureScoreValidator:
    """Runs every rule of a default exposure score."""

    rules: list[DefaultExposureScoreRule]

    def validate(self, item: DefaultExposureScore) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: DefaultExposureScore) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[DefaultExposureScore]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_default_exposure_score_validator() -> DefaultExposureScoreValidator:
    return DefaultExposureScoreValidator(
        rules=[DefaultExposureScoreMaximumRangeRule(min=8.1, max=1997.3), DefaultExposureScoreCodeLengthRule(max_length=86400), DefaultExposureScoreRequiredCodeRule(message="default exposure score needs this field"), DefaultExposureScoreAllowedChecksumRule(allowed=["scheduled"])],
    )


class DefaultExposureScoreStore(Protocol):
    """Keeps default exposure scores by code."""

    def find(self, code: str) -> DefaultExposureScore | None: ...

    def save(self, item: DefaultExposureScore) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[DefaultExposureScore]: ...


@dataclass
class MemoryDefaultExposureScoreStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, DefaultExposureScore]
    order: list[str]

    def find(self, code: str) -> DefaultExposureScore | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: DefaultExposureScore) -> None:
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

    def list(self) -> list[DefaultExposureScore]:
        out: list[DefaultExposureScore] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_default_exposure_score_store() -> DefaultExposureScoreStore:
    return MemoryDefaultExposureScoreStore(items={}, order=[])


@dataclass
class CachedDefaultExposureScoreStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryDefaultExposureScoreStore
    entries: dict[str, DefaultExposureScore]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> DefaultExposureScore | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> DefaultExposureScore | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: DefaultExposureScore) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[DefaultExposureScore]:
        return self.inner.list()


def new_cached_default_exposure_score_store(
    inner: MemoryDefaultExposureScoreStore,
    ttl: int,
    clock: Clock,
) -> DefaultExposureScoreStore:
    return CachedDefaultExposureScoreStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class DefaultExposureScoreQuery:
    """Selects default exposure scores. Empty fields match all."""

    title: str
    min_capacity: int
    statuses: list[str]
    limit: int

    def matches(self, item: DefaultExposureScore) -> bool:
        if self.title != "" and normalize(item.title) != normalize(self.title):
            return False
        if item.capacity < self.min_capacity:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[DefaultExposureScore]) -> list[DefaultExposureScore]:
        matched: list[DefaultExposureScore] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_default_exposure_scores(
    store: DefaultExposureScoreStore,
    query: DefaultExposureScoreQuery,
) -> list[DefaultExposureScore]:
    return query.apply(store.list())


class DefaultExposureScoreFactor(Protocol):
    """One step of the default exposure score calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: DefaultExposureScore, value: float) -> float: ...


@dataclass
class FlaggedDefaultExposureScoreAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: DefaultExposureScore, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class TitleDefaultExposureScoreAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by title"

    def adjust(self, item: DefaultExposureScore, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class DefaultExposureScoreCapacityOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus capacity times {self.weight}"

    def adjust(self, item: DefaultExposureScore, value: float) -> float:
        return value + float(item.capacity) * self.weight


@dataclass
class TieredDefaultExposureScoreAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: DefaultExposureScore, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class MinimumDefaultExposureScoreAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: DefaultExposureScore, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class PercentDefaultExposureScoreAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: DefaultExposureScore, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class DefaultExposureScoreEngine:
    """Runs the default exposure score steps in order and keeps a trace of each."""

    steps: list[DefaultExposureScoreFactor]
    trace: list[str]
    floor: float
    ceiling: float

    def compute(self, item: DefaultExposureScore) -> float:
        current = item.net_value()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[DefaultExposureScore]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.compute(item)
        return results


def default_default_exposure_score_engine(flags: Registry) -> DefaultExposureScoreEngine:
    return DefaultExposureScoreEngine(
        steps=[FlaggedDefaultExposureScoreAdjuster(flags=flags, flag="default-exposure-score-batched", percent=1.2), TitleDefaultExposureScoreAdjuster(factors={"west": 1.1, "retail": 1.39, "north": 0.82}), DefaultExposureScoreCapacityOffsetAdjuster(weight=1.45), TieredDefaultExposureScoreAdjuster(bounds=[1494.0, 2761.0, 3506.0, 8198.0], rates=[1.01, 0.9, 0.94, 1.11]), MinimumDefaultExposureScoreAdjuster(minimum=38.6), PercentDefaultExposureScoreAdjuster(percent=-21.6)],
        trace=[],
        floor=1.8,
        ceiling=57453.3,
    )


@dataclass
class DefaultExposureScoreCoordinator:
    """Moves default exposure scores through their life cycle and keeps a journal of what it did."""

    store: DefaultExposureScoreStore
    validator: DefaultExposureScoreValidator
    clock: Clock
    journal: list[str]
    engine: DefaultExposureScoreEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def submit(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"default exposure score {code} not found")
        self.validator.require_valid(item)
        item.move_to(DefaultExposureScoreStatus.APPROVED)
        self.store.save(item)
        self._note(f"{code} is approved")

    def close(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"default exposure score {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(DefaultExposureScoreStatus.WITHDRAWN)
        self.store.save(item)
        self._note(f"{code} is withdrawn: {reason}")

    def estimate(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"default exposure score {code} not found")
        result = self.engine.compute(item)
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


def new_default_exposure_score_coordinator(
    store: DefaultExposureScoreStore,
    clock: Clock,
    flags: Registry,
) -> DefaultExposureScoreCoordinator:
    return DefaultExposureScoreCoordinator(
        store=store,
        validator=default_default_exposure_score_validator(),
        clock=clock,
        journal=[],
        engine=default_default_exposure_score_engine(flags),
    )


def default_exposure_score_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 30592.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 30592.0:
            break
        spent += amount
        accepted += 1
    return accepted


def default_exposure_score_bucket(value: float) -> str:
    lower = round_to(value - 50.0, 100.0)
    return f"{lower}-{lower + 100.0}"

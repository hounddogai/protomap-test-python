"""Capped classification scores: the record, its validation rules, stores, calculation, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp, clamp_float, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize


class CappedClassificationScoreStatus(StrEnum):
    """Where a capped classification score is in its life cycle."""

    PLANNED = "planned"
    SCHEDULED = "scheduled"
    IN_PROGRESS = "in_progress"
    COMPLETED = "completed"
    CANCELLED = "cancelled"


@dataclass
class CappedClassificationScore:
    """The record of a capped classification score and its current status."""

    code: str
    label: str
    country: str
    timezone: str
    owner_id: str
    score: float
    status: CappedClassificationScoreStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case CappedClassificationScoreStatus.CANCELLED:
                return True
        return False

    def can_move_to(self, next_: CappedClassificationScoreStatus) -> bool:
        match self.status:
            case CappedClassificationScoreStatus.PLANNED:
                return next_ == CappedClassificationScoreStatus.SCHEDULED or next_ == CappedClassificationScoreStatus.COMPLETED
            case CappedClassificationScoreStatus.SCHEDULED:
                return next_ == CappedClassificationScoreStatus.COMPLETED or next_ == CappedClassificationScoreStatus.CANCELLED
            case CappedClassificationScoreStatus.IN_PROGRESS:
                return next_ == CappedClassificationScoreStatus.COMPLETED
            case CappedClassificationScoreStatus.COMPLETED:
                return next_ == CappedClassificationScoreStatus.CANCELLED
        return False

    def move_to(self, next_: CappedClassificationScoreStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"capped classification score {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{self.code} [{self.label}]"

    def measured_value(self) -> float:
        return self.score

    def copy(self) -> CappedClassificationScore:
        return CappedClassificationScore(
            code=self.code,
            label=self.label,
            country=self.country,
            timezone=self.timezone,
            owner_id=self.owner_id,
            score=self.score,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.country)


def new_capped_classification_score(code: str, label: str) -> CappedClassificationScore:
    """Starts a capped classification score in status planned."""
    return CappedClassificationScore(
        code=code,
        label=label,
        country="",
        timezone="",
        owner_id="",
        score=0.0,
        status=CappedClassificationScoreStatus.PLANNED,
    )


class CappedClassificationScoreRule(Protocol):
    """A rule a capped classification score must pass. Check returns its problems, or none."""

    def check(self, item: CappedClassificationScore) -> list[str]: ...


@dataclass
class CappedClassificationScoreTimezoneLengthRule:
    max_length: int

    def check(self, item: CappedClassificationScore) -> list[str]:
        size = len(item.timezone)
        if size > self.max_length:
            return [f"timezone is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class CappedClassificationScoreLabelLengthRule:
    max_length: int

    def check(self, item: CappedClassificationScore) -> list[str]:
        size = len(item.label)
        if size > self.max_length:
            return [f"label is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class CappedClassificationScoreRequiredTimezoneRule:
    message: str

    def check(self, item: CappedClassificationScore) -> list[str]:
        if item.timezone.strip() == "":
            return [self.message]
        return []


@dataclass
class CappedClassificationScoreScoreRangeRule:
    min: float
    max: float

    def check(self, item: CappedClassificationScore) -> list[str]:
        value = item.score
        problems: list[str] = []
        if value < self.min:
            problems.append(f"score {value} is below {self.min}")
        if value > self.max:
            problems.append(f"score {value} is above {self.max}")
        return problems


@dataclass
class CappedClassificationScoreRequiredCodeRule:
    message: str

    def check(self, item: CappedClassificationScore) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class CappedClassificationScoreRequiredCountryRule:
    message: str

    def check(self, item: CappedClassificationScore) -> list[str]:
        if item.country.strip() == "":
            return [self.message]
        return []


@dataclass
class CappedClassificationScoreValidator:
    """Runs every rule of a capped classification score."""

    rules: list[CappedClassificationScoreRule]

    def validate(self, item: CappedClassificationScore) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: CappedClassificationScore) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[CappedClassificationScore]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_capped_classification_score_validator() -> CappedClassificationScoreValidator:
    return CappedClassificationScoreValidator(
        rules=[CappedClassificationScoreTimezoneLengthRule(max_length=86400), CappedClassificationScoreLabelLengthRule(max_length=3600), CappedClassificationScoreRequiredTimezoneRule(message="capped classification score needs an entry"), CappedClassificationScoreScoreRangeRule(min=4.0, max=4903.0), CappedClassificationScoreRequiredCodeRule(message="capped classification score needs this field"), CappedClassificationScoreRequiredCountryRule(message="capped classification score needs this field")],
    )


class CappedClassificationScoreStore(Protocol):
    """Keeps capped classification scores by code."""

    def find(self, code: str) -> CappedClassificationScore | None: ...

    def save(self, item: CappedClassificationScore) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[CappedClassificationScore]: ...


@dataclass
class MemoryCappedClassificationScoreStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, CappedClassificationScore]
    order: list[str]

    def find(self, code: str) -> CappedClassificationScore | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: CappedClassificationScore) -> None:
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

    def list(self) -> list[CappedClassificationScore]:
        out: list[CappedClassificationScore] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_capped_classification_score_store() -> CappedClassificationScoreStore:
    return MemoryCappedClassificationScoreStore(items={}, order=[])


@dataclass
class CachedCappedClassificationScoreStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryCappedClassificationScoreStore
    entries: dict[str, CappedClassificationScore]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> CappedClassificationScore | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> CappedClassificationScore | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: CappedClassificationScore) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[CappedClassificationScore]:
        return self.inner.list()


def new_cached_capped_classification_score_store(
    inner: MemoryCappedClassificationScoreStore,
    ttl: int,
    clock: Clock,
) -> CappedClassificationScoreStore:
    return CachedCappedClassificationScoreStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class CappedClassificationScoreQuery:
    """Selects capped classification scores. Empty fields match all."""

    country: str
    min_score: float
    statuses: list[str]
    limit: int

    def matches(self, item: CappedClassificationScore) -> bool:
        if self.country != "" and normalize(item.country) != normalize(self.country):
            return False
        if item.score < self.min_score:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[CappedClassificationScore]) -> list[CappedClassificationScore]:
        matched: list[CappedClassificationScore] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_capped_classification_scores(
    store: CappedClassificationScoreStore,
    query: CappedClassificationScoreQuery,
) -> list[CappedClassificationScore]:
    return query.apply(store.list())


class CappedClassificationScoreFactor(Protocol):
    """One step of the capped classification score calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: CappedClassificationScore, value: float) -> float: ...


@dataclass
class FlaggedCappedClassificationScoreAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: CappedClassificationScore, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class PercentCappedClassificationScoreAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: CappedClassificationScore, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class RoundingCappedClassificationScoreAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: CappedClassificationScore, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class CountryCappedClassificationScoreAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by country"

    def adjust(self, item: CappedClassificationScore, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class CappedClassificationScoreScoreOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus score times {self.weight}"

    def adjust(self, item: CappedClassificationScore, value: float) -> float:
        return value + item.score * self.weight


@dataclass
class MinimumCappedClassificationScoreAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: CappedClassificationScore, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class CappedClassificationScoreEngine:
    """Runs the capped classification score steps in order and keeps a trace of each."""

    steps: list[CappedClassificationScoreFactor]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: CappedClassificationScore) -> float:
        current = item.measured_value()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[CappedClassificationScore]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_capped_classification_score_engine(flags: Registry) -> CappedClassificationScoreEngine:
    return CappedClassificationScoreEngine(
        steps=[FlaggedCappedClassificationScoreAdjuster(flags=flags, flag="capped-classification-score-lenient", percent=6.5), PercentCappedClassificationScoreAdjuster(percent=21.6), RoundingCappedClassificationScoreAdjuster(step=0.05), CountryCappedClassificationScoreAdjuster(factors={"online": 1.33}), CappedClassificationScoreScoreOffsetAdjuster(weight=0.35), MinimumCappedClassificationScoreAdjuster(minimum=10.3)],
        trace=[],
        floor=3.0,
        ceiling=9644.1,
    )


def probe_capped_classification_score() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("capped-classification-score")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 2)
    except ValueError:
        return -1
    calls += used
    return calls


def capped_classification_score_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 9)) * 1.59
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def normalize_capped_classification_score_code(code: str) -> str:
    """Puts a capped classification score code in its canonical CCS- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("CCS-"):
        return clean
    return f"CCS-{clean.replace(' ', '-')}"


def capped_classification_score_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 65666.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 65666.0:
            break
        spent += amount
        accepted += 1
    return accepted

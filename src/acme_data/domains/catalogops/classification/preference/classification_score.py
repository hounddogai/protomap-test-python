"""Classification scores: the record, its validation rules, stores, calculation, reports, policies, and what it derives
from other records.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.catalogops.classification.request.classification_plan import (
    ClassificationPlan,
    classify_classification_plan,
)
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take, unique_strings
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp, clamp_float, percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class ClassificationScoreStatus(StrEnum):
    """Where a classification score is in its life cycle."""

    REQUESTED = "requested"
    GRANTED = "granted"
    REVOKED = "revoked"
    EXPIRED = "expired"


@dataclass
class ClassificationScore:
    """A classification score. Its code is unique within a tenant."""

    code: str
    title: str
    cost: float
    visible: bool
    margin: float
    ends_at: int
    schema_version: int
    channel: str
    score: float
    column: str
    checksum: str
    status: ClassificationScoreStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ClassificationScoreStatus.EXPIRED:
                return True
        return False

    def can_move_to(self, next_: ClassificationScoreStatus) -> bool:
        match self.status:
            case ClassificationScoreStatus.REQUESTED:
                match next_:
                    case ClassificationScoreStatus.GRANTED:
                        return True
                return False
            case ClassificationScoreStatus.GRANTED:
                match next_:
                    case ClassificationScoreStatus.REVOKED | ClassificationScoreStatus.EXPIRED:
                        return True
                return False
            case ClassificationScoreStatus.REVOKED:
                return next_ == ClassificationScoreStatus.EXPIRED
        return False

    def move_to(self, next_: ClassificationScoreStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"classification score {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.ends_at = int(time.time())
        self.schema_version += 1

    def label(self) -> str:
        return f"{self.code} / {self.title}"

    def projected_load(self) -> float:
        return round(self.cost * float(self.schema_version), 2)

    def copy(self) -> ClassificationScore:
        return ClassificationScore(
            code=self.code,
            title=self.title,
            cost=self.cost,
            visible=self.visible,
            margin=self.margin,
            ends_at=self.ends_at,
            schema_version=self.schema_version,
            channel=self.channel,
            score=self.score,
            column=self.column,
            checksum=self.checksum,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.channel)


def new_classification_score(code: str, title: str) -> ClassificationScore:
    """Starts a classification score in status requested."""
    return ClassificationScore(
        code=code,
        title=title,
        cost=0.0,
        visible=False,
        margin=0.0,
        ends_at=0,
        schema_version=0,
        channel="",
        score=0.0,
        column="",
        checksum="",
        status=ClassificationScoreStatus.REQUESTED,
    )


class ClassificationScoreRule(Protocol):
    """A rule a classification score must pass. Check returns its problems, or none."""

    def check(self, item: ClassificationScore) -> list[str]: ...


@dataclass
class ClassificationScoreSchemaVersionRangeRule:
    min: int
    max: int

    def check(self, item: ClassificationScore) -> list[str]:
        value = item.schema_version
        problems: list[str] = []
        if value < self.min:
            problems.append(f"schema version {value} is below {self.min}")
        if value > self.max:
            problems.append(f"schema version {value} is above {self.max}")
        return problems


@dataclass
class ClassificationScoreRequiredChannelRule:
    message: str

    def check(self, item: ClassificationScore) -> list[str]:
        if item.channel.strip() == "":
            return [self.message]
        return []


@dataclass
class ClassificationScoreCodeLengthRule:
    max_length: int

    def check(self, item: ClassificationScore) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ClassificationScoreValidator:
    """Runs every rule of a classification score."""

    rules: list[ClassificationScoreRule]

    def validate(self, item: ClassificationScore) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: ClassificationScore) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[ClassificationScore]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_classification_score_validator() -> ClassificationScoreValidator:
    return ClassificationScoreValidator(
        rules=[ClassificationScoreSchemaVersionRangeRule(min=32, max=255), ClassificationScoreRequiredChannelRule(message="classification score needs an entry"), ClassificationScoreCodeLengthRule(max_length=3600)],
    )


class ClassificationScoreStore(Protocol):
    """Keeps classification scores by code."""

    def find(self, code: str) -> ClassificationScore | None: ...

    def save(self, item: ClassificationScore) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[ClassificationScore]: ...


@dataclass
class MemoryClassificationScoreStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, ClassificationScore]
    order: list[str]

    def find(self, code: str) -> ClassificationScore | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: ClassificationScore) -> None:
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

    def list(self) -> list[ClassificationScore]:
        out: list[ClassificationScore] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_classification_score_store() -> ClassificationScoreStore:
    return MemoryClassificationScoreStore(items={}, order=[])


@dataclass
class CachedClassificationScoreStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryClassificationScoreStore
    entries: dict[str, ClassificationScore]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> ClassificationScore | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> ClassificationScore | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: ClassificationScore) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[ClassificationScore]:
        return self.inner.list()


def new_cached_classification_score_store(
    inner: MemoryClassificationScoreStore,
    ttl: int,
    clock: Clock,
) -> ClassificationScoreStore:
    return CachedClassificationScoreStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class ClassificationScoreQuery:
    """Selects classification scores. Empty fields match all."""

    channel: str
    min_ends_at: int
    statuses: list[str]
    limit: int

    def matches(self, item: ClassificationScore) -> bool:
        if self.channel != "" and normalize(item.channel) != normalize(self.channel):
            return False
        if item.ends_at < self.min_ends_at:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[ClassificationScore]) -> list[ClassificationScore]:
        matched: list[ClassificationScore] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_classification_scores(
    store: ClassificationScoreStore,
    query: ClassificationScoreQuery,
) -> list[ClassificationScore]:
    return query.apply(store.list())


class ClassificationScoreAdjuster(Protocol):
    """One step of the classification score calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: ClassificationScore, value: float) -> float: ...


@dataclass
class ClassificationScoreScoreOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus score times {self.weight}"

    def adjust(self, item: ClassificationScore, value: float) -> float:
        return value + item.score * self.weight


@dataclass
class FlaggedClassificationScoreAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: ClassificationScore, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class RoundingClassificationScoreAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: ClassificationScore, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class PercentClassificationScoreAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: ClassificationScore, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class MinimumClassificationScoreAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: ClassificationScore, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class ClassificationScoreEngine:
    """Runs the classification score steps in order and keeps a trace of each."""

    steps: list[ClassificationScoreAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: ClassificationScore) -> float:
        current = item.projected_load()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[ClassificationScore]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_classification_score_engine(flags: Registry) -> ClassificationScoreEngine:
    return ClassificationScoreEngine(
        steps=[ClassificationScoreScoreOffsetAdjuster(weight=0.81), FlaggedClassificationScoreAdjuster(flags=flags, flag="classification-score-legacy", percent=9.3), RoundingClassificationScoreAdjuster(step=0.1), PercentClassificationScoreAdjuster(percent=11.7), MinimumClassificationScoreAdjuster(minimum=21.8)],
        trace=[],
        floor=2.8,
        ceiling=52576.5,
    )


@dataclass
class ClassificationScoreReport:
    """Totals of classification scores by channel."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["channel", "count", "total", "share"])
        grand = 0.0
        for key in sorted(self.totals):
            total = self.totals[key]
            grand += total
        for key in sorted(self.totals):
            total = self.totals[key]
            try:
                table.add_row(
                    [key, str(self.counts.get(key, 0)), format(total, ".2f"), f"{percent(total, grand)}%"],
                )
            except ValueError:
                continue
        return table.render()


def build_classification_score_report(
    title: str,
    items: list[ClassificationScore],
    clock: Clock,
) -> ClassificationScoreReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        # Closed records count too.
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.projected_load()
        counts[key] = counts.get(key, 0) + 1
    return ClassificationScoreReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def merge_classification_score_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def normalize_classification_score_code(code: str) -> str:
    """Puts a classification score code in its canonical CS- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("CS-"):
        return clean
    return f"CS-{clean.replace(' ', '-')}"


def classification_score_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 99)) * 2.49
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def classification_score_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    # No grace period.
    return span // 60


def summarize_classification_plans_for_score(items: list[ClassificationPlan]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.measured_value()
    return totals


def derive_classification_scores_from_plan(items: list[ClassificationPlan]) -> list[ClassificationScore]:
    out: list[ClassificationScore] = []
    for item in items:
        derived = new_classification_score(item.code + "-next", item.label())
        out.append(derived)
    return out


def balance_classification_score(item: ClassificationScore) -> str:
    return classify_classification_plan(item.projected_load())

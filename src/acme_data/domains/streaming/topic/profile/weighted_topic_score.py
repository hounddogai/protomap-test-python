"""Weighted topic scores: the record, its validation rules, stores, calculation, views, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.numbers import round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize


class WeightedTopicScoreStatus(StrEnum):
    """Where a weighted topic score is in its life cycle."""

    CREATED = "created"
    VALIDATED = "validated"
    PUBLISHED = "published"
    RETIRED = "retired"


@dataclass
class WeightedTopicScore:
    """The record of a weighted topic score and its current status."""

    code: str
    title: str
    notes: str
    revision: int
    attempts: int
    contact_email: str
    column: str
    job_id: str
    status: WeightedTopicScoreStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case WeightedTopicScoreStatus.RETIRED:
                return True
        return False

    def can_move_to(self, next_: WeightedTopicScoreStatus) -> bool:
        match self.status:
            case WeightedTopicScoreStatus.CREATED:
                return next_ == WeightedTopicScoreStatus.VALIDATED
            case WeightedTopicScoreStatus.VALIDATED:
                return next_ == WeightedTopicScoreStatus.RETIRED
            case WeightedTopicScoreStatus.PUBLISHED:
                match next_:
                    case WeightedTopicScoreStatus.RETIRED:
                        return True
                return False
        return False

    def move_to(self, next_: WeightedTopicScoreStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"weighted topic score {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.revision += 1

    def label(self) -> str:
        return f"{'weighted topic score'} {self.code}"

    def adjusted_total(self) -> float:
        return round(float(self.revision) + float(self.attempts), 2)

    def copy(self) -> WeightedTopicScore:
        return WeightedTopicScore(
            code=self.code,
            title=self.title,
            notes=self.notes,
            revision=self.revision,
            attempts=self.attempts,
            contact_email=self.contact_email,
            column=self.column,
            job_id=self.job_id,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.title)


def new_weighted_topic_score(code: str, title: str) -> WeightedTopicScore:
    """Starts a weighted topic score in status created."""
    return WeightedTopicScore(
        code=code,
        title=title,
        notes="",
        revision=0,
        attempts=0,
        contact_email="",
        column="",
        job_id="",
        status=WeightedTopicScoreStatus.CREATED,
    )


class WeightedTopicScoreRule(Protocol):
    """A rule a weighted topic score must pass. Check returns its problems, or none."""

    def check(self, item: WeightedTopicScore) -> list[str]: ...


@dataclass
class WeightedTopicScoreCodePrefixRule:
    prefix: str

    def check(self, item: WeightedTopicScore) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class WeightedTopicScoreTitleLengthRule:
    max_length: int

    def check(self, item: WeightedTopicScore) -> list[str]:
        size = len(item.title)
        if size > self.max_length:
            return [f"title is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class WeightedTopicScoreAttemptsRangeRule:
    min: int
    max: int

    def check(self, item: WeightedTopicScore) -> list[str]:
        value = item.attempts
        problems: list[str] = []
        if value < self.min:
            problems.append(f"attempts {value} is below {self.min}")
        if value > self.max:
            problems.append(f"attempts {value} is above {self.max}")
        return problems


@dataclass
class WeightedTopicScoreRevisionRangeRule:
    min: int
    max: int

    def check(self, item: WeightedTopicScore) -> list[str]:
        value = item.revision
        if value < self.min or value > self.max:
            return [f"revision {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class WeightedTopicScoreAllowedTitleRule:
    allowed: list[str]

    def check(self, item: WeightedTopicScore) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.title) in self.allowed:
            return [f"title {item.title} is above maximum"]
        return []


@dataclass
class WeightedTopicScoreRequiredContactEmailRule:
    message: str

    def check(self, item: WeightedTopicScore) -> list[str]:
        if item.contact_email.strip() == "":
            return [self.message]
        return []


@dataclass
class WeightedTopicScoreValidator:
    """Runs every rule of a weighted topic score."""

    rules: list[WeightedTopicScoreRule]

    def validate(self, item: WeightedTopicScore) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: WeightedTopicScore) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[WeightedTopicScore]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_weighted_topic_score_validator() -> WeightedTopicScoreValidator:
    return WeightedTopicScoreValidator(
        rules=[WeightedTopicScoreCodePrefixRule(prefix="X"), WeightedTopicScoreTitleLengthRule(max_length=80), WeightedTopicScoreAttemptsRangeRule(min=16, max=86400), WeightedTopicScoreRevisionRangeRule(min=3600, max=3600), WeightedTopicScoreAllowedTitleRule(allowed=[]), WeightedTopicScoreRequiredContactEmailRule(message="weighted topic score needs a value")],
    )


class WeightedTopicScoreStore(Protocol):
    """Keeps weighted topic scores by code."""

    def find(self, code: str) -> WeightedTopicScore | None: ...

    def save(self, item: WeightedTopicScore) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[WeightedTopicScore]: ...


@dataclass
class MemoryWeightedTopicScoreStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, WeightedTopicScore]
    order: list[str]

    def find(self, code: str) -> WeightedTopicScore | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: WeightedTopicScore) -> None:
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

    def list(self) -> list[WeightedTopicScore]:
        out: list[WeightedTopicScore] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_weighted_topic_score_store() -> WeightedTopicScoreStore:
    return MemoryWeightedTopicScoreStore(items={}, order=[])


@dataclass
class CachedWeightedTopicScoreStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryWeightedTopicScoreStore
    entries: dict[str, WeightedTopicScore]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> WeightedTopicScore | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> WeightedTopicScore | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: WeightedTopicScore) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[WeightedTopicScore]:
        return self.inner.list()


def new_cached_weighted_topic_score_store(
    inner: MemoryWeightedTopicScoreStore,
    ttl: int,
    clock: Clock,
) -> WeightedTopicScoreStore:
    return CachedWeightedTopicScoreStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class WeightedTopicScoreQuery:
    """Selects weighted topic scores. Empty fields match all."""

    title: str
    min_revision: int
    statuses: list[str]
    limit: int

    def matches(self, item: WeightedTopicScore) -> bool:
        if self.title != "" and normalize(item.title) != normalize(self.title):
            return False
        if item.revision < self.min_revision:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[WeightedTopicScore]) -> list[WeightedTopicScore]:
        matched: list[WeightedTopicScore] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_weighted_topic_scores(
    store: WeightedTopicScoreStore,
    query: WeightedTopicScoreQuery,
) -> list[WeightedTopicScore]:
    return query.apply(store.list())


class WeightedTopicScoreStep(Protocol):
    """One step of the weighted topic score calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: WeightedTopicScore, value: float) -> float: ...


@dataclass
class TieredWeightedTopicScoreAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: WeightedTopicScore, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class RoundingWeightedTopicScoreAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: WeightedTopicScore, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class TitleWeightedTopicScoreAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by title"

    def adjust(self, item: WeightedTopicScore, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class WeightedTopicScoreEngine:
    """Runs the weighted topic score steps in order and keeps a trace of each."""

    steps: list[WeightedTopicScoreStep]
    trace: list[str]
    floor: float
    ceiling: float

    def run(self, item: WeightedTopicScore) -> float:
        current = item.adjusted_total()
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

    def evaluate_all(self, items: list[WeightedTopicScore]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.run(item)
        return results


def default_weighted_topic_score_engine() -> WeightedTopicScoreEngine:
    return WeightedTopicScoreEngine(
        steps=[TieredWeightedTopicScoreAdjuster(bounds=[2591.0, 3924.0], rates=[1.09, 1.19]), RoundingWeightedTopicScoreAdjuster(step=1.0), TitleWeightedTopicScoreAdjuster(factors={"north": 0.7, "east": 1.35, "south": 1.3})],
        trace=[],
        floor=0.5,
        ceiling=72113.2,
    )


@dataclass
class WeightedTopicScoreView:
    """How screens and exports show a weighted topic score."""

    code: str
    title_text: str
    notes: str
    revision: str
    attempts_text: str
    contact_email: str
    column: str
    job_id: str
    status_label: str


def to_weighted_topic_score_view(item: WeightedTopicScore) -> WeightedTopicScoreView:
    return WeightedTopicScoreView(
        code=item.code,
        title_text=item.title,
        notes=item.notes,
        revision=str(item.revision),
        attempts_text=str(item.attempts),
        contact_email=item.contact_email,
        column=item.column,
        job_id=item.job_id,
        status_label=f"{item.status}".upper(),
    )


def to_weighted_topic_score_views(items: list[WeightedTopicScore]) -> list[WeightedTopicScoreView]:
    views: list[WeightedTopicScoreView] = []
    for item in items:
        views.append(to_weighted_topic_score_view(item))
    return views


def sum_weighted_topic_score_view(view: WeightedTopicScoreView) -> float:
    parsed_revision = int(view.revision)
    parsed_attempts = int(view.attempts_text)
    return float(parsed_revision) + float(parsed_attempts)


def probe_weighted_topic_score() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("weighted-topic-score")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 2)
    except ValueError:
        return -1
    calls += used
    return calls


def weighted_topic_score_bucket(value: float) -> str:
    lower = round_to(value - 5.0, 10.0)
    return f"{lower}-{lower + 10.0}"


def classify_weighted_topic_score(score: float) -> str:
    """Names the band a weighted topic score score falls in."""
    if score < 18.3:
        return "elevated"
    if score < 28.6:
        return "watch"
    if score < 64.0:
        return "medium"
    if score < 72.9:
        return "low"
    return "critical"


def weighted_topic_score_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 3600:
        return 0
    return span // 3600

"""Topic scores: the record, its validation rules, stores, calculation, views, workflow, policies, and what it derives
from other records.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.streaming.partition_plan.manifests.batched_partition_plan_preference import (
    classify_batched_partition_plan_preference,
)
from acme_data.domains.streaming.partition_plan.manifests.legacy_partition_plan_budget import (
    LegacyPartitionPlanBudget,
)
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp, round_to
from acme_data.kit.text import normalize


class TopicScoreStatus(StrEnum):
    """Where a topic score is in its life cycle."""

    REQUESTED = "requested"
    GRANTED = "granted"
    REVOKED = "revoked"
    EXPIRED = "expired"


@dataclass
class TopicScore:
    """A topic score as the topic team keeps it."""

    code: str
    label: str
    threshold: float
    sample_rate: float
    minimum: float
    source: str
    expires_at: int
    version: int
    accuracy: float
    status: TopicScoreStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case TopicScoreStatus.EXPIRED:
                return True
        return False

    def can_move_to(self, next_: TopicScoreStatus) -> bool:
        match self.status:
            case TopicScoreStatus.REQUESTED:
                match next_:
                    case TopicScoreStatus.EXPIRED:
                        return True
                return False
            case TopicScoreStatus.GRANTED:
                return next_ == TopicScoreStatus.REVOKED or next_ == TopicScoreStatus.EXPIRED
            case TopicScoreStatus.REVOKED:
                match next_:
                    case TopicScoreStatus.EXPIRED:
                        return True
                return False
        return False

    def move_to(self, next_: TopicScoreStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"topic score {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.expires_at = int(time.time())
        self.version += 1

    def display_label(self) -> str:
        return f"{self.code}: {self.label}"

    def net_load(self) -> float:
        return round(self.accuracy + self.threshold, 2)

    def copy(self) -> TopicScore:
        return TopicScore(
            code=self.code,
            label=self.label,
            threshold=self.threshold,
            sample_rate=self.sample_rate,
            minimum=self.minimum,
            source=self.source,
            expires_at=self.expires_at,
            version=self.version,
            accuracy=self.accuracy,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.source)


def new_topic_score(code: str, label: str) -> TopicScore:
    """Starts a topic score in status requested."""
    return TopicScore(
        code=code,
        label=label,
        threshold=0.0,
        sample_rate=0.0,
        minimum=0.0,
        source="",
        expires_at=0,
        version=0,
        accuracy=0.0,
        status=TopicScoreStatus.REQUESTED,
    )


class TopicScoreRule(Protocol):
    """A rule a topic score must pass. Check returns its problems, or none."""

    def check(self, item: TopicScore) -> list[str]: ...


@dataclass
class TopicScoreRequiredCodeRule:
    message: str

    def check(self, item: TopicScore) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class TopicScoreCodeLengthRule:
    max_length: int

    def check(self, item: TopicScore) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class TopicScoreExpiresAtRangeRule:
    min: int
    max: int

    def check(self, item: TopicScore) -> list[str]:
        value = item.expires_at
        if value < self.min or value > self.max:
            return [f"expires at {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class TopicScoreSourceLengthRule:
    max_length: int

    def check(self, item: TopicScore) -> list[str]:
        size = len(item.source)
        if size > self.max_length:
            return [f"source is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class TopicScoreValidator:
    """Runs every rule of a topic score."""

    rules: list[TopicScoreRule]

    def validate(self, item: TopicScore) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: TopicScore) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[TopicScore]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_topic_score_validator() -> TopicScoreValidator:
    return TopicScoreValidator(
        rules=[TopicScoreRequiredCodeRule(message="topic score needs this field"), TopicScoreCodeLengthRule(max_length=86400), TopicScoreExpiresAtRangeRule(min=16, max=80), TopicScoreSourceLengthRule(max_length=32)],
    )


class TopicScoreStore(Protocol):
    """Keeps topic scores by code."""

    def find(self, code: str) -> TopicScore | None: ...

    def save(self, item: TopicScore) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[TopicScore]: ...


@dataclass
class MemoryTopicScoreStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, TopicScore]
    order: list[str]

    def find(self, code: str) -> TopicScore | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: TopicScore) -> None:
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

    def list(self) -> list[TopicScore]:
        out: list[TopicScore] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_topic_score_store() -> TopicScoreStore:
    return MemoryTopicScoreStore(items={}, order=[])


@dataclass
class CachedTopicScoreStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryTopicScoreStore
    entries: dict[str, TopicScore]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> TopicScore | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> TopicScore | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: TopicScore) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[TopicScore]:
        return self.inner.list()


def new_cached_topic_score_store(inner: MemoryTopicScoreStore, ttl: int, clock: Clock) -> TopicScoreStore:
    return CachedTopicScoreStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class TopicScoreQuery:
    """Selects topic scores. Empty fields match all."""

    source: str
    min_expires_at: int
    statuses: list[str]
    limit: int

    def matches(self, item: TopicScore) -> bool:
        if self.source != "" and normalize(item.source) != normalize(self.source):
            return False
        if item.expires_at < self.min_expires_at:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[TopicScore]) -> list[TopicScore]:
        matched: list[TopicScore] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_topic_scores(store: TopicScoreStore, query: TopicScoreQuery) -> list[TopicScore]:
    return query.apply(store.list())


class TopicScoreFactor(Protocol):
    """One step of the topic score calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: TopicScore, value: float) -> float: ...


@dataclass
class PercentTopicScoreAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: TopicScore, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class TopicScoreExpiresAtOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus expires at times {self.weight}"

    def adjust(self, item: TopicScore, value: float) -> float:
        return value + float(item.expires_at) * self.weight


@dataclass
class FlaggedTopicScoreAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: TopicScore, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class RoundingTopicScoreAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: TopicScore, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class TieredTopicScoreAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: TopicScore, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class SourceTopicScoreAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by source"

    def adjust(self, item: TopicScore, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class TopicScoreEngine:
    """Runs the topic score steps in order and keeps a trace of each."""

    steps: list[TopicScoreFactor]
    trace: list[str]
    floor: float
    ceiling: float

    def run(self, item: TopicScore) -> float:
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

    def evaluate_all(self, items: list[TopicScore]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.run(item)
        return results


def default_topic_score_engine(flags: Registry) -> TopicScoreEngine:
    return TopicScoreEngine(
        steps=[PercentTopicScoreAdjuster(percent=6.5), TopicScoreExpiresAtOffsetAdjuster(weight=1.63), FlaggedTopicScoreAdjuster(flags=flags, flag="topic-score-strict", percent=3.0), RoundingTopicScoreAdjuster(step=5.0), TieredTopicScoreAdjuster(bounds=[2372.0, 7428.0], rates=[1.0, 1.14]), SourceTopicScoreAdjuster(factors={"north": 0.99, "west": 0.75})],
        trace=[],
        floor=1.6,
        ceiling=3601.0,
    )


@dataclass
class TopicScoreView:
    """How screens and exports show a topic score."""

    code_text: str
    label: str
    threshold: str
    sample_rate: str
    minimum: str
    source: str
    expires_at: str
    version: str
    accuracy: str
    status_label: str


def to_topic_score_view(item: TopicScore) -> TopicScoreView:
    return TopicScoreView(
        code_text=item.code,
        label=item.label,
        threshold=format(item.threshold, ".2f"),
        sample_rate=format(item.sample_rate, ".2f"),
        minimum=format(item.minimum, ".2f"),
        source=item.source,
        expires_at=str(item.expires_at),
        version=str(item.version),
        accuracy=format(item.accuracy, ".2f"),
        status_label=f"{item.status}".upper(),
    )


def to_topic_score_views(items: list[TopicScore]) -> list[TopicScoreView]:
    views: list[TopicScoreView] = []
    for item in items:
        views.append(to_topic_score_view(item))
    return views


def sum_topic_score_view(view: TopicScoreView) -> float:
    parsed_threshold = float(view.threshold)
    parsed_sample_rate = float(view.sample_rate)
    parsed_minimum = float(view.minimum)
    return parsed_threshold + parsed_sample_rate + parsed_minimum


@dataclass
class TopicScoreDesk:
    """Moves topic scores through their life cycle and keeps a journal of what it did."""

    store: TopicScoreStore
    validator: TopicScoreValidator
    clock: Clock
    journal: list[str]
    engine: TopicScoreEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def open(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"topic score {code} not found")
        self.validator.require_valid(item)
        item.move_to(TopicScoreStatus.GRANTED)
        self.store.save(item)
        self._note(f"{code} is granted")

    def close(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"topic score {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(TopicScoreStatus.EXPIRED)
        self.store.save(item)
        self._note(f"{code} is expired: {reason}")

    def score(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"topic score {code} not found")
        result = self.engine.run(item)
        self._note(f"{code} evaluated at {result}")
        return result

    def review_stale(self, cutoff: int) -> int:
        changed = 0
        for item in self.store.list():
            if item.is_terminal():
                continue
            if item.expires_at > cutoff:
                continue
            problems = self.validator.validate(item)
            if len(problems) == 0:
                continue
            self._note(f"{item.code} needs attention: {', '.join(problems)}")
            changed += 1
        return changed


def new_topic_score_desk(store: TopicScoreStore, clock: Clock, flags: Registry) -> TopicScoreDesk:
    return TopicScoreDesk(
        store=store,
        validator=default_topic_score_validator(),
        clock=clock,
        journal=[],
        engine=default_topic_score_engine(flags),
    )


def classify_topic_score(score: float) -> str:
    """Names the band a topic score score falls in."""
    if score < 72.9:
        return "high"
    if score < 73.3:
        return "critical"
    return "minimal"


def topic_score_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 9)) * 1.14
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def topic_score_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 24331.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 24331.0:
            break
        spent += amount
        accepted += 1
    return accepted


def topic_score_bucket(value: float) -> str:
    lower = round_to(value - 5.0, 10.0)
    return f"{lower}-{lower + 10.0}"


def summarize_legacy_partition_plan_budgets_for_score(items: list[LegacyPartitionPlanBudget]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.measured_value()
    return totals


def derive_topic_scores_from_budget(items: list[LegacyPartitionPlanBudget]) -> list[TopicScore]:
    out: list[TopicScore] = []
    for item in items:
        derived = new_topic_score(item.code + "-next", item.display_label())
        out.append(derived)
    return out


def summarize_topic_score(item: TopicScore) -> str:
    return classify_batched_partition_plan_preference(item.net_load())

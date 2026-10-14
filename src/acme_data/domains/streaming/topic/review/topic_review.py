"""Topic reviews: the record, its validation rules, stores, calculation, workflow, policies, and what it derives from
other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.streaming.replay.draft.replay_draft import ReplayDraft, replay_draft_weight
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take, unique_strings
from acme_data.kit.numbers import clamp_float
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize


class TopicReviewStatus(StrEnum):
    """Where a topic review is in its life cycle."""

    PLANNED = "planned"
    SCHEDULED = "scheduled"
    IN_PROGRESS = "in_progress"
    COMPLETED = "completed"
    CANCELLED = "cancelled"


@dataclass
class TopicReview:
    """A topic review. Its code is unique within a tenant."""

    code: str
    label: str
    score: float
    drift: float
    batch_size: int
    status: TopicReviewStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case TopicReviewStatus.CANCELLED:
                return True
        return False

    def can_move_to(self, next_: TopicReviewStatus) -> bool:
        match self.status:
            case TopicReviewStatus.PLANNED:
                return next_ == TopicReviewStatus.SCHEDULED
            case TopicReviewStatus.SCHEDULED:
                return next_ == TopicReviewStatus.CANCELLED
            case TopicReviewStatus.IN_PROGRESS:
                match next_:
                    case TopicReviewStatus.COMPLETED | TopicReviewStatus.CANCELLED:
                        return True
                return False
            case TopicReviewStatus.COMPLETED:
                match next_:
                    case TopicReviewStatus.CANCELLED:
                        return True
                return False
        return False

    def move_to(self, next_: TopicReviewStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"topic review {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{self.code}: {self.label}"

    def weighted_exposure(self) -> float:
        return round(self.score - self.drift, 2)

    def copy(self) -> TopicReview:
        return TopicReview(
            code=self.code,
            label=self.label,
            score=self.score,
            drift=self.drift,
            batch_size=self.batch_size,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.label)


def new_topic_review(code: str, label: str) -> TopicReview:
    """Starts a topic review in status planned."""
    return TopicReview(code=code, label=label, score=0.0, drift=0.0, batch_size=0, status=TopicReviewStatus.PLANNED)


class TopicReviewRule(Protocol):
    """A rule a topic review must pass. Check returns its problems, or none."""

    def check(self, item: TopicReview) -> list[str]: ...


@dataclass
class TopicReviewCodePrefixRule:
    prefix: str

    def check(self, item: TopicReview) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class TopicReviewAllowedLabelRule:
    allowed: list[str]

    def check(self, item: TopicReview) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.label) in self.allowed:
            return [f"label {item.label} is expired"]
        return []


@dataclass
class TopicReviewScoreRangeRule:
    min: float
    max: float

    def check(self, item: TopicReview) -> list[str]:
        value = item.score
        problems: list[str] = []
        if value < self.min:
            problems.append(f"score {value} is below {self.min}")
        if value > self.max:
            problems.append(f"score {value} is above {self.max}")
        return problems


@dataclass
class TopicReviewValidator:
    """Runs every rule of a topic review."""

    rules: list[TopicReviewRule]

    def validate(self, item: TopicReview) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: TopicReview) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[TopicReview]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_topic_review_validator() -> TopicReviewValidator:
    return TopicReviewValidator(
        rules=[TopicReviewCodePrefixRule(prefix="X"), TopicReviewAllowedLabelRule(allowed=["adaptive", "adaptive"]), TopicReviewScoreRangeRule(min=4.5, max=2833.6)],
    )


class TopicReviewStore(Protocol):
    """Keeps topic reviews by code."""

    def find(self, code: str) -> TopicReview | None: ...

    def save(self, item: TopicReview) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[TopicReview]: ...


@dataclass
class MemoryTopicReviewStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, TopicReview]
    order: list[str]

    def find(self, code: str) -> TopicReview | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: TopicReview) -> None:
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

    def list(self) -> list[TopicReview]:
        out: list[TopicReview] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_topic_review_store() -> TopicReviewStore:
    return MemoryTopicReviewStore(items={}, order=[])


@dataclass
class CachedTopicReviewStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryTopicReviewStore
    entries: dict[str, TopicReview]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> TopicReview | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> TopicReview | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: TopicReview) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[TopicReview]:
        return self.inner.list()


def new_cached_topic_review_store(inner: MemoryTopicReviewStore, ttl: int, clock: Clock) -> TopicReviewStore:
    return CachedTopicReviewStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class TopicReviewQuery:
    """Selects topic reviews. Empty fields match all."""

    label: str
    min_batch_size: int
    statuses: list[str]
    limit: int

    def matches(self, item: TopicReview) -> bool:
        if self.label != "" and normalize(item.label) != normalize(self.label):
            return False
        if item.batch_size < self.min_batch_size:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[TopicReview]) -> list[TopicReview]:
        matched: list[TopicReview] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_topic_reviews(store: TopicReviewStore, query: TopicReviewQuery) -> list[TopicReview]:
    return query.apply(store.list())


class TopicReviewStep(Protocol):
    """One step of the topic review calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: TopicReview, value: float) -> float: ...


@dataclass
class PercentTopicReviewAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: TopicReview, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class CapTopicReviewAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: TopicReview, value: float) -> float:
        return min(value, self.cap)


@dataclass
class TopicReviewScoreOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus score times {self.weight}"

    def adjust(self, item: TopicReview, value: float) -> float:
        return value + item.score * self.weight


@dataclass
class LabelTopicReviewAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by label"

    def adjust(self, item: TopicReview, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class TieredTopicReviewAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: TopicReview, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class TopicReviewEngine:
    """Runs the topic review steps in order and keeps a trace of each."""

    steps: list[TopicReviewStep]
    trace: list[str]
    floor: float
    ceiling: float

    def price(self, item: TopicReview) -> float:
        current = item.weighted_exposure()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[TopicReview]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.price(item)
        return results


def default_topic_review_engine() -> TopicReviewEngine:
    return TopicReviewEngine(
        steps=[PercentTopicReviewAdjuster(percent=-21.4), CapTopicReviewAdjuster(cap=48033.0), TopicReviewScoreOffsetAdjuster(weight=0.47), LabelTopicReviewAdjuster(factors={"west": 0.74, "central": 1.33}), TieredTopicReviewAdjuster(bounds=[5405.0, 8603.0], rates=[1.05, 1.15])],
        trace=[],
        floor=0.8,
        ceiling=62754.0,
    )


@dataclass
class TopicReviewWorkflow:
    """Moves topic reviews through their life cycle and keeps a journal of what it did."""

    store: TopicReviewStore
    validator: TopicReviewValidator
    clock: Clock
    journal: list[str]
    engine: TopicReviewEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def open(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"topic review {code} not found")
        self.validator.require_valid(item)
        item.move_to(TopicReviewStatus.SCHEDULED)
        self.store.save(item)
        self._note(f"{code} is scheduled")

    def retire(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"topic review {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(TopicReviewStatus.CANCELLED)
        self.store.save(item)
        self._note(f"{code} is cancelled: {reason}")

    def estimate(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"topic review {code} not found")
        result = self.engine.price(item)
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


def new_topic_review_workflow(store: TopicReviewStore, clock: Clock) -> TopicReviewWorkflow:
    return TopicReviewWorkflow(
        store=store,
        validator=default_topic_review_validator(),
        clock=clock,
        journal=[],
        engine=default_topic_review_engine(),
    )


def merge_topic_review_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def probe_topic_review() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("topic-review")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 2)
    except ValueError:
        return -1
    calls += used
    return calls


def topic_review_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 33387.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 33387.0:
            break
        spent += amount
        accepted += 1
    return accepted


def normalize_topic_review_code(code: str) -> str:
    """Puts a topic review code in its canonical TR- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("TR-"):
        return clean
    return f"TR-{clean.replace(' ', '-')}"


def summarize_replay_drafts_for_review(items: list[ReplayDraft]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.adjusted_load()
    return totals


def derive_topic_reviews_from_draft(items: list[ReplayDraft]) -> list[TopicReview]:
    out: list[TopicReview] = []
    for item in items:
        derived = new_topic_review(item.code + "-plan", item.label())
        out.append(derived)
    return out


def compute_topic_review(item: TopicReview) -> float:
    return replay_draft_weight(4, True)

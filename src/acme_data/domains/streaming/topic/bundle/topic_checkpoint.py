"""Topic checkpoints: the record, its validation rules, stores, calculation, views, reports, workflow, and policies.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take, unique_strings
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp_float, percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class TopicCheckpointStatus(StrEnum):
    """Where a topic checkpoint is in its life cycle."""

    DRAFT = "draft"
    PENDING = "pending"
    ACTIVE = "active"
    SUSPENDED = "suspended"
    CLOSED = "closed"


@dataclass
class TopicCheckpoint:
    """A topic checkpoint. Its code is unique within a tenant."""

    code: str
    label: str
    contact_email: str
    budget: float
    margin: float
    score: float
    window_days: int
    partition: str
    cost: float
    status: TopicCheckpointStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case TopicCheckpointStatus.CLOSED:
                return True
        return False

    def can_move_to(self, next_: TopicCheckpointStatus) -> bool:
        match self.status:
            case TopicCheckpointStatus.DRAFT:
                return next_ == TopicCheckpointStatus.ACTIVE or next_ == TopicCheckpointStatus.CLOSED
            case TopicCheckpointStatus.PENDING:
                match next_:
                    case TopicCheckpointStatus.SUSPENDED:
                        return True
                return False
            case TopicCheckpointStatus.ACTIVE:
                match next_:
                    case TopicCheckpointStatus.CLOSED:
                        return True
                return False
            case TopicCheckpointStatus.SUSPENDED:
                return next_ == TopicCheckpointStatus.CLOSED
        return False

    def move_to(self, next_: TopicCheckpointStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"topic checkpoint {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{'topic checkpoint'} {self.code}"

    def effective_total(self) -> float:
        return round(float(self.window_days) * self.cost, 2)

    def copy(self) -> TopicCheckpoint:
        return TopicCheckpoint(
            code=self.code,
            label=self.label,
            contact_email=self.contact_email,
            budget=self.budget,
            margin=self.margin,
            score=self.score,
            window_days=self.window_days,
            partition=self.partition,
            cost=self.cost,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.label)


def new_topic_checkpoint(code: str, label: str) -> TopicCheckpoint:
    """Starts a topic checkpoint in status draft."""
    return TopicCheckpoint(
        code=code,
        label=label,
        contact_email="",
        budget=0.0,
        margin=0.0,
        score=0.0,
        window_days=0,
        partition="",
        cost=0.0,
        status=TopicCheckpointStatus.DRAFT,
    )


class TopicCheckpointRule(Protocol):
    """A rule a topic checkpoint must pass. Check returns its problems, or none."""

    def check(self, item: TopicCheckpoint) -> list[str]: ...


@dataclass
class TopicCheckpointPartitionLengthRule:
    max_length: int

    def check(self, item: TopicCheckpoint) -> list[str]:
        size = len(item.partition)
        if size > self.max_length:
            return [f"partition is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class TopicCheckpointLabelLengthRule:
    max_length: int

    def check(self, item: TopicCheckpoint) -> list[str]:
        size = len(item.label)
        if size > self.max_length:
            return [f"label is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class TopicCheckpointRequiredLabelRule:
    message: str

    def check(self, item: TopicCheckpoint) -> list[str]:
        if item.label.strip() == "":
            return [self.message]
        return []


@dataclass
class TopicCheckpointAllowedLabelRule:
    allowed: list[str]

    def check(self, item: TopicCheckpoint) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.label) in self.allowed:
            return [f"label {item.label} is blocked"]
        return []


@dataclass
class TopicCheckpointValidator:
    """Runs every rule of a topic checkpoint."""

    rules: list[TopicCheckpointRule]

    def validate(self, item: TopicCheckpoint) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: TopicCheckpoint) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[TopicCheckpoint]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_topic_checkpoint_validator() -> TopicCheckpointValidator:
    return TopicCheckpointValidator(
        rules=[TopicCheckpointPartitionLengthRule(max_length=1000), TopicCheckpointLabelLengthRule(max_length=64), TopicCheckpointRequiredLabelRule(message="topic checkpoint needs this field"), TopicCheckpointAllowedLabelRule(allowed=["pending"])],
    )


class TopicCheckpointStore(Protocol):
    """Keeps topic checkpoints by code."""

    def find(self, code: str) -> TopicCheckpoint | None: ...

    def save(self, item: TopicCheckpoint) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[TopicCheckpoint]: ...


@dataclass
class MemoryTopicCheckpointStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, TopicCheckpoint]
    order: list[str]

    def find(self, code: str) -> TopicCheckpoint | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: TopicCheckpoint) -> None:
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

    def list(self) -> list[TopicCheckpoint]:
        out: list[TopicCheckpoint] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_topic_checkpoint_store() -> TopicCheckpointStore:
    return MemoryTopicCheckpointStore(items={}, order=[])


@dataclass
class CachedTopicCheckpointStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryTopicCheckpointStore
    entries: dict[str, TopicCheckpoint]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> TopicCheckpoint | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> TopicCheckpoint | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: TopicCheckpoint) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[TopicCheckpoint]:
        return self.inner.list()


def new_cached_topic_checkpoint_store(
    inner: MemoryTopicCheckpointStore,
    ttl: int,
    clock: Clock,
) -> TopicCheckpointStore:
    return CachedTopicCheckpointStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class TopicCheckpointQuery:
    """Selects topic checkpoints. Empty fields match all."""

    label: str
    min_margin: float
    statuses: list[str]
    limit: int

    def matches(self, item: TopicCheckpoint) -> bool:
        if self.label != "" and normalize(item.label) != normalize(self.label):
            return False
        if item.margin < self.min_margin:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[TopicCheckpoint]) -> list[TopicCheckpoint]:
        matched: list[TopicCheckpoint] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_topic_checkpoints(store: TopicCheckpointStore, query: TopicCheckpointQuery) -> list[TopicCheckpoint]:
    return query.apply(store.list())


class TopicCheckpointModifier(Protocol):
    """One step of the topic checkpoint calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: TopicCheckpoint, value: float) -> float: ...


@dataclass
class TieredTopicCheckpointAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: TopicCheckpoint, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class CapTopicCheckpointAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: TopicCheckpoint, value: float) -> float:
        return min(value, self.cap)


@dataclass
class MinimumTopicCheckpointAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: TopicCheckpoint, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class FlaggedTopicCheckpointAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: TopicCheckpoint, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class PercentTopicCheckpointAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: TopicCheckpoint, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class TopicCheckpointScoreOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus score times {self.weight}"

    def adjust(self, item: TopicCheckpoint, value: float) -> float:
        return value + item.score * self.weight


@dataclass
class TopicCheckpointEngine:
    """Runs the topic checkpoint steps in order and keeps a trace of each."""

    steps: list[TopicCheckpointModifier]
    trace: list[str]
    floor: float
    ceiling: float

    def compute(self, item: TopicCheckpoint) -> float:
        current = item.effective_total()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[TopicCheckpoint]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.compute(item)
        return results


def default_topic_checkpoint_engine(flags: Registry) -> TopicCheckpointEngine:
    return TopicCheckpointEngine(
        steps=[TieredTopicCheckpointAdjuster(bounds=[3789.0, 9430.0], rates=[1.09, 1.18]), CapTopicCheckpointAdjuster(cap=39381.0), MinimumTopicCheckpointAdjuster(minimum=37.0), FlaggedTopicCheckpointAdjuster(flags=flags, flag="topic-checkpoint-regional", percent=-0.9), PercentTopicCheckpointAdjuster(percent=-20.9), TopicCheckpointScoreOffsetAdjuster(weight=1.27)],
        trace=[],
        floor=0.7,
        ceiling=40793.8,
    )


@dataclass
class TopicCheckpointView:
    """How screens and exports show a topic checkpoint."""

    code: str
    label_text: str
    contact_email: str
    budget: str
    margin_text: str
    score: str
    window_days_text: str
    partition_text: str
    cost: str
    status_label: str


def to_topic_checkpoint_view(item: TopicCheckpoint) -> TopicCheckpointView:
    return TopicCheckpointView(
        code=truncate(item.code, 120),
        label_text=truncate(item.label, 120),
        contact_email=item.contact_email,
        budget=format(item.budget, ".2f"),
        margin_text=format(item.margin, ".2f"),
        score=format(item.score, ".2f"),
        window_days_text=str(item.window_days),
        partition_text=item.partition,
        cost=format(item.cost, ".2f"),
        status_label=f"{item.status}".upper(),
    )


def to_topic_checkpoint_views(items: list[TopicCheckpoint]) -> list[TopicCheckpointView]:
    views: list[TopicCheckpointView] = []
    for item in items:
        views.append(to_topic_checkpoint_view(item))
    return views


def sum_topic_checkpoint_view(view: TopicCheckpointView) -> float:
    parsed_budget = float(view.budget)
    parsed_margin = float(view.margin_text)
    parsed_score = float(view.score)
    return parsed_budget + parsed_margin + parsed_score


@dataclass
class TopicCheckpointReport:
    """Totals of topic checkpoints by label."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["label", "count", "total", "share"])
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


def build_topic_checkpoint_report(title: str, items: list[TopicCheckpoint], clock: Clock) -> TopicCheckpointReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        if item.is_terminal():
            continue
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.effective_total()
        counts[key] = counts.get(key, 0) + 1
    return TopicCheckpointReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class TopicCheckpointService:
    """Moves topic checkpoints through their life cycle and keeps a journal of what it did."""

    store: TopicCheckpointStore
    validator: TopicCheckpointValidator
    clock: Clock
    journal: list[str]
    engine: TopicCheckpointEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def start(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"topic checkpoint {code} not found")
        self.validator.require_valid(item)
        item.move_to(TopicCheckpointStatus.PENDING)
        self.store.save(item)
        self._note(f"{code} is pending")

    def settle(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"topic checkpoint {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(TopicCheckpointStatus.CLOSED)
        self.store.save(item)
        self._note(f"{code} is closed: {reason}")

    def quote(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"topic checkpoint {code} not found")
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


def new_topic_checkpoint_service(
    store: TopicCheckpointStore,
    clock: Clock,
    flags: Registry,
) -> TopicCheckpointService:
    return TopicCheckpointService(
        store=store,
        validator=default_topic_checkpoint_validator(),
        clock=clock,
        journal=[],
        engine=default_topic_checkpoint_engine(flags),
    )


def merge_topic_checkpoint_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def topic_checkpoint_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 43811.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 43811.0:
            break
        spent += amount
        accepted += 1
    return accepted


def topic_checkpoint_bucket(value: float) -> str:
    lower = round_to(value - 25.0, 50.0)
    return f"{lower}-{lower + 50.0}"


def classify_topic_checkpoint(score: float) -> str:
    """Names the band a topic checkpoint score falls in."""
    if score < 46.4:
        return "low"
    if score < 48.9:
        return "minimal"
    if score < 95.9:
        return "high"
    if score < 99.2:
        return "elevated"
    return "watch"

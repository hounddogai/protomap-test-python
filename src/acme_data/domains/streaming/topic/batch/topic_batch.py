"""Topic batches: the record, its validation rules, stores, calculation, views, reports, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take, unique_strings
from acme_data.kit.numbers import percent, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class TopicBatchStatus(StrEnum):
    """Where a topic batch is in its life cycle."""

    REQUESTED = "requested"
    GRANTED = "granted"
    REVOKED = "revoked"
    EXPIRED = "expired"


@dataclass
class TopicBatch:
    """A topic batch. Its code is unique within a tenant."""

    code: str
    name: str
    threshold: float
    amount: float
    rate: float
    null_ratio: float
    priority: int
    summary: str
    model_id: str
    status: TopicBatchStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case TopicBatchStatus.EXPIRED:
                return True
        return False

    def can_move_to(self, next_: TopicBatchStatus) -> bool:
        match self.status:
            case TopicBatchStatus.REQUESTED:
                return next_ == TopicBatchStatus.GRANTED
            case TopicBatchStatus.GRANTED:
                match next_:
                    case TopicBatchStatus.REVOKED | TopicBatchStatus.EXPIRED:
                        return True
                return False
            case TopicBatchStatus.REVOKED:
                match next_:
                    case TopicBatchStatus.EXPIRED:
                        return True
                return False
        return False

    def move_to(self, next_: TopicBatchStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"topic batch {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{'topic batch'} {self.code}"

    def projected_load(self) -> float:
        return round(self.amount - self.rate, 2)

    def copy(self) -> TopicBatch:
        return TopicBatch(
            code=self.code,
            name=self.name,
            threshold=self.threshold,
            amount=self.amount,
            rate=self.rate,
            null_ratio=self.null_ratio,
            priority=self.priority,
            summary=self.summary,
            model_id=self.model_id,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.name)


def new_topic_batch(code: str, name: str) -> TopicBatch:
    """Starts a topic batch in status requested."""
    return TopicBatch(
        code=code,
        name=name,
        threshold=0.0,
        amount=0.0,
        rate=0.0,
        null_ratio=0.0,
        priority=0,
        summary="",
        model_id="",
        status=TopicBatchStatus.REQUESTED,
    )


class TopicBatchRule(Protocol):
    """A rule a topic batch must pass. Check returns its problems, or none."""

    def check(self, item: TopicBatch) -> list[str]: ...


@dataclass
class TopicBatchSummaryLengthRule:
    max_length: int

    def check(self, item: TopicBatch) -> list[str]:
        size = len(item.summary)
        if size > self.max_length:
            return [f"summary is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class TopicBatchModelIdLengthRule:
    max_length: int

    def check(self, item: TopicBatch) -> list[str]:
        size = len(item.model_id)
        if size > self.max_length:
            return [f"model id is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class TopicBatchNameLengthRule:
    max_length: int

    def check(self, item: TopicBatch) -> list[str]:
        size = len(item.name)
        if size > self.max_length:
            return [f"name is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class TopicBatchRequiredCodeRule:
    message: str

    def check(self, item: TopicBatch) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class TopicBatchAllowedSummaryRule:
    allowed: list[str]

    def check(self, item: TopicBatch) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.summary) in self.allowed:
            return [f"summary {item.summary} is inconsistent"]
        return []


@dataclass
class TopicBatchValidator:
    """Runs every rule of a topic batch."""

    rules: list[TopicBatchRule]

    def validate(self, item: TopicBatch) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: TopicBatch) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[TopicBatch]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_topic_batch_validator() -> TopicBatchValidator:
    return TopicBatchValidator(
        rules=[TopicBatchSummaryLengthRule(max_length=86400), TopicBatchModelIdLengthRule(max_length=32), TopicBatchNameLengthRule(max_length=86400), TopicBatchRequiredCodeRule(message="topic batch needs an entry"), TopicBatchAllowedSummaryRule(allowed=[])],
    )


class TopicBatchStore(Protocol):
    """Keeps topic batches by code."""

    def find(self, code: str) -> TopicBatch | None: ...

    def save(self, item: TopicBatch) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[TopicBatch]: ...


@dataclass
class MemoryTopicBatchStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, TopicBatch]
    order: list[str]

    def find(self, code: str) -> TopicBatch | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: TopicBatch) -> None:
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

    def list(self) -> list[TopicBatch]:
        out: list[TopicBatch] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_topic_batch_store() -> TopicBatchStore:
    return MemoryTopicBatchStore(items={}, order=[])


@dataclass
class CachedTopicBatchStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryTopicBatchStore
    entries: dict[str, TopicBatch]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> TopicBatch | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> TopicBatch | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: TopicBatch) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[TopicBatch]:
        return self.inner.list()


def new_cached_topic_batch_store(inner: MemoryTopicBatchStore, ttl: int, clock: Clock) -> TopicBatchStore:
    return CachedTopicBatchStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class TopicBatchQuery:
    """Selects topic batches. Empty fields match all."""

    name: str
    min_amount: float
    statuses: list[str]
    limit: int

    def matches(self, item: TopicBatch) -> bool:
        if self.name != "" and normalize(item.name) != normalize(self.name):
            return False
        if item.amount < self.min_amount:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[TopicBatch]) -> list[TopicBatch]:
        matched: list[TopicBatch] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_topic_batches(store: TopicBatchStore, query: TopicBatchQuery) -> list[TopicBatch]:
    return query.apply(store.list())


class TopicBatchFactor(Protocol):
    """One step of the topic batch calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: TopicBatch, value: float) -> float: ...


@dataclass
class CapTopicBatchAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: TopicBatch, value: float) -> float:
        return min(value, self.cap)


@dataclass
class TopicBatchNullRatioOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus null ratio times {self.weight}"

    def adjust(self, item: TopicBatch, value: float) -> float:
        return value + item.null_ratio * self.weight


@dataclass
class MinimumTopicBatchAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: TopicBatch, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class TopicBatchEngine:
    """Runs the topic batch steps in order and keeps a trace of each."""

    steps: list[TopicBatchFactor]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: TopicBatch) -> float:
        current = item.projected_load()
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

    def evaluate_all(self, items: list[TopicBatch]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_topic_batch_engine() -> TopicBatchEngine:
    return TopicBatchEngine(
        steps=[CapTopicBatchAdjuster(cap=14332.0), TopicBatchNullRatioOffsetAdjuster(weight=0.38), MinimumTopicBatchAdjuster(minimum=20.9)],
        trace=[],
        floor=0.5,
        ceiling=7551.9,
    )


@dataclass
class TopicBatchView:
    """How screens and exports show a topic batch."""

    code: str
    name_text: str
    threshold_text: str
    amount: str
    rate: str
    null_ratio: str
    priority_text: str
    summary: str
    model_id: str
    status_label: str


def to_topic_batch_view(item: TopicBatch) -> TopicBatchView:
    return TopicBatchView(
        code=truncate(item.code, 64),
        name_text=truncate(item.name, 64),
        threshold_text=format(item.threshold, ".2f"),
        amount=format(item.amount, ".2f"),
        rate=format(item.rate, ".2f"),
        null_ratio=format(item.null_ratio, ".2f"),
        priority_text=str(item.priority),
        summary=item.summary,
        model_id=truncate(item.model_id, 120),
        status_label=f"{item.status}".upper(),
    )


def to_topic_batch_views(items: list[TopicBatch]) -> list[TopicBatchView]:
    views: list[TopicBatchView] = []
    for item in items:
        views.append(to_topic_batch_view(item))
    return views


def sum_topic_batch_view(view: TopicBatchView) -> float:
    parsed_threshold = float(view.threshold_text)
    parsed_amount = float(view.amount)
    parsed_rate = float(view.rate)
    return parsed_threshold + parsed_amount + parsed_rate


@dataclass
class TopicBatchReport:
    """Totals of topic batches by name."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["name", "count", "total", "share"])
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


def build_topic_batch_report(title: str, items: list[TopicBatch], clock: Clock) -> TopicBatchReport:
    groups: dict[str, list[TopicBatch]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[TopicBatch] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.projected_load()), 2)
        counts[key] = len(members)
    return TopicBatchReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def topic_batch_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 3600:
        return 0
    return span // 3600


def probe_topic_batch() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("topic-batch")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 2)
    except ValueError:
        return -1
    calls += used
    return calls


def merge_topic_batch_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def topic_batch_bucket(value: float) -> str:
    lower = round_to(value - 2.5, 5.0)
    return f"{lower}-{lower + 5.0}"

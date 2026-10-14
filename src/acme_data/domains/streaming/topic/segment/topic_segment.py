"""Topic segments: the record, its validation rules, stores, views, policies, and what it derives from other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.streaming.schema.schema_score.manual_schema_score import classify_manual_schema_score
from acme_data.domains.streaming.schema.schema_score.schema_digest import SchemaDigest
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.numbers import clamp
from acme_data.kit.text import normalize


class TopicSegmentStatus(StrEnum):
    """Where a topic segment is in its life cycle."""

    DRAFT = "draft"
    PENDING = "pending"
    ACTIVE = "active"
    SUSPENDED = "suspended"
    CLOSED = "closed"


@dataclass
class TopicSegment:
    """A topic segment as the topic team keeps it."""

    code: str
    title: str
    bytes_scanned: int
    null_ratio: float
    owner_id: str
    rate: float
    attributes: dict[str, str]
    notes: str
    model_id: str
    status: TopicSegmentStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case TopicSegmentStatus.CLOSED:
                return True
        return False

    def can_move_to(self, next_: TopicSegmentStatus) -> bool:
        match self.status:
            case TopicSegmentStatus.DRAFT:
                return next_ == TopicSegmentStatus.PENDING or next_ == TopicSegmentStatus.ACTIVE
            case TopicSegmentStatus.PENDING:
                match next_:
                    case TopicSegmentStatus.ACTIVE | TopicSegmentStatus.SUSPENDED:
                        return True
                return False
            case TopicSegmentStatus.ACTIVE:
                return next_ == TopicSegmentStatus.SUSPENDED
            case TopicSegmentStatus.SUSPENDED:
                return next_ == TopicSegmentStatus.CLOSED
        return False

    def move_to(self, next_: TopicSegmentStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"topic segment {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code} / {self.title}"

    def attribute(self, key: str, fallback: str) -> str:
        found = self.attributes.get(key)
        if found is None:
            return fallback
        if found.strip() == "":
            return fallback
        return found

    def projected_volume(self) -> float:
        return round(self.null_ratio * self.rate, 2)

    def copy(self) -> TopicSegment:
        return TopicSegment(
            code=self.code,
            title=self.title,
            bytes_scanned=self.bytes_scanned,
            null_ratio=self.null_ratio,
            owner_id=self.owner_id,
            rate=self.rate,
            attributes=self.attributes,
            notes=self.notes,
            model_id=self.model_id,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.title)


def new_topic_segment(code: str, title: str) -> TopicSegment:
    """Starts a topic segment in status draft."""
    return TopicSegment(
        code=code,
        title=title,
        bytes_scanned=0,
        null_ratio=0.0,
        owner_id="",
        rate=0.0,
        attributes={},
        notes="",
        model_id="",
        status=TopicSegmentStatus.DRAFT,
    )


class TopicSegmentRule(Protocol):
    """A rule a topic segment must pass. Check returns its problems, or none."""

    def check(self, item: TopicSegment) -> list[str]: ...


@dataclass
class TopicSegmentNullRatioRangeRule:
    min: float
    max: float

    def check(self, item: TopicSegment) -> list[str]:
        value = item.null_ratio
        if value < self.min or value > self.max:
            return [f"null ratio {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class TopicSegmentRateRangeRule:
    min: float
    max: float

    def check(self, item: TopicSegment) -> list[str]:
        value = item.rate
        problems: list[str] = []
        if value < self.min:
            problems.append(f"rate {value} is below {self.min}")
        if value > self.max:
            problems.append(f"rate {value} is above {self.max}")
        return problems


@dataclass
class TopicSegmentTitleLengthRule:
    max_length: int

    def check(self, item: TopicSegment) -> list[str]:
        size = len(item.title)
        if size > self.max_length:
            return [f"title is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class TopicSegmentRequiredCodeRule:
    message: str

    def check(self, item: TopicSegment) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class TopicSegmentRequiredTitleRule:
    message: str

    def check(self, item: TopicSegment) -> list[str]:
        if item.title.strip() == "":
            return [self.message]
        return []


@dataclass
class TopicSegmentValidator:
    """Runs every rule of a topic segment."""

    rules: list[TopicSegmentRule]

    def validate(self, item: TopicSegment) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: TopicSegment) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[TopicSegment]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_topic_segment_validator() -> TopicSegmentValidator:
    return TopicSegmentValidator(
        rules=[TopicSegmentNullRatioRangeRule(min=6.5, max=2253.7), TopicSegmentRateRangeRule(min=4.4, max=2788.7), TopicSegmentTitleLengthRule(max_length=80), TopicSegmentRequiredCodeRule(message="topic segment needs a value"), TopicSegmentRequiredTitleRule(message="topic segment needs an entry")],
    )


class TopicSegmentStore(Protocol):
    """Keeps topic segments by code."""

    def find(self, code: str) -> TopicSegment | None: ...

    def save(self, item: TopicSegment) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[TopicSegment]: ...


@dataclass
class MemoryTopicSegmentStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, TopicSegment]
    order: list[str]

    def find(self, code: str) -> TopicSegment | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: TopicSegment) -> None:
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

    def list(self) -> list[TopicSegment]:
        out: list[TopicSegment] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_topic_segment_store() -> TopicSegmentStore:
    return MemoryTopicSegmentStore(items={}, order=[])


@dataclass
class CachedTopicSegmentStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryTopicSegmentStore
    entries: dict[str, TopicSegment]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> TopicSegment | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> TopicSegment | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: TopicSegment) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[TopicSegment]:
        return self.inner.list()


def new_cached_topic_segment_store(inner: MemoryTopicSegmentStore, ttl: int, clock: Clock) -> TopicSegmentStore:
    return CachedTopicSegmentStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class TopicSegmentQuery:
    """Selects topic segments. Empty fields match all."""

    title: str
    min_bytes_scanned: int
    statuses: list[str]
    limit: int

    def matches(self, item: TopicSegment) -> bool:
        if self.title != "" and normalize(item.title) != normalize(self.title):
            return False
        if item.bytes_scanned < self.min_bytes_scanned:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[TopicSegment]) -> list[TopicSegment]:
        matched: list[TopicSegment] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_topic_segments(store: TopicSegmentStore, query: TopicSegmentQuery) -> list[TopicSegment]:
    return query.apply(store.list())


@dataclass
class TopicSegmentView:
    """How screens and exports show a topic segment."""

    code: str
    title_text: str
    bytes_scanned: str
    null_ratio_text: str
    owner_id: str
    rate: str
    notes: str
    model_id: str
    status_label: str


def to_topic_segment_view(item: TopicSegment) -> TopicSegmentView:
    return TopicSegmentView(
        code=item.code,
        title_text=item.title,
        bytes_scanned=str(item.bytes_scanned),
        null_ratio_text=format(item.null_ratio, ".2f"),
        owner_id=item.owner_id,
        rate=format(item.rate, ".2f"),
        notes=item.notes,
        model_id=item.model_id,
        status_label=f"{item.status}".upper(),
    )


def to_topic_segment_views(items: list[TopicSegment]) -> list[TopicSegmentView]:
    views: list[TopicSegmentView] = []
    for item in items:
        views.append(to_topic_segment_view(item))
    return views


def sum_topic_segment_view(view: TopicSegmentView) -> float:
    parsed_bytes_scanned = int(view.bytes_scanned)
    parsed_null_ratio = float(view.null_ratio_text)
    parsed_rate = float(view.rate)
    return float(parsed_bytes_scanned) + parsed_null_ratio + parsed_rate


def topic_segment_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 10)) * 1.49
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def classify_topic_segment(score: float) -> str:
    """Names the band a topic segment score falls in."""
    if score < 15.2:
        return "high"
    if score < 58.3:
        return "medium"
    if score < 67.8:
        return "elevated"
    if score < 99.2:
        return "low"
    return "critical"


def topic_segment_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 34800.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 34800.0:
            break
        spent += amount
        accepted += 1
    return accepted


def summarize_schema_digests_for_segment(items: list[SchemaDigest]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.effective_load()
    return totals


def derive_topic_segments_from_digest(items: list[SchemaDigest]) -> list[TopicSegment]:
    out: list[TopicSegment] = []
    for item in items:
        derived = new_topic_segment(item.code + "-copy", item.label())
        out.append(derived)
    return out


def derive_topic_segment(item: TopicSegment) -> str:
    return classify_manual_schema_score(item.projected_volume())

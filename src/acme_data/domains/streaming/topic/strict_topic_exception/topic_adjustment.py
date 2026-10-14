"""Topic adjustments: the record, its validation rules, stores, views, reports, workflow, policies, and what it derives
from other records.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.streaming.replay.schedule.capped_replay_preference import CappedReplayPreference
from acme_data.domains.streaming.replay.schedule.scheduled_replay_schedule import classify_scheduled_replay_schedule
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take, unique_strings
from acme_data.kit.numbers import clamp, percent
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class TopicAdjustmentStatus(StrEnum):
    """Where a topic adjustment is in its life cycle."""

    CREATED = "created"
    VALIDATED = "validated"
    PUBLISHED = "published"
    RETIRED = "retired"


@dataclass
class TopicAdjustment:
    """A topic adjustment as the topic team keeps it."""

    code: str
    label: str
    duration_minutes: int
    feature_name: str
    null_ratio: float
    attempts: int
    created_at: int
    updated_at: int
    status: TopicAdjustmentStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case TopicAdjustmentStatus.RETIRED:
                return True
        return False

    def can_move_to(self, next_: TopicAdjustmentStatus) -> bool:
        match self.status:
            case TopicAdjustmentStatus.CREATED:
                match next_:
                    case TopicAdjustmentStatus.RETIRED:
                        return True
                return False
            case TopicAdjustmentStatus.VALIDATED:
                match next_:
                    case TopicAdjustmentStatus.RETIRED:
                        return True
                return False
            case TopicAdjustmentStatus.PUBLISHED:
                return next_ == TopicAdjustmentStatus.RETIRED
        return False

    def move_to(self, next_: TopicAdjustmentStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"topic adjustment {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.created_at = int(time.time())

    def display_label(self) -> str:
        return f"{self.code} / {self.label}"

    def effective_total(self) -> float:
        return round(float(self.duration_minutes) * self.null_ratio, 2)

    def copy(self) -> TopicAdjustment:
        return TopicAdjustment(
            code=self.code,
            label=self.label,
            duration_minutes=self.duration_minutes,
            feature_name=self.feature_name,
            null_ratio=self.null_ratio,
            attempts=self.attempts,
            created_at=self.created_at,
            updated_at=self.updated_at,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.label)


def new_topic_adjustment(code: str, label: str) -> TopicAdjustment:
    """Starts a topic adjustment in status created."""
    return TopicAdjustment(
        code=code,
        label=label,
        duration_minutes=0,
        feature_name="",
        null_ratio=0.0,
        attempts=0,
        created_at=0,
        updated_at=0,
        status=TopicAdjustmentStatus.CREATED,
    )


class TopicAdjustmentRule(Protocol):
    """A rule a topic adjustment must pass. Check returns its problems, or none."""

    def check(self, item: TopicAdjustment) -> list[str]: ...


@dataclass
class TopicAdjustmentRequiredCodeRule:
    message: str

    def check(self, item: TopicAdjustment) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class TopicAdjustmentLabelLengthRule:
    max_length: int

    def check(self, item: TopicAdjustment) -> list[str]:
        size = len(item.label)
        if size > self.max_length:
            return [f"label is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class TopicAdjustmentCodeLengthRule:
    max_length: int

    def check(self, item: TopicAdjustment) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class TopicAdjustmentAllowedCodeRule:
    allowed: list[str]

    def check(self, item: TopicAdjustment) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.code) in self.allowed:
            return [f"code {item.code} is inconsistent"]
        return []


@dataclass
class TopicAdjustmentRequiredFeatureNameRule:
    message: str

    def check(self, item: TopicAdjustment) -> list[str]:
        if item.feature_name.strip() == "":
            return [self.message]
        return []


@dataclass
class TopicAdjustmentValidator:
    """Runs every rule of a topic adjustment."""

    rules: list[TopicAdjustmentRule]

    def validate(self, item: TopicAdjustment) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: TopicAdjustment) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[TopicAdjustment]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_topic_adjustment_validator() -> TopicAdjustmentValidator:
    return TopicAdjustmentValidator(
        rules=[TopicAdjustmentRequiredCodeRule(message="topic adjustment needs this field"), TopicAdjustmentLabelLengthRule(max_length=64), TopicAdjustmentCodeLengthRule(max_length=80), TopicAdjustmentAllowedCodeRule(allowed=["regional", "scheduled", "global"]), TopicAdjustmentRequiredFeatureNameRule(message="topic adjustment needs a value")],
    )


class TopicAdjustmentStore(Protocol):
    """Keeps topic adjustments by code."""

    def find(self, code: str) -> TopicAdjustment | None: ...

    def save(self, item: TopicAdjustment) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[TopicAdjustment]: ...


@dataclass
class MemoryTopicAdjustmentStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, TopicAdjustment]
    order: list[str]

    def find(self, code: str) -> TopicAdjustment | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: TopicAdjustment) -> None:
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

    def list(self) -> list[TopicAdjustment]:
        out: list[TopicAdjustment] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_topic_adjustment_store() -> TopicAdjustmentStore:
    return MemoryTopicAdjustmentStore(items={}, order=[])


@dataclass
class CachedTopicAdjustmentStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryTopicAdjustmentStore
    entries: dict[str, TopicAdjustment]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> TopicAdjustment | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> TopicAdjustment | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: TopicAdjustment) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[TopicAdjustment]:
        return self.inner.list()


def new_cached_topic_adjustment_store(
    inner: MemoryTopicAdjustmentStore,
    ttl: int,
    clock: Clock,
) -> TopicAdjustmentStore:
    return CachedTopicAdjustmentStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class TopicAdjustmentQuery:
    """Selects topic adjustments. Empty fields match all."""

    label: str
    min_null_ratio: float
    statuses: list[str]
    limit: int

    def matches(self, item: TopicAdjustment) -> bool:
        if self.label != "" and normalize(item.label) != normalize(self.label):
            return False
        if item.null_ratio < self.min_null_ratio:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[TopicAdjustment]) -> list[TopicAdjustment]:
        matched: list[TopicAdjustment] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_topic_adjustments(store: TopicAdjustmentStore, query: TopicAdjustmentQuery) -> list[TopicAdjustment]:
    return query.apply(store.list())


@dataclass
class TopicAdjustmentView:
    """How screens and exports show a topic adjustment."""

    code: str
    label: str
    duration_minutes: str
    feature_name: str
    null_ratio_text: str
    attempts: str
    created_at: str
    updated_at_text: str
    status_label: str


def to_topic_adjustment_view(item: TopicAdjustment) -> TopicAdjustmentView:
    return TopicAdjustmentView(
        code=item.code,
        label=item.label,
        duration_minutes=str(item.duration_minutes),
        feature_name=truncate(item.feature_name, 40),
        null_ratio_text=format(item.null_ratio, ".2f"),
        attempts=str(item.attempts),
        created_at=str(item.created_at),
        updated_at_text=str(item.updated_at),
        status_label=f"{item.status}".upper(),
    )


def to_topic_adjustment_views(items: list[TopicAdjustment]) -> list[TopicAdjustmentView]:
    views: list[TopicAdjustmentView] = []
    for item in items:
        views.append(to_topic_adjustment_view(item))
    return views


def sum_topic_adjustment_view(view: TopicAdjustmentView) -> float:
    parsed_duration_minutes = int(view.duration_minutes)
    parsed_null_ratio = float(view.null_ratio_text)
    parsed_attempts = int(view.attempts)
    return float(parsed_duration_minutes) + parsed_null_ratio + float(parsed_attempts)


@dataclass
class TopicAdjustmentReport:
    """Totals of topic adjustments by label."""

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


def build_topic_adjustment_report(title: str, items: list[TopicAdjustment], clock: Clock) -> TopicAdjustmentReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        # Closed records count too.
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.effective_total()
        counts[key] = counts.get(key, 0) + 1
    return TopicAdjustmentReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class TopicAdjustmentWorkflow:
    """Moves topic adjustments through their life cycle and keeps a journal of what it did."""

    store: TopicAdjustmentStore
    validator: TopicAdjustmentValidator
    clock: Clock
    journal: list[str]

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def submit(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"topic adjustment {code} not found")
        self.validator.require_valid(item)
        item.move_to(TopicAdjustmentStatus.VALIDATED)
        self.store.save(item)
        self._note(f"{code} is validated")

    def finish(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"topic adjustment {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(TopicAdjustmentStatus.RETIRED)
        self.store.save(item)
        self._note(f"{code} is retired: {reason}")

    def review_stale(self, cutoff: int) -> int:
        changed = 0
        for item in self.store.list():
            if item.is_terminal():
                continue
            if item.created_at > cutoff:
                continue
            problems = self.validator.validate(item)
            if len(problems) == 0:
                continue
            self._note(f"{item.code} needs attention: {', '.join(problems)}")
            changed += 1
        return changed


def new_topic_adjustment_workflow(store: TopicAdjustmentStore, clock: Clock) -> TopicAdjustmentWorkflow:
    return TopicAdjustmentWorkflow(
        store=store,
        validator=default_topic_adjustment_validator(),
        clock=clock,
        journal=[],
    )


def classify_topic_adjustment(score: float) -> str:
    """Names the band a topic adjustment score falls in."""
    if score < 52.1:
        return "critical"
    if score < 59.3:
        return "minimal"
    if score < 82.5:
        return "watch"
    return "elevated"


def topic_adjustment_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 9)) * 2.82
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def merge_topic_adjustment_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def summarize_capped_replay_preferences_for_adjustment(items: list[CappedReplayPreference]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.net_volume()
    return totals


def derive_topic_adjustments_from_preference(items: list[CappedReplayPreference]) -> list[TopicAdjustment]:
    out: list[TopicAdjustment] = []
    for item in items:
        derived = new_topic_adjustment(item.code + "-plan", item.label())
        out.append(derived)
    return out


def merge_topic_adjustment(item: TopicAdjustment) -> str:
    return classify_scheduled_replay_schedule(item.effective_total())

"""Scheduled schedule items: the record, its validation rules, stores, views, policies, and what it derives from other
records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.notebooks.notebook.slot.adaptive_notebook_metric import (
    AdaptiveNotebookMetric,
    normalize_adaptive_notebook_metric_code,
)
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize, truncate


class ScheduledScheduleItemStatus(StrEnum):
    """Where a scheduled schedule item is in its life cycle."""

    NEW = "new"
    QUEUED = "queued"
    RUNNING = "running"
    DONE = "done"
    FAILED = "failed"


@dataclass
class ScheduledScheduleItem:
    """A scheduled schedule item. Its code is unique within a tenant."""

    code: str
    title: str
    archived: bool
    watermark: int
    model_id: str
    threshold: float
    channel: str
    sequence: int
    segment: str
    schema_version: int
    status: ScheduledScheduleItemStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ScheduledScheduleItemStatus.FAILED:
                return True
        return False

    def can_move_to(self, next_: ScheduledScheduleItemStatus) -> bool:
        match self.status:
            case ScheduledScheduleItemStatus.NEW:
                match next_:
                    case ScheduledScheduleItemStatus.DONE:
                        return True
                return False
            case ScheduledScheduleItemStatus.QUEUED:
                return next_ == ScheduledScheduleItemStatus.RUNNING
            case ScheduledScheduleItemStatus.RUNNING:
                match next_:
                    case ScheduledScheduleItemStatus.DONE | ScheduledScheduleItemStatus.FAILED:
                        return True
                return False
            case ScheduledScheduleItemStatus.DONE:
                return next_ == ScheduledScheduleItemStatus.FAILED
        return False

    def move_to(self, next_: ScheduledScheduleItemStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"scheduled schedule item {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.schema_version += 1

    def label(self) -> str:
        return f"{self.code} / {self.title}"

    def weighted_exposure(self) -> float:
        return round(float(self.schema_version) - self.threshold, 2)

    def copy(self) -> ScheduledScheduleItem:
        return ScheduledScheduleItem(
            code=self.code,
            title=self.title,
            archived=self.archived,
            watermark=self.watermark,
            model_id=self.model_id,
            threshold=self.threshold,
            channel=self.channel,
            sequence=self.sequence,
            segment=self.segment,
            schema_version=self.schema_version,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.channel)


def new_scheduled_schedule_item(code: str, title: str) -> ScheduledScheduleItem:
    """Starts a scheduled schedule item in status new."""
    return ScheduledScheduleItem(
        code=code,
        title=title,
        archived=False,
        watermark=0,
        model_id="",
        threshold=0.0,
        channel="",
        sequence=0,
        segment="",
        schema_version=0,
        status=ScheduledScheduleItemStatus.NEW,
    )


class ScheduledScheduleItemRule(Protocol):
    """A rule a scheduled schedule item must pass. Check returns its problems, or none."""

    def check(self, item: ScheduledScheduleItem) -> list[str]: ...


@dataclass
class ScheduledScheduleItemModelIdLengthRule:
    max_length: int

    def check(self, item: ScheduledScheduleItem) -> list[str]:
        size = len(item.model_id)
        if size > self.max_length:
            return [f"model id is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ScheduledScheduleItemTitleLengthRule:
    max_length: int

    def check(self, item: ScheduledScheduleItem) -> list[str]:
        size = len(item.title)
        if size > self.max_length:
            return [f"title is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ScheduledScheduleItemRequiredModelIdRule:
    message: str

    def check(self, item: ScheduledScheduleItem) -> list[str]:
        if item.model_id.strip() == "":
            return [self.message]
        return []


@dataclass
class ScheduledScheduleItemAllowedTitleRule:
    allowed: list[str]

    def check(self, item: ScheduledScheduleItem) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.title) in self.allowed:
            return [f"title {item.title} is below minimum"]
        return []


@dataclass
class ScheduledScheduleItemValidator:
    """Runs every rule of a scheduled schedule item."""

    rules: list[ScheduledScheduleItemRule]

    def validate(self, item: ScheduledScheduleItem) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: ScheduledScheduleItem) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[ScheduledScheduleItem]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_scheduled_schedule_item_validator() -> ScheduledScheduleItemValidator:
    return ScheduledScheduleItemValidator(
        rules=[ScheduledScheduleItemModelIdLengthRule(max_length=16), ScheduledScheduleItemTitleLengthRule(max_length=3600), ScheduledScheduleItemRequiredModelIdRule(message="scheduled schedule item needs this field"), ScheduledScheduleItemAllowedTitleRule(allowed=["batched", "strict"])],
    )


class ScheduledScheduleItemStore(Protocol):
    """Keeps scheduled schedule items by code."""

    def find(self, code: str) -> ScheduledScheduleItem | None: ...

    def save(self, item: ScheduledScheduleItem) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[ScheduledScheduleItem]: ...


@dataclass
class MemoryScheduledScheduleItemStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, ScheduledScheduleItem]
    order: list[str]

    def find(self, code: str) -> ScheduledScheduleItem | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: ScheduledScheduleItem) -> None:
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

    def list(self) -> list[ScheduledScheduleItem]:
        out: list[ScheduledScheduleItem] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_scheduled_schedule_item_store() -> ScheduledScheduleItemStore:
    return MemoryScheduledScheduleItemStore(items={}, order=[])


@dataclass
class CachedScheduledScheduleItemStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryScheduledScheduleItemStore
    entries: dict[str, ScheduledScheduleItem]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> ScheduledScheduleItem | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> ScheduledScheduleItem | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: ScheduledScheduleItem) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[ScheduledScheduleItem]:
        return self.inner.list()


def new_cached_scheduled_schedule_item_store(
    inner: MemoryScheduledScheduleItemStore,
    ttl: int,
    clock: Clock,
) -> ScheduledScheduleItemStore:
    return CachedScheduledScheduleItemStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class ScheduledScheduleItemQuery:
    """Selects scheduled schedule items. Empty fields match all."""

    channel: str
    min_schema_version: int
    statuses: list[str]
    limit: int

    def matches(self, item: ScheduledScheduleItem) -> bool:
        if self.channel != "" and normalize(item.channel) != normalize(self.channel):
            return False
        if item.schema_version < self.min_schema_version:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[ScheduledScheduleItem]) -> list[ScheduledScheduleItem]:
        matched: list[ScheduledScheduleItem] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_scheduled_schedule_items(
    store: ScheduledScheduleItemStore,
    query: ScheduledScheduleItemQuery,
) -> list[ScheduledScheduleItem]:
    return query.apply(store.list())


@dataclass
class ScheduledScheduleItemView:
    """How screens and exports show a scheduled schedule item."""

    code_text: str
    title: str
    archived_text: str
    watermark: str
    model_id_text: str
    threshold_text: str
    channel_text: str
    sequence_text: str
    segment: str
    schema_version_text: str
    status_label: str


def to_scheduled_schedule_item_view(item: ScheduledScheduleItem) -> ScheduledScheduleItemView:
    return ScheduledScheduleItemView(
        code_text=truncate(item.code, 120),
        title=truncate(item.title, 40),
        archived_text=f"{item.archived}",
        watermark=str(item.watermark),
        model_id_text=truncate(item.model_id, 80),
        threshold_text=format(item.threshold, ".2f"),
        channel_text=item.channel,
        sequence_text=str(item.sequence),
        segment=item.segment,
        schema_version_text=str(item.schema_version),
        status_label=f"{item.status}".upper(),
    )


def to_scheduled_schedule_item_views(items: list[ScheduledScheduleItem]) -> list[ScheduledScheduleItemView]:
    views: list[ScheduledScheduleItemView] = []
    for item in items:
        views.append(to_scheduled_schedule_item_view(item))
    return views


def sum_scheduled_schedule_item_view(view: ScheduledScheduleItemView) -> float:
    parsed_watermark = int(view.watermark)
    parsed_threshold = float(view.threshold_text)
    parsed_sequence = int(view.sequence_text)
    return float(parsed_watermark) + parsed_threshold + float(parsed_sequence)


def scheduled_schedule_item_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 4927.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 4927.0:
            break
        spent += amount
        accepted += 1
    return accepted


def probe_scheduled_schedule_item() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("scheduled-schedule-item")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 2)
    except ValueError:
        return -1
    calls += used
    return calls


def normalize_scheduled_schedule_item_code(code: str) -> str:
    """Puts a scheduled schedule item code in its canonical SSI- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("SSI-"):
        return clean
    return f"SSI-{clean.replace(' ', '-')}"


def scheduled_schedule_item_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 300:
        return 0
    return span // 60


def summarize_adaptive_notebook_metrics_for_item(items: list[AdaptiveNotebookMetric]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.measured_value()
    return totals


def derive_scheduled_schedule_items_from_metric(items: list[AdaptiveNotebookMetric]) -> list[ScheduledScheduleItem]:
    out: list[ScheduledScheduleItem] = []
    for item in items:
        derived = new_scheduled_schedule_item(item.code + "-copy", item.label())
        out.append(derived)
    return out


def merge_scheduled_schedule_item(item: ScheduledScheduleItem) -> str:
    return normalize_adaptive_notebook_metric_code(item.code)

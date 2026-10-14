"""Topic templates: the record, its stores, views, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take, unique_strings
from acme_data.kit.numbers import clamp
from acme_data.kit.text import normalize, truncate


class TopicTemplateStatus(StrEnum):
    """Where a topic template is in its life cycle."""

    NEW = "new"
    QUEUED = "queued"
    RUNNING = "running"
    DONE = "done"
    FAILED = "failed"


@dataclass
class TopicTemplate:
    """The record of a topic template and its current status."""

    code: str
    title: str
    sequence: int
    partition: str
    retries: int
    pinned: bool
    model_id: str
    external_ref: str
    status: TopicTemplateStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case TopicTemplateStatus.FAILED:
                return True
        return False

    def can_move_to(self, next_: TopicTemplateStatus) -> bool:
        match self.status:
            case TopicTemplateStatus.NEW:
                match next_:
                    case TopicTemplateStatus.RUNNING:
                        return True
                return False
            case TopicTemplateStatus.QUEUED:
                match next_:
                    case TopicTemplateStatus.FAILED:
                        return True
                return False
            case TopicTemplateStatus.RUNNING:
                match next_:
                    case TopicTemplateStatus.DONE | TopicTemplateStatus.FAILED:
                        return True
                return False
            case TopicTemplateStatus.DONE:
                return next_ == TopicTemplateStatus.FAILED
        return False

    def move_to(self, next_: TopicTemplateStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"topic template {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code} [{self.title}]"

    def effective_value(self) -> float:
        return round(float(self.sequence) + float(self.retries), 2)

    def copy(self) -> TopicTemplate:
        return TopicTemplate(
            code=self.code,
            title=self.title,
            sequence=self.sequence,
            partition=self.partition,
            retries=self.retries,
            pinned=self.pinned,
            model_id=self.model_id,
            external_ref=self.external_ref,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.title)


def new_topic_template(code: str, title: str) -> TopicTemplate:
    """Starts a topic template in status new."""
    return TopicTemplate(
        code=code,
        title=title,
        sequence=0,
        partition="",
        retries=0,
        pinned=False,
        model_id="",
        external_ref="",
        status=TopicTemplateStatus.NEW,
    )


class TopicTemplateStore(Protocol):
    """Keeps topic templates by code."""

    def find(self, code: str) -> TopicTemplate | None: ...

    def save(self, item: TopicTemplate) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[TopicTemplate]: ...


@dataclass
class MemoryTopicTemplateStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, TopicTemplate]
    order: list[str]

    def find(self, code: str) -> TopicTemplate | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: TopicTemplate) -> None:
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

    def list(self) -> list[TopicTemplate]:
        out: list[TopicTemplate] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_topic_template_store() -> TopicTemplateStore:
    return MemoryTopicTemplateStore(items={}, order=[])


@dataclass
class CachedTopicTemplateStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryTopicTemplateStore
    entries: dict[str, TopicTemplate]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> TopicTemplate | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> TopicTemplate | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: TopicTemplate) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[TopicTemplate]:
        return self.inner.list()


def new_cached_topic_template_store(inner: MemoryTopicTemplateStore, ttl: int, clock: Clock) -> TopicTemplateStore:
    return CachedTopicTemplateStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class TopicTemplateQuery:
    """Selects topic templates. Empty fields match all."""

    title: str
    min_retries: int
    statuses: list[str]
    limit: int

    def matches(self, item: TopicTemplate) -> bool:
        if self.title != "" and normalize(item.title) != normalize(self.title):
            return False
        if item.retries < self.min_retries:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[TopicTemplate]) -> list[TopicTemplate]:
        matched: list[TopicTemplate] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_topic_templates(store: TopicTemplateStore, query: TopicTemplateQuery) -> list[TopicTemplate]:
    return query.apply(store.list())


@dataclass
class TopicTemplateView:
    """How screens and exports show a topic template."""

    code: str
    title: str
    sequence_text: str
    partition_text: str
    retries: str
    pinned: str
    model_id_text: str
    external_ref: str
    status_label: str


def to_topic_template_view(item: TopicTemplate) -> TopicTemplateView:
    return TopicTemplateView(
        code=truncate(item.code, 64),
        title=item.title,
        sequence_text=str(item.sequence),
        partition_text=item.partition,
        retries=str(item.retries),
        pinned=f"{item.pinned}",
        model_id_text=item.model_id,
        external_ref=item.external_ref,
        status_label=f"{item.status}".upper(),
    )


def to_topic_template_views(items: list[TopicTemplate]) -> list[TopicTemplateView]:
    views: list[TopicTemplateView] = []
    for item in items:
        views.append(to_topic_template_view(item))
    return views


def sum_topic_template_view(view: TopicTemplateView) -> float:
    parsed_sequence = int(view.sequence_text)
    parsed_retries = int(view.retries)
    return float(parsed_sequence) + float(parsed_retries)


def topic_template_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 5)) * 2.01
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def normalize_topic_template_code(code: str) -> str:
    """Puts a topic template code in its canonical TT- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("TT-"):
        return clean
    return f"TT-{clean.replace(' ', '-')}"


def merge_topic_template_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def topic_template_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 28019.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 28019.0:
            break
        spent += amount
        accepted += 1
    return accepted

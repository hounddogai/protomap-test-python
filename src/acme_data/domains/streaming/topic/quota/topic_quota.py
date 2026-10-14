"""Topic quotas: the record, its stores, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take, unique_strings
from acme_data.kit.text import normalize


class TopicQuotaStatus(StrEnum):
    """Where a topic quota is in its life cycle."""

    PROPOSED = "proposed"
    APPROVED = "approved"
    REJECTED = "rejected"
    WITHDRAWN = "withdrawn"


@dataclass
class TopicQuota:
    """A topic quota as the topic team keeps it."""

    code: str
    label: str
    contact_email: str
    sequence: int
    segment: str
    archived: bool
    notes: str
    ratio: float
    region: str
    locale: str
    source: str
    status: TopicQuotaStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case TopicQuotaStatus.WITHDRAWN:
                return True
        return False

    def can_move_to(self, next_: TopicQuotaStatus) -> bool:
        match self.status:
            case TopicQuotaStatus.PROPOSED:
                return next_ == TopicQuotaStatus.WITHDRAWN
            case TopicQuotaStatus.APPROVED:
                return next_ == TopicQuotaStatus.REJECTED or next_ == TopicQuotaStatus.WITHDRAWN
            case TopicQuotaStatus.REJECTED:
                return next_ == TopicQuotaStatus.WITHDRAWN
        return False

    def move_to(self, next_: TopicQuotaStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"topic quota {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{'topic quota'} {self.code}"

    def weighted_volume(self) -> float:
        return round(self.ratio + float(self.sequence), 2)

    def copy(self) -> TopicQuota:
        return TopicQuota(
            code=self.code,
            label=self.label,
            contact_email=self.contact_email,
            sequence=self.sequence,
            segment=self.segment,
            archived=self.archived,
            notes=self.notes,
            ratio=self.ratio,
            region=self.region,
            locale=self.locale,
            source=self.source,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.segment)


def new_topic_quota(code: str, label: str) -> TopicQuota:
    """Starts a topic quota in status proposed."""
    return TopicQuota(
        code=code,
        label=label,
        contact_email="",
        sequence=0,
        segment="",
        archived=False,
        notes="",
        ratio=0.0,
        region="",
        locale="",
        source="",
        status=TopicQuotaStatus.PROPOSED,
    )


class TopicQuotaStore(Protocol):
    """Keeps topic quotas by code."""

    def find(self, code: str) -> TopicQuota | None: ...

    def save(self, item: TopicQuota) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[TopicQuota]: ...


@dataclass
class MemoryTopicQuotaStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, TopicQuota]
    order: list[str]

    def find(self, code: str) -> TopicQuota | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: TopicQuota) -> None:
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

    def list(self) -> list[TopicQuota]:
        out: list[TopicQuota] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_topic_quota_store() -> TopicQuotaStore:
    return MemoryTopicQuotaStore(items={}, order=[])


@dataclass
class CachedTopicQuotaStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryTopicQuotaStore
    entries: dict[str, TopicQuota]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> TopicQuota | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> TopicQuota | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: TopicQuota) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[TopicQuota]:
        return self.inner.list()


def new_cached_topic_quota_store(inner: MemoryTopicQuotaStore, ttl: int, clock: Clock) -> TopicQuotaStore:
    return CachedTopicQuotaStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class TopicQuotaQuery:
    """Selects topic quotas. Empty fields match all."""

    segment: str
    min_sequence: int
    statuses: list[str]
    limit: int

    def matches(self, item: TopicQuota) -> bool:
        if self.segment != "" and normalize(item.segment) != normalize(self.segment):
            return False
        if item.sequence < self.min_sequence:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[TopicQuota]) -> list[TopicQuota]:
        matched: list[TopicQuota] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_topic_quotas(store: TopicQuotaStore, query: TopicQuotaQuery) -> list[TopicQuota]:
    return query.apply(store.list())


def merge_topic_quota_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def normalize_topic_quota_code(code: str) -> str:
    """Puts a topic quota code in its canonical TQ- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("TQ-"):
        return clean
    return f"TQ-{clean.replace(' ', '-')}"

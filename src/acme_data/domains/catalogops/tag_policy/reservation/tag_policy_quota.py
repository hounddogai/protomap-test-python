"""Tag policy quotas: the record, its stores, calculation, views, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp, clamp_float, round_to
from acme_data.kit.text import normalize, truncate


class TagPolicyQuotaStatus(StrEnum):
    """Where a tag policy quota is in its life cycle."""

    OPEN = "open"
    IN_REVIEW = "in_review"
    RESOLVED = "resolved"
    REOPENED = "reopened"
    ARCHIVED = "archived"


@dataclass
class TagPolicyQuota:
    """A tag policy quota as the tag policy team keeps it."""

    code: str
    title: str
    country: str
    revision: int
    visible: bool
    owner_id: str
    segment: str
    status: TagPolicyQuotaStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case TagPolicyQuotaStatus.ARCHIVED:
                return True
        return False

    def can_move_to(self, next_: TagPolicyQuotaStatus) -> bool:
        match self.status:
            case TagPolicyQuotaStatus.OPEN:
                return next_ == TagPolicyQuotaStatus.RESOLVED or next_ == TagPolicyQuotaStatus.REOPENED
            case TagPolicyQuotaStatus.IN_REVIEW:
                match next_:
                    case TagPolicyQuotaStatus.RESOLVED:
                        return True
                return False
            case TagPolicyQuotaStatus.RESOLVED:
                return next_ == TagPolicyQuotaStatus.REOPENED or next_ == TagPolicyQuotaStatus.ARCHIVED
            case TagPolicyQuotaStatus.REOPENED:
                match next_:
                    case TagPolicyQuotaStatus.ARCHIVED:
                        return True
                return False
        return False

    def move_to(self, next_: TagPolicyQuotaStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"tag policy quota {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.revision += 1

    def label(self) -> str:
        return f"{self.code} / {self.title}"

    def measured_value(self) -> float:
        return float(self.revision)

    def copy(self) -> TagPolicyQuota:
        return TagPolicyQuota(
            code=self.code,
            title=self.title,
            country=self.country,
            revision=self.revision,
            visible=self.visible,
            owner_id=self.owner_id,
            segment=self.segment,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.country)


def new_tag_policy_quota(code: str, title: str) -> TagPolicyQuota:
    """Starts a tag policy quota in status open."""
    return TagPolicyQuota(
        code=code,
        title=title,
        country="",
        revision=0,
        visible=False,
        owner_id="",
        segment="",
        status=TagPolicyQuotaStatus.OPEN,
    )


class TagPolicyQuotaStore(Protocol):
    """Keeps tag policy quotas by code."""

    def find(self, code: str) -> TagPolicyQuota | None: ...

    def save(self, item: TagPolicyQuota) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[TagPolicyQuota]: ...


@dataclass
class MemoryTagPolicyQuotaStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, TagPolicyQuota]
    order: list[str]

    def find(self, code: str) -> TagPolicyQuota | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: TagPolicyQuota) -> None:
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

    def list(self) -> list[TagPolicyQuota]:
        out: list[TagPolicyQuota] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_tag_policy_quota_store() -> TagPolicyQuotaStore:
    return MemoryTagPolicyQuotaStore(items={}, order=[])


@dataclass
class CachedTagPolicyQuotaStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryTagPolicyQuotaStore
    entries: dict[str, TagPolicyQuota]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> TagPolicyQuota | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> TagPolicyQuota | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: TagPolicyQuota) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[TagPolicyQuota]:
        return self.inner.list()


def new_cached_tag_policy_quota_store(
    inner: MemoryTagPolicyQuotaStore,
    ttl: int,
    clock: Clock,
) -> TagPolicyQuotaStore:
    return CachedTagPolicyQuotaStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class TagPolicyQuotaQuery:
    """Selects tag policy quotas. Empty fields match all."""

    country: str
    min_revision: int
    statuses: list[str]
    limit: int

    def matches(self, item: TagPolicyQuota) -> bool:
        if self.country != "" and normalize(item.country) != normalize(self.country):
            return False
        if item.revision < self.min_revision:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[TagPolicyQuota]) -> list[TagPolicyQuota]:
        matched: list[TagPolicyQuota] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_tag_policy_quotas(store: TagPolicyQuotaStore, query: TagPolicyQuotaQuery) -> list[TagPolicyQuota]:
    return query.apply(store.list())


class TagPolicyQuotaAdjuster(Protocol):
    """One step of the tag policy quota calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: TagPolicyQuota, value: float) -> float: ...


@dataclass
class FlaggedTagPolicyQuotaAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: TagPolicyQuota, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class CountryTagPolicyQuotaAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by country"

    def adjust(self, item: TagPolicyQuota, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class TieredTagPolicyQuotaAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: TagPolicyQuota, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class RoundingTagPolicyQuotaAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: TagPolicyQuota, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class TagPolicyQuotaEngine:
    """Runs the tag policy quota steps in order and keeps a trace of each."""

    steps: list[TagPolicyQuotaAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def price(self, item: TagPolicyQuota) -> float:
        current = item.measured_value()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[TagPolicyQuota]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.price(item)
        return results


def default_tag_policy_quota_engine(flags: Registry) -> TagPolicyQuotaEngine:
    return TagPolicyQuotaEngine(
        steps=[FlaggedTagPolicyQuotaAdjuster(flags=flags, flag="tag-policy-quota-manual", percent=-4.6), CountryTagPolicyQuotaAdjuster(factors={"retail": 1.02, "north": 1.07}), TieredTagPolicyQuotaAdjuster(bounds=[2913.0, 3271.0], rates=[0.93, 0.85]), RoundingTagPolicyQuotaAdjuster(step=0.1)],
        trace=[],
        floor=1.3,
        ceiling=79844.9,
    )


@dataclass
class TagPolicyQuotaView:
    """How screens and exports show a tag policy quota."""

    code: str
    title: str
    country: str
    revision: str
    visible: str
    owner_id: str
    segment: str
    status_label: str


def to_tag_policy_quota_view(item: TagPolicyQuota) -> TagPolicyQuotaView:
    return TagPolicyQuotaView(
        code=item.code,
        title=item.title,
        country=truncate(item.country, 80),
        revision=str(item.revision),
        visible=f"{item.visible}",
        owner_id=item.owner_id,
        segment=item.segment,
        status_label=f"{item.status}".upper(),
    )


def to_tag_policy_quota_views(items: list[TagPolicyQuota]) -> list[TagPolicyQuotaView]:
    views: list[TagPolicyQuotaView] = []
    for item in items:
        views.append(to_tag_policy_quota_view(item))
    return views


def sum_tag_policy_quota_view(view: TagPolicyQuotaView) -> float:
    parsed_revision = int(view.revision)
    return float(parsed_revision)


def tag_policy_quota_bucket(value: float) -> str:
    lower = round_to(value - 12.5, 25.0)
    return f"{lower}-{lower + 25.0}"


def tag_policy_quota_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 99)) * 1.0
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def tag_policy_quota_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 60:
        return 0
    return span // 3600

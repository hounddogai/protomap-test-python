"""Tiered domain segments: the record, its stores, calculation, views, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take, unique_strings
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import round_to
from acme_data.kit.text import normalize, truncate


class TieredDomainSegmentStatus(StrEnum):
    """Where a tiered domain segment is in its life cycle."""

    REQUESTED = "requested"
    GRANTED = "granted"
    REVOKED = "revoked"
    EXPIRED = "expired"


@dataclass
class TieredDomainSegment:
    """A tiered domain segment as the domain team keeps it."""

    code: str
    title: str
    null_ratio: float
    discount: float
    archived: bool
    job_id: str
    retries: int
    amount: float
    budget: float
    priority: int
    watermark: int
    status: TieredDomainSegmentStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case TieredDomainSegmentStatus.EXPIRED:
                return True
        return False

    def can_move_to(self, next_: TieredDomainSegmentStatus) -> bool:
        match self.status:
            case TieredDomainSegmentStatus.REQUESTED:
                match next_:
                    case TieredDomainSegmentStatus.GRANTED:
                        return True
                return False
            case TieredDomainSegmentStatus.GRANTED:
                match next_:
                    case TieredDomainSegmentStatus.REVOKED:
                        return True
                return False
            case TieredDomainSegmentStatus.REVOKED:
                return next_ == TieredDomainSegmentStatus.EXPIRED
        return False

    def move_to(self, next_: TieredDomainSegmentStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"tiered domain segment {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code} ({self.title})"

    def effective_total(self) -> float:
        return round(self.amount + self.null_ratio, 2)

    def copy(self) -> TieredDomainSegment:
        return TieredDomainSegment(
            code=self.code,
            title=self.title,
            null_ratio=self.null_ratio,
            discount=self.discount,
            archived=self.archived,
            job_id=self.job_id,
            retries=self.retries,
            amount=self.amount,
            budget=self.budget,
            priority=self.priority,
            watermark=self.watermark,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.title)


def new_tiered_domain_segment(code: str, title: str) -> TieredDomainSegment:
    """Starts a tiered domain segment in status requested."""
    return TieredDomainSegment(
        code=code,
        title=title,
        null_ratio=0.0,
        discount=0.0,
        archived=False,
        job_id="",
        retries=0,
        amount=0.0,
        budget=0.0,
        priority=0,
        watermark=0,
        status=TieredDomainSegmentStatus.REQUESTED,
    )


class TieredDomainSegmentStore(Protocol):
    """Keeps tiered domain segments by code."""

    def find(self, code: str) -> TieredDomainSegment | None: ...

    def save(self, item: TieredDomainSegment) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[TieredDomainSegment]: ...


@dataclass
class MemoryTieredDomainSegmentStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, TieredDomainSegment]
    order: list[str]

    def find(self, code: str) -> TieredDomainSegment | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: TieredDomainSegment) -> None:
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

    def list(self) -> list[TieredDomainSegment]:
        out: list[TieredDomainSegment] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_tiered_domain_segment_store() -> TieredDomainSegmentStore:
    return MemoryTieredDomainSegmentStore(items={}, order=[])


@dataclass
class CachedTieredDomainSegmentStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryTieredDomainSegmentStore
    entries: dict[str, TieredDomainSegment]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> TieredDomainSegment | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> TieredDomainSegment | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: TieredDomainSegment) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[TieredDomainSegment]:
        return self.inner.list()


def new_cached_tiered_domain_segment_store(
    inner: MemoryTieredDomainSegmentStore,
    ttl: int,
    clock: Clock,
) -> TieredDomainSegmentStore:
    return CachedTieredDomainSegmentStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class TieredDomainSegmentQuery:
    """Selects tiered domain segments. Empty fields match all."""

    title: str
    min_discount: float
    statuses: list[str]
    limit: int

    def matches(self, item: TieredDomainSegment) -> bool:
        if self.title != "" and normalize(item.title) != normalize(self.title):
            return False
        if item.discount < self.min_discount:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[TieredDomainSegment]) -> list[TieredDomainSegment]:
        matched: list[TieredDomainSegment] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_tiered_domain_segments(
    store: TieredDomainSegmentStore,
    query: TieredDomainSegmentQuery,
) -> list[TieredDomainSegment]:
    return query.apply(store.list())


class TieredDomainSegmentAdjuster(Protocol):
    """One step of the tiered domain segment calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: TieredDomainSegment, value: float) -> float: ...


@dataclass
class TieredTieredDomainSegmentAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: TieredDomainSegment, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class MinimumTieredDomainSegmentAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: TieredDomainSegment, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class CapTieredDomainSegmentAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: TieredDomainSegment, value: float) -> float:
        return min(value, self.cap)


@dataclass
class TitleTieredDomainSegmentAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by title"

    def adjust(self, item: TieredDomainSegment, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class PercentTieredDomainSegmentAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: TieredDomainSegment, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class FlaggedTieredDomainSegmentAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: TieredDomainSegment, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class TieredDomainSegmentEngine:
    """Runs the tiered domain segment steps in order and keeps a trace of each."""

    steps: list[TieredDomainSegmentAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def compute(self, item: TieredDomainSegment) -> float:
        current = item.effective_total()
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

    def evaluate_all(self, items: list[TieredDomainSegment]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.compute(item)
        return results


def default_tiered_domain_segment_engine(flags: Registry) -> TieredDomainSegmentEngine:
    return TieredDomainSegmentEngine(
        steps=[TieredTieredDomainSegmentAdjuster(bounds=[4720.0, 6455.0, 8047.0], rates=[0.88, 1.2, 0.91]), MinimumTieredDomainSegmentAdjuster(minimum=25.8), CapTieredDomainSegmentAdjuster(cap=41426.0), TitleTieredDomainSegmentAdjuster(factors={"west": 1.39}), PercentTieredDomainSegmentAdjuster(percent=0.4), FlaggedTieredDomainSegmentAdjuster(flags=flags, flag="tiered-domain-segment-legacy", percent=2.6)],
        trace=[],
        floor=3.7,
        ceiling=19734.9,
    )


@dataclass
class TieredDomainSegmentView:
    """How screens and exports show a tiered domain segment."""

    code: str
    title_text: str
    null_ratio_text: str
    discount: str
    archived: str
    job_id_text: str
    retries: str
    amount: str
    budget_text: str
    priority: str
    watermark_text: str
    status_label: str


def to_tiered_domain_segment_view(item: TieredDomainSegment) -> TieredDomainSegmentView:
    return TieredDomainSegmentView(
        code=truncate(item.code, 64),
        title_text=item.title,
        null_ratio_text=format(item.null_ratio, ".2f"),
        discount=format(item.discount, ".2f"),
        archived=f"{item.archived}",
        job_id_text=item.job_id,
        retries=str(item.retries),
        amount=format(item.amount, ".2f"),
        budget_text=format(item.budget, ".2f"),
        priority=str(item.priority),
        watermark_text=str(item.watermark),
        status_label=f"{item.status}".upper(),
    )


def to_tiered_domain_segment_views(items: list[TieredDomainSegment]) -> list[TieredDomainSegmentView]:
    views: list[TieredDomainSegmentView] = []
    for item in items:
        views.append(to_tiered_domain_segment_view(item))
    return views


def sum_tiered_domain_segment_view(view: TieredDomainSegmentView) -> float:
    parsed_null_ratio = float(view.null_ratio_text)
    parsed_discount = float(view.discount)
    parsed_retries = int(view.retries)
    return parsed_null_ratio + parsed_discount + float(parsed_retries)


def merge_tiered_domain_segment_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def tiered_domain_segment_bucket(value: float) -> str:
    lower = round_to(value - 2.5, 5.0)
    return f"{lower}-{lower + 5.0}"


def normalize_tiered_domain_segment_code(code: str) -> str:
    """Puts a tiered domain segment code in its canonical TDS- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("TDS-"):
        return clean
    return f"TDS-{clean.replace(' ', '-')}"


def classify_tiered_domain_segment(score: float) -> str:
    """Names the band a tiered domain segment score falls in."""
    if score < 38.1:
        return "ok"
    if score < 49.7:
        return "medium"
    if score < 53.4:
        return "elevated"
    if score < 62.4:
        return "watch"
    return "low"

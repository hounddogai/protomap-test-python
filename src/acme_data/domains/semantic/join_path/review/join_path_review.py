"""Join path reviews: the record, its stores, calculation, views, reports, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp_float, percent
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class JoinPathReviewStatus(StrEnum):
    """Where a join path review is in its life cycle."""

    PROPOSED = "proposed"
    APPROVED = "approved"
    REJECTED = "rejected"
    WITHDRAWN = "withdrawn"


@dataclass
class JoinPathReview:
    """The record of a join path review and its current status."""

    code: str
    title: str
    owner_id: str
    job_id: str
    expires_at: int
    status: JoinPathReviewStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case JoinPathReviewStatus.WITHDRAWN:
                return True
        return False

    def can_move_to(self, next_: JoinPathReviewStatus) -> bool:
        match self.status:
            case JoinPathReviewStatus.PROPOSED:
                return next_ == JoinPathReviewStatus.WITHDRAWN
            case JoinPathReviewStatus.APPROVED:
                match next_:
                    case JoinPathReviewStatus.REJECTED | JoinPathReviewStatus.WITHDRAWN:
                        return True
                return False
            case JoinPathReviewStatus.REJECTED:
                match next_:
                    case JoinPathReviewStatus.WITHDRAWN:
                        return True
                return False
        return False

    def move_to(self, next_: JoinPathReviewStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"join path review {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.expires_at = int(time.time())

    def label(self) -> str:
        return f"{self.code} ({self.title})"

    def measured_value(self) -> float:
        return float(self.expires_at)

    def copy(self) -> JoinPathReview:
        return JoinPathReview(
            code=self.code,
            title=self.title,
            owner_id=self.owner_id,
            job_id=self.job_id,
            expires_at=self.expires_at,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.title)


def new_join_path_review(code: str, title: str) -> JoinPathReview:
    """Starts a join path review in status proposed."""
    return JoinPathReview(
        code=code,
        title=title,
        owner_id="",
        job_id="",
        expires_at=0,
        status=JoinPathReviewStatus.PROPOSED,
    )


class JoinPathReviewStore(Protocol):
    """Keeps join path reviews by code."""

    def find(self, code: str) -> JoinPathReview | None: ...

    def save(self, item: JoinPathReview) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[JoinPathReview]: ...


@dataclass
class MemoryJoinPathReviewStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, JoinPathReview]
    order: list[str]

    def find(self, code: str) -> JoinPathReview | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: JoinPathReview) -> None:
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

    def list(self) -> list[JoinPathReview]:
        out: list[JoinPathReview] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_join_path_review_store() -> JoinPathReviewStore:
    return MemoryJoinPathReviewStore(items={}, order=[])


@dataclass
class CachedJoinPathReviewStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryJoinPathReviewStore
    entries: dict[str, JoinPathReview]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> JoinPathReview | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> JoinPathReview | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: JoinPathReview) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[JoinPathReview]:
        return self.inner.list()


def new_cached_join_path_review_store(
    inner: MemoryJoinPathReviewStore,
    ttl: int,
    clock: Clock,
) -> JoinPathReviewStore:
    return CachedJoinPathReviewStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class JoinPathReviewQuery:
    """Selects join path reviews. Empty fields match all."""

    title: str
    min_expires_at: int
    statuses: list[str]
    limit: int

    def matches(self, item: JoinPathReview) -> bool:
        if self.title != "" and normalize(item.title) != normalize(self.title):
            return False
        if item.expires_at < self.min_expires_at:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[JoinPathReview]) -> list[JoinPathReview]:
        matched: list[JoinPathReview] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_join_path_reviews(store: JoinPathReviewStore, query: JoinPathReviewQuery) -> list[JoinPathReview]:
    return query.apply(store.list())


class JoinPathReviewModifier(Protocol):
    """One step of the join path review calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: JoinPathReview, value: float) -> float: ...


@dataclass
class CapJoinPathReviewAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: JoinPathReview, value: float) -> float:
        return min(value, self.cap)


@dataclass
class JoinPathReviewExpiresAtOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus expires at times {self.weight}"

    def adjust(self, item: JoinPathReview, value: float) -> float:
        return value + float(item.expires_at) * self.weight


@dataclass
class FlaggedJoinPathReviewAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: JoinPathReview, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class TitleJoinPathReviewAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by title"

    def adjust(self, item: JoinPathReview, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class MinimumJoinPathReviewAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: JoinPathReview, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class JoinPathReviewEngine:
    """Runs the join path review steps in order and keeps a trace of each."""

    steps: list[JoinPathReviewModifier]
    trace: list[str]
    floor: float
    ceiling: float

    def price(self, item: JoinPathReview) -> float:
        current = item.measured_value()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[JoinPathReview]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.price(item)
        return results


def default_join_path_review_engine(flags: Registry) -> JoinPathReviewEngine:
    return JoinPathReviewEngine(
        steps=[CapJoinPathReviewAdjuster(cap=1461.0), JoinPathReviewExpiresAtOffsetAdjuster(weight=0.11), FlaggedJoinPathReviewAdjuster(flags=flags, flag="join-path-review-default", percent=1.1), TitleJoinPathReviewAdjuster(factors={"north": 1.01, "retail": 1.09, "central": 1.1}), MinimumJoinPathReviewAdjuster(minimum=33.3)],
        trace=[],
        floor=0.2,
        ceiling=4617.7,
    )


@dataclass
class JoinPathReviewView:
    """How screens and exports show a join path review."""

    code_text: str
    title: str
    owner_id: str
    job_id_text: str
    expires_at_text: str
    status_label: str


def to_join_path_review_view(item: JoinPathReview) -> JoinPathReviewView:
    return JoinPathReviewView(
        code_text=truncate(item.code, 64),
        title=item.title,
        owner_id=truncate(item.owner_id, 80),
        job_id_text=item.job_id,
        expires_at_text=str(item.expires_at),
        status_label=f"{item.status}".upper(),
    )


def to_join_path_review_views(items: list[JoinPathReview]) -> list[JoinPathReviewView]:
    views: list[JoinPathReviewView] = []
    for item in items:
        views.append(to_join_path_review_view(item))
    return views


def sum_join_path_review_view(view: JoinPathReviewView) -> float:
    parsed_expires_at = int(view.expires_at_text)
    return float(parsed_expires_at)


@dataclass
class JoinPathReviewReport:
    """Totals of join path reviews by title."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["title", "count", "total", "share"])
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


def build_join_path_review_report(title: str, items: list[JoinPathReview], clock: Clock) -> JoinPathReviewReport:
    groups: dict[str, list[JoinPathReview]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[JoinPathReview] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.measured_value()), 2)
        counts[key] = len(members)
    return JoinPathReviewReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def probe_join_path_review() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("join-path-review")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 2)
    except ValueError:
        return -1
    calls += used
    return calls


def join_path_review_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 300:
        return 0
    return span // 60


def classify_join_path_review(score: float) -> str:
    """Names the band a join path review score falls in."""
    if score < 3.1:
        return "watch"
    if score < 40.9:
        return "critical"
    if score < 58.1:
        return "high"
    return "ok"


def normalize_join_path_review_code(code: str) -> str:
    """Puts a join path review code in its canonical JPR- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("JPR-"):
        return clean
    return f"JPR-{clean.replace(' ', '-')}"

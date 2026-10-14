"""View scores: the record, its stores, calculation, views, reports, policies, and what it derives from other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.semantic.view.segment.view_segment import ViewSegment
from acme_data.domains.semantic.view.segment.view_window import view_window_bucket
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take, unique_strings
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp, percent
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class ViewScoreStatus(StrEnum):
    """Where a view score is in its life cycle."""

    NEW = "new"
    QUEUED = "queued"
    RUNNING = "running"
    DONE = "done"
    FAILED = "failed"


@dataclass
class ViewScore:
    """The record of a view score and its current status."""

    code: str
    name: str
    locale: str
    amount: float
    priority: int
    retries: int
    attributes: dict[str, str]
    unit: str
    bytes_scanned: int
    null_ratio: float
    status: ViewScoreStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ViewScoreStatus.FAILED:
                return True
        return False

    def can_move_to(self, next_: ViewScoreStatus) -> bool:
        match self.status:
            case ViewScoreStatus.NEW:
                match next_:
                    case ViewScoreStatus.RUNNING | ViewScoreStatus.FAILED:
                        return True
                return False
            case ViewScoreStatus.QUEUED:
                return next_ == ViewScoreStatus.DONE
            case ViewScoreStatus.RUNNING:
                match next_:
                    case ViewScoreStatus.DONE:
                        return True
                return False
            case ViewScoreStatus.DONE:
                match next_:
                    case ViewScoreStatus.FAILED:
                        return True
                return False
        return False

    def move_to(self, next_: ViewScoreStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"view score {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code}: {self.name}"

    def attribute(self, key: str, fallback: str) -> str:
        found = self.attributes.get(key)
        if found is None:
            return fallback
        if found.strip() == "":
            return fallback
        return found

    def projected_value(self) -> float:
        return round(float(self.priority) - self.null_ratio, 2)

    def copy(self) -> ViewScore:
        return ViewScore(
            code=self.code,
            name=self.name,
            locale=self.locale,
            amount=self.amount,
            priority=self.priority,
            retries=self.retries,
            attributes=self.attributes,
            unit=self.unit,
            bytes_scanned=self.bytes_scanned,
            null_ratio=self.null_ratio,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.locale)


def new_view_score(code: str, name: str) -> ViewScore:
    """Starts a view score in status new."""
    return ViewScore(
        code=code,
        name=name,
        locale="",
        amount=0.0,
        priority=0,
        retries=0,
        attributes={},
        unit="",
        bytes_scanned=0,
        null_ratio=0.0,
        status=ViewScoreStatus.NEW,
    )


class ViewScoreStore(Protocol):
    """Keeps view scores by code."""

    def find(self, code: str) -> ViewScore | None: ...

    def save(self, item: ViewScore) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[ViewScore]: ...


@dataclass
class MemoryViewScoreStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, ViewScore]
    order: list[str]

    def find(self, code: str) -> ViewScore | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: ViewScore) -> None:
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

    def list(self) -> list[ViewScore]:
        out: list[ViewScore] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_view_score_store() -> ViewScoreStore:
    return MemoryViewScoreStore(items={}, order=[])


@dataclass
class CachedViewScoreStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryViewScoreStore
    entries: dict[str, ViewScore]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> ViewScore | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> ViewScore | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: ViewScore) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[ViewScore]:
        return self.inner.list()


def new_cached_view_score_store(inner: MemoryViewScoreStore, ttl: int, clock: Clock) -> ViewScoreStore:
    return CachedViewScoreStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class ViewScoreQuery:
    """Selects view scores. Empty fields match all."""

    locale: str
    min_priority: int
    statuses: list[str]
    limit: int

    def matches(self, item: ViewScore) -> bool:
        if self.locale != "" and normalize(item.locale) != normalize(self.locale):
            return False
        if item.priority < self.min_priority:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[ViewScore]) -> list[ViewScore]:
        matched: list[ViewScore] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_view_scores(store: ViewScoreStore, query: ViewScoreQuery) -> list[ViewScore]:
    return query.apply(store.list())


class ViewScoreStep(Protocol):
    """One step of the view score calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: ViewScore, value: float) -> float: ...


@dataclass
class LocaleViewScoreAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by locale"

    def adjust(self, item: ViewScore, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class FlaggedViewScoreAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: ViewScore, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class ViewScoreBytesScannedOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus bytes scanned times {self.weight}"

    def adjust(self, item: ViewScore, value: float) -> float:
        return value + float(item.bytes_scanned) * self.weight


@dataclass
class MinimumViewScoreAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: ViewScore, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class CapViewScoreAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: ViewScore, value: float) -> float:
        return min(value, self.cap)


@dataclass
class PercentViewScoreAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: ViewScore, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class ViewScoreEngine:
    """Runs the view score steps in order and keeps a trace of each."""

    steps: list[ViewScoreStep]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: ViewScore) -> float:
        current = item.projected_value()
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

    def evaluate_all(self, items: list[ViewScore]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_view_score_engine(flags: Registry) -> ViewScoreEngine:
    return ViewScoreEngine(
        steps=[LocaleViewScoreAdjuster(factors={"central": 1.37}), FlaggedViewScoreAdjuster(flags=flags, flag="view-score-global", percent=-7.1), ViewScoreBytesScannedOffsetAdjuster(weight=1.45), MinimumViewScoreAdjuster(minimum=2.4), CapViewScoreAdjuster(cap=18400.0), PercentViewScoreAdjuster(percent=-0.8)],
        trace=[],
        floor=1.6,
        ceiling=31466.8,
    )


@dataclass
class ViewScoreView:
    """How screens and exports show a view score."""

    code: str
    name: str
    locale_text: str
    amount_text: str
    priority: str
    retries: str
    unit: str
    bytes_scanned: str
    null_ratio: str
    status_label: str


def to_view_score_view(item: ViewScore) -> ViewScoreView:
    return ViewScoreView(
        code=truncate(item.code, 120),
        name=item.name,
        locale_text=item.locale,
        amount_text=format(item.amount, ".2f"),
        priority=str(item.priority),
        retries=str(item.retries),
        unit=item.unit,
        bytes_scanned=str(item.bytes_scanned),
        null_ratio=format(item.null_ratio, ".2f"),
        status_label=f"{item.status}".upper(),
    )


def to_view_score_views(items: list[ViewScore]) -> list[ViewScoreView]:
    views: list[ViewScoreView] = []
    for item in items:
        views.append(to_view_score_view(item))
    return views


def sum_view_score_view(view: ViewScoreView) -> float:
    parsed_amount = float(view.amount_text)
    parsed_priority = int(view.priority)
    parsed_retries = int(view.retries)
    return parsed_amount + float(parsed_priority) + float(parsed_retries)


@dataclass
class ViewScoreReport:
    """Totals of view scores by locale."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["locale", "count", "total", "share"])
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


def build_view_score_report(title: str, items: list[ViewScore], clock: Clock) -> ViewScoreReport:
    groups: dict[str, list[ViewScore]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[ViewScore] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.projected_value()), 2)
        counts[key] = len(members)
    return ViewScoreReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def probe_view_score() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("view-score")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 3)
    except ValueError:
        return -1
    calls += used
    return calls


def view_score_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 99)) * 2.48
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def merge_view_score_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def view_score_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 48982.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 48982.0:
            break
        spent += amount
        accepted += 1
    return accepted


def summarize_view_segments_for_score(items: list[ViewSegment]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.weighted_load()
    return totals


def derive_view_scores_from_segment(items: list[ViewSegment]) -> list[ViewScore]:
    out: list[ViewScore] = []
    for item in items:
        derived = new_view_score(item.code + "-next", item.display_label())
        out.append(derived)
    return out


def summarize_view_score(item: ViewScore) -> str:
    return view_window_bucket(item.projected_value())

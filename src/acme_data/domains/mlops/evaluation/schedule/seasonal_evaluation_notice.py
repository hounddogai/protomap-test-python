"""Seasonal evaluation notices: the record, its stores, calculation, views, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.numbers import clamp, round_to
from acme_data.kit.text import normalize, truncate


class SeasonalEvaluationNoticeStatus(StrEnum):
    """Where a seasonal evaluation notice is in its life cycle."""

    OPEN = "open"
    IN_REVIEW = "in_review"
    RESOLVED = "resolved"
    REOPENED = "reopened"
    ARCHIVED = "archived"


@dataclass
class SeasonalEvaluationNotice:
    """A seasonal evaluation notice. Its code is unique within a tenant."""

    code: str
    title: str
    attempts: int
    country: str
    label: str
    status: SeasonalEvaluationNoticeStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case SeasonalEvaluationNoticeStatus.ARCHIVED:
                return True
        return False

    def can_move_to(self, next_: SeasonalEvaluationNoticeStatus) -> bool:
        match self.status:
            case SeasonalEvaluationNoticeStatus.OPEN:
                match next_:
                    case SeasonalEvaluationNoticeStatus.RESOLVED:
                        return True
                return False
            case SeasonalEvaluationNoticeStatus.IN_REVIEW:
                return next_ == SeasonalEvaluationNoticeStatus.ARCHIVED
            case SeasonalEvaluationNoticeStatus.RESOLVED:
                return next_ == SeasonalEvaluationNoticeStatus.REOPENED
            case SeasonalEvaluationNoticeStatus.REOPENED:
                match next_:
                    case SeasonalEvaluationNoticeStatus.ARCHIVED:
                        return True
                return False
        return False

    def move_to(self, next_: SeasonalEvaluationNoticeStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"seasonal evaluation notice {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{self.code} ({self.title})"

    def measured_value(self) -> float:
        return float(self.attempts)

    def copy(self) -> SeasonalEvaluationNotice:
        return SeasonalEvaluationNotice(
            code=self.code,
            title=self.title,
            attempts=self.attempts,
            country=self.country,
            label=self.label,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.country)


def new_seasonal_evaluation_notice(code: str, title: str) -> SeasonalEvaluationNotice:
    """Starts a seasonal evaluation notice in status open."""
    return SeasonalEvaluationNotice(
        code=code,
        title=title,
        attempts=0,
        country="",
        label="",
        status=SeasonalEvaluationNoticeStatus.OPEN,
    )


class SeasonalEvaluationNoticeStore(Protocol):
    """Keeps seasonal evaluation notices by code."""

    def find(self, code: str) -> SeasonalEvaluationNotice | None: ...

    def save(self, item: SeasonalEvaluationNotice) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[SeasonalEvaluationNotice]: ...


@dataclass
class MemorySeasonalEvaluationNoticeStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, SeasonalEvaluationNotice]
    order: list[str]

    def find(self, code: str) -> SeasonalEvaluationNotice | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: SeasonalEvaluationNotice) -> None:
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

    def list(self) -> list[SeasonalEvaluationNotice]:
        out: list[SeasonalEvaluationNotice] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_seasonal_evaluation_notice_store() -> SeasonalEvaluationNoticeStore:
    return MemorySeasonalEvaluationNoticeStore(items={}, order=[])


@dataclass
class CachedSeasonalEvaluationNoticeStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemorySeasonalEvaluationNoticeStore
    entries: dict[str, SeasonalEvaluationNotice]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> SeasonalEvaluationNotice | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> SeasonalEvaluationNotice | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: SeasonalEvaluationNotice) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[SeasonalEvaluationNotice]:
        return self.inner.list()


def new_cached_seasonal_evaluation_notice_store(
    inner: MemorySeasonalEvaluationNoticeStore,
    ttl: int,
    clock: Clock,
) -> SeasonalEvaluationNoticeStore:
    return CachedSeasonalEvaluationNoticeStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class SeasonalEvaluationNoticeQuery:
    """Selects seasonal evaluation notices. Empty fields match all."""

    country: str
    min_attempts: int
    statuses: list[str]
    limit: int

    def matches(self, item: SeasonalEvaluationNotice) -> bool:
        if self.country != "" and normalize(item.country) != normalize(self.country):
            return False
        if item.attempts < self.min_attempts:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[SeasonalEvaluationNotice]) -> list[SeasonalEvaluationNotice]:
        matched: list[SeasonalEvaluationNotice] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_seasonal_evaluation_notices(
    store: SeasonalEvaluationNoticeStore,
    query: SeasonalEvaluationNoticeQuery,
) -> list[SeasonalEvaluationNotice]:
    return query.apply(store.list())


class SeasonalEvaluationNoticeAdjuster(Protocol):
    """One step of the seasonal evaluation notice calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: SeasonalEvaluationNotice, value: float) -> float: ...


@dataclass
class CountrySeasonalEvaluationNoticeAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by country"

    def adjust(self, item: SeasonalEvaluationNotice, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class RoundingSeasonalEvaluationNoticeAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: SeasonalEvaluationNotice, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class CapSeasonalEvaluationNoticeAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: SeasonalEvaluationNotice, value: float) -> float:
        return min(value, self.cap)


@dataclass
class SeasonalEvaluationNoticeEngine:
    """Runs the seasonal evaluation notice steps in order and keeps a trace of each."""

    steps: list[SeasonalEvaluationNoticeAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def run(self, item: SeasonalEvaluationNotice) -> float:
        current = item.measured_value()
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

    def evaluate_all(self, items: list[SeasonalEvaluationNotice]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.run(item)
        return results


def default_seasonal_evaluation_notice_engine() -> SeasonalEvaluationNoticeEngine:
    return SeasonalEvaluationNoticeEngine(
        steps=[CountrySeasonalEvaluationNoticeAdjuster(factors={"north": 1.39}), RoundingSeasonalEvaluationNoticeAdjuster(step=0.1), CapSeasonalEvaluationNoticeAdjuster(cap=12803.0)],
        trace=[],
        floor=3.7,
        ceiling=60875.2,
    )


@dataclass
class SeasonalEvaluationNoticeView:
    """How screens and exports show a seasonal evaluation notice."""

    code: str
    title: str
    attempts_text: str
    country: str
    label_text: str
    status_label: str


def to_seasonal_evaluation_notice_view(item: SeasonalEvaluationNotice) -> SeasonalEvaluationNoticeView:
    return SeasonalEvaluationNoticeView(
        code=truncate(item.code, 80),
        title=item.title,
        attempts_text=str(item.attempts),
        country=truncate(item.country, 40),
        label_text=truncate(item.label, 40),
        status_label=f"{item.status}".upper(),
    )


def to_seasonal_evaluation_notice_views(
    items: list[SeasonalEvaluationNotice],
) -> list[SeasonalEvaluationNoticeView]:
    views: list[SeasonalEvaluationNoticeView] = []
    for item in items:
        views.append(to_seasonal_evaluation_notice_view(item))
    return views


def sum_seasonal_evaluation_notice_view(view: SeasonalEvaluationNoticeView) -> float:
    parsed_attempts = int(view.attempts_text)
    return float(parsed_attempts)


def normalize_seasonal_evaluation_notice_code(code: str) -> str:
    """Puts a seasonal evaluation notice code in its canonical SEN- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("SEN-"):
        return clean
    return f"SEN-{clean.replace(' ', '-')}"


def seasonal_evaluation_notice_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 99)) * 0.23
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def seasonal_evaluation_notice_bucket(value: float) -> str:
    lower = round_to(value - 25.0, 50.0)
    return f"{lower}-{lower + 50.0}"

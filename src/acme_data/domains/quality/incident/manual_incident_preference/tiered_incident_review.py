"""Tiered incident reviews: the record, its validation rules, stores, calculation, views, workflow, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp_float, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize, truncate


class TieredIncidentReviewStatus(StrEnum):
    """Where a tiered incident review is in its life cycle."""

    IDLE = "idle"
    WARMING = "warming"
    READY = "ready"
    DRAINING = "draining"
    STOPPED = "stopped"


@dataclass
class TieredIncidentReview:
    """One tiered incident review, with what the planners need to act on it."""

    code: str
    name: str
    locale: str
    notes: str
    bytes_scanned: int
    updated_at: int
    tags: list[str]
    attempts: int
    margin: float
    status: TieredIncidentReviewStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case TieredIncidentReviewStatus.STOPPED:
                return True
        return False

    def can_move_to(self, next_: TieredIncidentReviewStatus) -> bool:
        match self.status:
            case TieredIncidentReviewStatus.IDLE:
                match next_:
                    case TieredIncidentReviewStatus.DRAINING | TieredIncidentReviewStatus.STOPPED:
                        return True
                return False
            case TieredIncidentReviewStatus.WARMING:
                match next_:
                    case TieredIncidentReviewStatus.STOPPED:
                        return True
                return False
            case TieredIncidentReviewStatus.READY:
                return next_ == TieredIncidentReviewStatus.DRAINING or next_ == TieredIncidentReviewStatus.STOPPED
            case TieredIncidentReviewStatus.DRAINING:
                return next_ == TieredIncidentReviewStatus.STOPPED
        return False

    def move_to(self, next_: TieredIncidentReviewStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"tiered incident review {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.updated_at = int(time.time())

    def label(self) -> str:
        return f"{'tiered incident review'} {self.code}"

    def has_tag(self, tag: str) -> bool:
        for candidate in self.tags:
            if normalize(candidate) == normalize(tag):
                return True
        return False

    def weighted_value(self) -> float:
        return round(self.margin - float(self.updated_at), 2)

    def copy(self) -> TieredIncidentReview:
        return TieredIncidentReview(
            code=self.code,
            name=self.name,
            locale=self.locale,
            notes=self.notes,
            bytes_scanned=self.bytes_scanned,
            updated_at=self.updated_at,
            tags=self.tags,
            attempts=self.attempts,
            margin=self.margin,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.locale)


def new_tiered_incident_review(code: str, name: str) -> TieredIncidentReview:
    """Starts a tiered incident review in status idle."""
    return TieredIncidentReview(
        code=code,
        name=name,
        locale="",
        notes="",
        bytes_scanned=0,
        updated_at=0,
        tags=[],
        attempts=0,
        margin=0.0,
        status=TieredIncidentReviewStatus.IDLE,
    )


class TieredIncidentReviewRule(Protocol):
    """A rule a tiered incident review must pass. Check returns its problems, or none."""

    def check(self, item: TieredIncidentReview) -> list[str]: ...


@dataclass
class TieredIncidentReviewLocaleLengthRule:
    max_length: int

    def check(self, item: TieredIncidentReview) -> list[str]:
        size = len(item.locale)
        if size > self.max_length:
            return [f"locale is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class TieredIncidentReviewMarginRangeRule:
    min: float
    max: float

    def check(self, item: TieredIncidentReview) -> list[str]:
        value = item.margin
        problems: list[str] = []
        if value < self.min:
            problems.append(f"margin {value} is below {self.min}")
        if value > self.max:
            problems.append(f"margin {value} is above {self.max}")
        return problems


@dataclass
class TieredIncidentReviewNameLengthRule:
    max_length: int

    def check(self, item: TieredIncidentReview) -> list[str]:
        size = len(item.name)
        if size > self.max_length:
            return [f"name is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class TieredIncidentReviewRequiredNotesRule:
    message: str

    def check(self, item: TieredIncidentReview) -> list[str]:
        if item.notes.strip() == "":
            return [self.message]
        return []


@dataclass
class TieredIncidentReviewCodeLengthRule:
    max_length: int

    def check(self, item: TieredIncidentReview) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class TieredIncidentReviewValidator:
    """Runs every rule of a tiered incident review."""

    rules: list[TieredIncidentReviewRule]

    def validate(self, item: TieredIncidentReview) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: TieredIncidentReview) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[TieredIncidentReview]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_tiered_incident_review_validator() -> TieredIncidentReviewValidator:
    return TieredIncidentReviewValidator(
        rules=[TieredIncidentReviewLocaleLengthRule(max_length=86400), TieredIncidentReviewMarginRangeRule(min=6.9, max=1162.4), TieredIncidentReviewNameLengthRule(max_length=32), TieredIncidentReviewRequiredNotesRule(message="tiered incident review needs this field"), TieredIncidentReviewCodeLengthRule(max_length=16)],
    )


class TieredIncidentReviewStore(Protocol):
    """Keeps tiered incident reviews by code."""

    def find(self, code: str) -> TieredIncidentReview | None: ...

    def save(self, item: TieredIncidentReview) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[TieredIncidentReview]: ...


@dataclass
class MemoryTieredIncidentReviewStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, TieredIncidentReview]
    order: list[str]

    def find(self, code: str) -> TieredIncidentReview | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: TieredIncidentReview) -> None:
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

    def list(self) -> list[TieredIncidentReview]:
        out: list[TieredIncidentReview] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_tiered_incident_review_store() -> TieredIncidentReviewStore:
    return MemoryTieredIncidentReviewStore(items={}, order=[])


@dataclass
class CachedTieredIncidentReviewStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryTieredIncidentReviewStore
    entries: dict[str, TieredIncidentReview]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> TieredIncidentReview | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> TieredIncidentReview | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: TieredIncidentReview) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[TieredIncidentReview]:
        return self.inner.list()


def new_cached_tiered_incident_review_store(
    inner: MemoryTieredIncidentReviewStore,
    ttl: int,
    clock: Clock,
) -> TieredIncidentReviewStore:
    return CachedTieredIncidentReviewStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class TieredIncidentReviewQuery:
    """Selects tiered incident reviews. Empty fields match all."""

    locale: str
    min_updated_at: int
    statuses: list[str]
    limit: int

    def matches(self, item: TieredIncidentReview) -> bool:
        if self.locale != "" and normalize(item.locale) != normalize(self.locale):
            return False
        if item.updated_at < self.min_updated_at:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[TieredIncidentReview]) -> list[TieredIncidentReview]:
        matched: list[TieredIncidentReview] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_tiered_incident_reviews(
    store: TieredIncidentReviewStore,
    query: TieredIncidentReviewQuery,
) -> list[TieredIncidentReview]:
    return query.apply(store.list())


class TieredIncidentReviewAdjuster(Protocol):
    """One step of the tiered incident review calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: TieredIncidentReview, value: float) -> float: ...


@dataclass
class MinimumTieredIncidentReviewAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: TieredIncidentReview, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class CapTieredIncidentReviewAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: TieredIncidentReview, value: float) -> float:
        return min(value, self.cap)


@dataclass
class FlaggedTieredIncidentReviewAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: TieredIncidentReview, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class TieredIncidentReviewEngine:
    """Runs the tiered incident review steps in order and keeps a trace of each."""

    steps: list[TieredIncidentReviewAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def run(self, item: TieredIncidentReview) -> float:
        current = item.weighted_value()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[TieredIncidentReview]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.run(item)
        return results


def default_tiered_incident_review_engine(flags: Registry) -> TieredIncidentReviewEngine:
    return TieredIncidentReviewEngine(
        steps=[MinimumTieredIncidentReviewAdjuster(minimum=39.0), CapTieredIncidentReviewAdjuster(cap=32213.0), FlaggedTieredIncidentReviewAdjuster(flags=flags, flag="tiered-incident-review-legacy", percent=6.7)],
        trace=[],
        floor=1.7,
        ceiling=19770.7,
    )


@dataclass
class TieredIncidentReviewView:
    """How screens and exports show a tiered incident review."""

    code: str
    name_text: str
    locale: str
    notes_text: str
    bytes_scanned: str
    updated_at: str
    attempts_text: str
    margin: str
    status_label: str


def to_tiered_incident_review_view(item: TieredIncidentReview) -> TieredIncidentReviewView:
    return TieredIncidentReviewView(
        code=truncate(item.code, 80),
        name_text=truncate(item.name, 40),
        locale=item.locale,
        notes_text=item.notes,
        bytes_scanned=str(item.bytes_scanned),
        updated_at=str(item.updated_at),
        attempts_text=str(item.attempts),
        margin=format(item.margin, ".2f"),
        status_label=f"{item.status}".upper(),
    )


def to_tiered_incident_review_views(items: list[TieredIncidentReview]) -> list[TieredIncidentReviewView]:
    views: list[TieredIncidentReviewView] = []
    for item in items:
        views.append(to_tiered_incident_review_view(item))
    return views


def sum_tiered_incident_review_view(view: TieredIncidentReviewView) -> float:
    parsed_bytes_scanned = int(view.bytes_scanned)
    parsed_updated_at = int(view.updated_at)
    parsed_attempts = int(view.attempts_text)
    return float(parsed_bytes_scanned) + float(parsed_updated_at) + float(parsed_attempts)


@dataclass
class TieredIncidentReviewManager:
    """Moves tiered incident reviews through their life cycle and keeps a journal of what it did."""

    store: TieredIncidentReviewStore
    validator: TieredIncidentReviewValidator
    clock: Clock
    journal: list[str]
    engine: TieredIncidentReviewEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def start(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"tiered incident review {code} not found")
        self.validator.require_valid(item)
        item.move_to(TieredIncidentReviewStatus.WARMING)
        self.store.save(item)
        self._note(f"{code} is warming")

    def retire(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"tiered incident review {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(TieredIncidentReviewStatus.STOPPED)
        self.store.save(item)
        self._note(f"{code} is stopped: {reason}")

    def quote(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"tiered incident review {code} not found")
        result = self.engine.run(item)
        self._note(f"{code} evaluated at {result}")
        return result

    def scan(self, cutoff: int) -> int:
        changed = 0
        for item in self.store.list():
            if item.is_terminal():
                continue
            if item.updated_at > cutoff:
                continue
            problems = self.validator.validate(item)
            if len(problems) == 0:
                continue
            self._note(f"{item.code} needs attention: {', '.join(problems)}")
            changed += 1
        return changed


def new_tiered_incident_review_manager(
    store: TieredIncidentReviewStore,
    clock: Clock,
    flags: Registry,
) -> TieredIncidentReviewManager:
    return TieredIncidentReviewManager(
        store=store,
        validator=default_tiered_incident_review_validator(),
        clock=clock,
        journal=[],
        engine=default_tiered_incident_review_engine(flags),
    )


def tiered_incident_review_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 3600:
        return 0
    return span // 3600


def probe_tiered_incident_review() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("tiered-incident-review")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 3)
    except ValueError:
        return -1
    calls += used
    return calls


def tiered_incident_review_bucket(value: float) -> str:
    lower = round_to(value - 25.0, 50.0)
    return f"{lower}-{lower + 50.0}"


def classify_tiered_incident_review(score: float) -> str:
    """Names the band a tiered incident review score falls in."""
    if score < 62.2:
        return "low"
    if score < 70.0:
        return "watch"
    return "medium"

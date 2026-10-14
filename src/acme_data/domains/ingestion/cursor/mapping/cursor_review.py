"""Cursor reviews: the record, its validation rules, stores, calculation, views, workflow, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.numbers import clamp, clamp_float
from acme_data.kit.text import normalize, truncate


class CursorReviewStatus(StrEnum):
    """Where a cursor review is in its life cycle."""

    OPEN = "open"
    IN_REVIEW = "in_review"
    RESOLVED = "resolved"
    REOPENED = "reopened"
    ARCHIVED = "archived"


@dataclass
class CursorReview:
    """A cursor review. Its code is unique within a tenant."""

    code: str
    title: str
    dataset_id: str
    schema_version: int
    archived: bool
    ceiling: float
    partition: str
    maximum: float
    locale: str
    owner_id: str
    status: CursorReviewStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case CursorReviewStatus.ARCHIVED:
                return True
        return False

    def can_move_to(self, next_: CursorReviewStatus) -> bool:
        match self.status:
            case CursorReviewStatus.OPEN:
                return next_ == CursorReviewStatus.REOPENED or next_ == CursorReviewStatus.ARCHIVED
            case CursorReviewStatus.IN_REVIEW:
                return next_ == CursorReviewStatus.RESOLVED or next_ == CursorReviewStatus.ARCHIVED
            case CursorReviewStatus.RESOLVED:
                match next_:
                    case CursorReviewStatus.REOPENED:
                        return True
                return False
            case CursorReviewStatus.REOPENED:
                return next_ == CursorReviewStatus.ARCHIVED
        return False

    def move_to(self, next_: CursorReviewStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"cursor review {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.schema_version += 1

    def label(self) -> str:
        return f"{self.code} / {self.title}"

    def projected_exposure(self) -> float:
        return round(float(self.schema_version) - self.ceiling, 2)

    def copy(self) -> CursorReview:
        return CursorReview(
            code=self.code,
            title=self.title,
            dataset_id=self.dataset_id,
            schema_version=self.schema_version,
            archived=self.archived,
            ceiling=self.ceiling,
            partition=self.partition,
            maximum=self.maximum,
            locale=self.locale,
            owner_id=self.owner_id,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.locale)


def new_cursor_review(code: str, title: str) -> CursorReview:
    """Starts a cursor review in status open."""
    return CursorReview(
        code=code,
        title=title,
        dataset_id="",
        schema_version=0,
        archived=False,
        ceiling=0.0,
        partition="",
        maximum=0.0,
        locale="",
        owner_id="",
        status=CursorReviewStatus.OPEN,
    )


class CursorReviewRule(Protocol):
    """A rule a cursor review must pass. Check returns its problems, or none."""

    def check(self, item: CursorReview) -> list[str]: ...


@dataclass
class CursorReviewCodePrefixRule:
    prefix: str

    def check(self, item: CursorReview) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class CursorReviewTitleLengthRule:
    max_length: int

    def check(self, item: CursorReview) -> list[str]:
        size = len(item.title)
        if size > self.max_length:
            return [f"title is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class CursorReviewSchemaVersionRangeRule:
    min: int
    max: int

    def check(self, item: CursorReview) -> list[str]:
        value = item.schema_version
        if value < self.min or value > self.max:
            return [f"schema version {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class CursorReviewCodeLengthRule:
    max_length: int

    def check(self, item: CursorReview) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class CursorReviewValidator:
    """Runs every rule of a cursor review."""

    rules: list[CursorReviewRule]

    def validate(self, item: CursorReview) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: CursorReview) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[CursorReview]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_cursor_review_validator() -> CursorReviewValidator:
    return CursorReviewValidator(
        rules=[CursorReviewCodePrefixRule(prefix="OPS"), CursorReviewTitleLengthRule(max_length=64), CursorReviewSchemaVersionRangeRule(min=16, max=255), CursorReviewCodeLengthRule(max_length=16)],
    )


class CursorReviewStore(Protocol):
    """Keeps cursor reviews by code."""

    def find(self, code: str) -> CursorReview | None: ...

    def save(self, item: CursorReview) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[CursorReview]: ...


@dataclass
class MemoryCursorReviewStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, CursorReview]
    order: list[str]

    def find(self, code: str) -> CursorReview | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: CursorReview) -> None:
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

    def list(self) -> list[CursorReview]:
        out: list[CursorReview] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_cursor_review_store() -> CursorReviewStore:
    return MemoryCursorReviewStore(items={}, order=[])


@dataclass
class CachedCursorReviewStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryCursorReviewStore
    entries: dict[str, CursorReview]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> CursorReview | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> CursorReview | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: CursorReview) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[CursorReview]:
        return self.inner.list()


def new_cached_cursor_review_store(inner: MemoryCursorReviewStore, ttl: int, clock: Clock) -> CursorReviewStore:
    return CachedCursorReviewStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class CursorReviewQuery:
    """Selects cursor reviews. Empty fields match all."""

    locale: str
    min_ceiling: float
    statuses: list[str]
    limit: int

    def matches(self, item: CursorReview) -> bool:
        if self.locale != "" and normalize(item.locale) != normalize(self.locale):
            return False
        if item.ceiling < self.min_ceiling:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[CursorReview]) -> list[CursorReview]:
        matched: list[CursorReview] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_cursor_reviews(store: CursorReviewStore, query: CursorReviewQuery) -> list[CursorReview]:
    return query.apply(store.list())


class CursorReviewStep(Protocol):
    """One step of the cursor review calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: CursorReview, value: float) -> float: ...


@dataclass
class PercentCursorReviewAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: CursorReview, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class MinimumCursorReviewAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: CursorReview, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class CapCursorReviewAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: CursorReview, value: float) -> float:
        return min(value, self.cap)


@dataclass
class CursorReviewSchemaVersionOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus schema version times {self.weight}"

    def adjust(self, item: CursorReview, value: float) -> float:
        return value + float(item.schema_version) * self.weight


@dataclass
class LocaleCursorReviewAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by locale"

    def adjust(self, item: CursorReview, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class CursorReviewEngine:
    """Runs the cursor review steps in order and keeps a trace of each."""

    steps: list[CursorReviewStep]
    trace: list[str]
    floor: float
    ceiling: float

    def price(self, item: CursorReview) -> float:
        current = item.projected_exposure()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[CursorReview]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.price(item)
        return results


def default_cursor_review_engine() -> CursorReviewEngine:
    return CursorReviewEngine(
        steps=[PercentCursorReviewAdjuster(percent=-16.0), MinimumCursorReviewAdjuster(minimum=19.1), CapCursorReviewAdjuster(cap=23061.0), CursorReviewSchemaVersionOffsetAdjuster(weight=1.23), LocaleCursorReviewAdjuster(factors={"north": 0.98})],
        trace=[],
        floor=2.9,
        ceiling=28653.8,
    )


@dataclass
class CursorReviewView:
    """How screens and exports show a cursor review."""

    code_text: str
    title: str
    dataset_id: str
    schema_version: str
    archived_text: str
    ceiling: str
    partition: str
    maximum_text: str
    locale_text: str
    owner_id_text: str
    status_label: str


def to_cursor_review_view(item: CursorReview) -> CursorReviewView:
    return CursorReviewView(
        code_text=item.code,
        title=item.title,
        dataset_id=item.dataset_id,
        schema_version=str(item.schema_version),
        archived_text=f"{item.archived}",
        ceiling=format(item.ceiling, ".2f"),
        partition=truncate(item.partition, 80),
        maximum_text=format(item.maximum, ".2f"),
        locale_text=item.locale,
        owner_id_text=truncate(item.owner_id, 80),
        status_label=f"{item.status}".upper(),
    )


def to_cursor_review_views(items: list[CursorReview]) -> list[CursorReviewView]:
    views: list[CursorReviewView] = []
    for item in items:
        views.append(to_cursor_review_view(item))
    return views


def sum_cursor_review_view(view: CursorReviewView) -> float:
    parsed_schema_version = int(view.schema_version)
    parsed_ceiling = float(view.ceiling)
    parsed_maximum = float(view.maximum_text)
    return float(parsed_schema_version) + parsed_ceiling + parsed_maximum


@dataclass
class CursorReviewCoordinator:
    """Moves cursor reviews through their life cycle and keeps a journal of what it did."""

    store: CursorReviewStore
    validator: CursorReviewValidator
    clock: Clock
    journal: list[str]
    engine: CursorReviewEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def submit(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"cursor review {code} not found")
        self.validator.require_valid(item)
        item.move_to(CursorReviewStatus.IN_REVIEW)
        self.store.save(item)
        self._note(f"{code} is in review")

    def retire(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"cursor review {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(CursorReviewStatus.ARCHIVED)
        self.store.save(item)
        self._note(f"{code} is archived: {reason}")

    def estimate(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"cursor review {code} not found")
        result = self.engine.price(item)
        self._note(f"{code} evaluated at {result}")
        return result

    def sweep(self, cutoff: int) -> int:
        changed = 0
        for item in self.store.list():
            if item.is_terminal():
                continue
            problems = self.validator.validate(item)
            if len(problems) == 0:
                continue
            self._note(f"{item.code} needs attention: {', '.join(problems)}")
            changed += 1
        return changed


def new_cursor_review_coordinator(store: CursorReviewStore, clock: Clock) -> CursorReviewCoordinator:
    return CursorReviewCoordinator(
        store=store,
        validator=default_cursor_review_validator(),
        clock=clock,
        journal=[],
        engine=default_cursor_review_engine(),
    )


def cursor_review_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 9)) * 1.68
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def normalize_cursor_review_code(code: str) -> str:
    """Puts a cursor review code in its canonical CR- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("CR-"):
        return clean
    return f"CR-{clean.replace(' ', '-')}"

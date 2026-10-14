"""Global cursor reviews: the record, its validation rules, stores, calculation, views, reports, workflow, and
policies.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class GlobalCursorReviewStatus(StrEnum):
    """Where a global cursor review is in its life cycle."""

    DRAFT = "draft"
    PENDING = "pending"
    ACTIVE = "active"
    SUSPENDED = "suspended"
    CLOSED = "closed"


@dataclass
class GlobalCursorReview:
    """A global cursor review. Its code is unique within a tenant."""

    code: str
    title: str
    archived: bool
    bytes_scanned: int
    starts_at: int
    status: GlobalCursorReviewStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case GlobalCursorReviewStatus.CLOSED:
                return True
        return False

    def can_move_to(self, next_: GlobalCursorReviewStatus) -> bool:
        match self.status:
            case GlobalCursorReviewStatus.DRAFT:
                match next_:
                    case GlobalCursorReviewStatus.PENDING | GlobalCursorReviewStatus.ACTIVE:
                        return True
                return False
            case GlobalCursorReviewStatus.PENDING:
                return next_ == GlobalCursorReviewStatus.CLOSED
            case GlobalCursorReviewStatus.ACTIVE:
                return next_ == GlobalCursorReviewStatus.CLOSED
            case GlobalCursorReviewStatus.SUSPENDED:
                match next_:
                    case GlobalCursorReviewStatus.CLOSED:
                        return True
                return False
        return False

    def move_to(self, next_: GlobalCursorReviewStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"global cursor review {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.starts_at = int(time.time())

    def label(self) -> str:
        return f"{self.code} [{self.title}]"

    def net_value(self) -> float:
        return round(float(self.starts_at) * float(self.bytes_scanned), 2)

    def copy(self) -> GlobalCursorReview:
        return GlobalCursorReview(
            code=self.code,
            title=self.title,
            archived=self.archived,
            bytes_scanned=self.bytes_scanned,
            starts_at=self.starts_at,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.title)


def new_global_cursor_review(code: str, title: str) -> GlobalCursorReview:
    """Starts a global cursor review in status draft."""
    return GlobalCursorReview(
        code=code,
        title=title,
        archived=False,
        bytes_scanned=0,
        starts_at=0,
        status=GlobalCursorReviewStatus.DRAFT,
    )


class GlobalCursorReviewRule(Protocol):
    """A rule a global cursor review must pass. Check returns its problems, or none."""

    def check(self, item: GlobalCursorReview) -> list[str]: ...


@dataclass
class GlobalCursorReviewRequiredTitleRule:
    message: str

    def check(self, item: GlobalCursorReview) -> list[str]:
        if item.title.strip() == "":
            return [self.message]
        return []


@dataclass
class GlobalCursorReviewRequiredCodeRule:
    message: str

    def check(self, item: GlobalCursorReview) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class GlobalCursorReviewArchivedGuardRule:
    limit: int

    def check(self, item: GlobalCursorReview) -> list[str]:
        if item.archived and item.bytes_scanned > self.limit:
            return [f"bytes scanned {item.bytes_scanned} exceeds {self.limit} while archived"]
        return []


@dataclass
class GlobalCursorReviewTitleLengthRule:
    max_length: int

    def check(self, item: GlobalCursorReview) -> list[str]:
        size = len(item.title)
        if size > self.max_length:
            return [f"title is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class GlobalCursorReviewValidator:
    """Runs every rule of a global cursor review."""

    rules: list[GlobalCursorReviewRule]

    def validate(self, item: GlobalCursorReview) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: GlobalCursorReview) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[GlobalCursorReview]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_global_cursor_review_validator() -> GlobalCursorReviewValidator:
    return GlobalCursorReviewValidator(
        rules=[GlobalCursorReviewRequiredTitleRule(message="global cursor review needs this field"), GlobalCursorReviewRequiredCodeRule(message="global cursor review needs a value"), GlobalCursorReviewArchivedGuardRule(limit=1000), GlobalCursorReviewTitleLengthRule(max_length=3600)],
    )


class GlobalCursorReviewStore(Protocol):
    """Keeps global cursor reviews by code."""

    def find(self, code: str) -> GlobalCursorReview | None: ...

    def save(self, item: GlobalCursorReview) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[GlobalCursorReview]: ...


@dataclass
class MemoryGlobalCursorReviewStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, GlobalCursorReview]
    order: list[str]

    def find(self, code: str) -> GlobalCursorReview | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: GlobalCursorReview) -> None:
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

    def list(self) -> list[GlobalCursorReview]:
        out: list[GlobalCursorReview] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_global_cursor_review_store() -> GlobalCursorReviewStore:
    return MemoryGlobalCursorReviewStore(items={}, order=[])


@dataclass
class CachedGlobalCursorReviewStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryGlobalCursorReviewStore
    entries: dict[str, GlobalCursorReview]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> GlobalCursorReview | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> GlobalCursorReview | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: GlobalCursorReview) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[GlobalCursorReview]:
        return self.inner.list()


def new_cached_global_cursor_review_store(
    inner: MemoryGlobalCursorReviewStore,
    ttl: int,
    clock: Clock,
) -> GlobalCursorReviewStore:
    return CachedGlobalCursorReviewStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class GlobalCursorReviewQuery:
    """Selects global cursor reviews. Empty fields match all."""

    title: str
    min_bytes_scanned: int
    statuses: list[str]
    limit: int

    def matches(self, item: GlobalCursorReview) -> bool:
        if self.title != "" and normalize(item.title) != normalize(self.title):
            return False
        if item.bytes_scanned < self.min_bytes_scanned:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[GlobalCursorReview]) -> list[GlobalCursorReview]:
        matched: list[GlobalCursorReview] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_global_cursor_reviews(
    store: GlobalCursorReviewStore,
    query: GlobalCursorReviewQuery,
) -> list[GlobalCursorReview]:
    return query.apply(store.list())


class GlobalCursorReviewFactor(Protocol):
    """One step of the global cursor review calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: GlobalCursorReview, value: float) -> float: ...


@dataclass
class PercentGlobalCursorReviewAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: GlobalCursorReview, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class RoundingGlobalCursorReviewAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: GlobalCursorReview, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class TitleGlobalCursorReviewAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by title"

    def adjust(self, item: GlobalCursorReview, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class FlaggedGlobalCursorReviewAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: GlobalCursorReview, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class GlobalCursorReviewEngine:
    """Runs the global cursor review steps in order and keeps a trace of each."""

    steps: list[GlobalCursorReviewFactor]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: GlobalCursorReview) -> float:
        current = item.net_value()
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

    def evaluate_all(self, items: list[GlobalCursorReview]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_global_cursor_review_engine(flags: Registry) -> GlobalCursorReviewEngine:
    return GlobalCursorReviewEngine(
        steps=[PercentGlobalCursorReviewAdjuster(percent=-10.1), RoundingGlobalCursorReviewAdjuster(step=0.5), TitleGlobalCursorReviewAdjuster(factors={"west": 0.87}), FlaggedGlobalCursorReviewAdjuster(flags=flags, flag="global-cursor-review-fallback", percent=-8.2)],
        trace=[],
        floor=1.5,
        ceiling=82036.1,
    )


@dataclass
class GlobalCursorReviewView:
    """How screens and exports show a global cursor review."""

    code: str
    title: str
    archived: str
    bytes_scanned: str
    starts_at: str
    status_label: str


def to_global_cursor_review_view(item: GlobalCursorReview) -> GlobalCursorReviewView:
    return GlobalCursorReviewView(
        code=item.code,
        title=item.title,
        archived=f"{item.archived}",
        bytes_scanned=str(item.bytes_scanned),
        starts_at=str(item.starts_at),
        status_label=f"{item.status}".upper(),
    )


def to_global_cursor_review_views(items: list[GlobalCursorReview]) -> list[GlobalCursorReviewView]:
    views: list[GlobalCursorReviewView] = []
    for item in items:
        views.append(to_global_cursor_review_view(item))
    return views


def sum_global_cursor_review_view(view: GlobalCursorReviewView) -> float:
    parsed_bytes_scanned = int(view.bytes_scanned)
    parsed_starts_at = int(view.starts_at)
    return float(parsed_bytes_scanned) + float(parsed_starts_at)


@dataclass
class GlobalCursorReviewReport:
    """Totals of global cursor reviews by title."""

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


def build_global_cursor_review_report(
    title: str,
    items: list[GlobalCursorReview],
    clock: Clock,
) -> GlobalCursorReviewReport:
    groups: dict[str, list[GlobalCursorReview]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[GlobalCursorReview] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.net_value()), 2)
        counts[key] = len(members)
    return GlobalCursorReviewReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class GlobalCursorReviewManager:
    """Moves global cursor reviews through their life cycle and keeps a journal of what it did."""

    store: GlobalCursorReviewStore
    validator: GlobalCursorReviewValidator
    clock: Clock
    journal: list[str]
    engine: GlobalCursorReviewEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def advance(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"global cursor review {code} not found")
        self.validator.require_valid(item)
        item.move_to(GlobalCursorReviewStatus.PENDING)
        self.store.save(item)
        self._note(f"{code} is pending")

    def finish(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"global cursor review {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(GlobalCursorReviewStatus.CLOSED)
        self.store.save(item)
        self._note(f"{code} is closed: {reason}")

    def score(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"global cursor review {code} not found")
        result = self.engine.evaluate(item)
        self._note(f"{code} evaluated at {result}")
        return result

    def audit(self, cutoff: int) -> int:
        changed = 0
        for item in self.store.list():
            if item.is_terminal():
                continue
            if item.starts_at > cutoff:
                continue
            problems = self.validator.validate(item)
            if len(problems) == 0:
                continue
            self._note(f"{item.code} needs attention: {', '.join(problems)}")
            changed += 1
        return changed


def new_global_cursor_review_manager(
    store: GlobalCursorReviewStore,
    clock: Clock,
    flags: Registry,
) -> GlobalCursorReviewManager:
    return GlobalCursorReviewManager(
        store=store,
        validator=default_global_cursor_review_validator(),
        clock=clock,
        journal=[],
        engine=default_global_cursor_review_engine(flags),
    )


def classify_global_cursor_review(score: float) -> str:
    """Names the band a global cursor review score falls in."""
    if score < 33.1:
        return "minimal"
    if score < 52.6:
        return "high"
    return "low"


def normalize_global_cursor_review_code(code: str) -> str:
    """Puts a global cursor review code in its canonical GCR- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("GCR-"):
        return clean
    return f"GCR-{clean.replace(' ', '-')}"

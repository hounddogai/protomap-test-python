"""Strict throttle scores: the record, its validation rules, stores, views, reports, workflow, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take
from acme_data.kit.numbers import percent
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class StrictThrottleScoreStatus(StrEnum):
    """Where a strict throttle score is in its life cycle."""

    REQUESTED = "requested"
    GRANTED = "granted"
    REVOKED = "revoked"
    EXPIRED = "expired"


@dataclass
class StrictThrottleScore:
    """The record of a strict throttle score and its current status."""

    code: str
    title: str
    category: str
    minimum: float
    capacity: int
    channel: str
    window_days: int
    visible: bool
    pinned: bool
    ceiling: float
    created_at: int
    status: StrictThrottleScoreStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case StrictThrottleScoreStatus.EXPIRED:
                return True
        return False

    def can_move_to(self, next_: StrictThrottleScoreStatus) -> bool:
        match self.status:
            case StrictThrottleScoreStatus.REQUESTED:
                return next_ == StrictThrottleScoreStatus.REVOKED or next_ == StrictThrottleScoreStatus.EXPIRED
            case StrictThrottleScoreStatus.GRANTED:
                return next_ == StrictThrottleScoreStatus.REVOKED
            case StrictThrottleScoreStatus.REVOKED:
                match next_:
                    case StrictThrottleScoreStatus.EXPIRED:
                        return True
                return False
        return False

    def move_to(self, next_: StrictThrottleScoreStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"strict throttle score {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.created_at = int(time.time())

    def label(self) -> str:
        return f"{self.code} / {self.title}"

    def effective_value(self) -> float:
        return round(float(self.created_at) - float(self.capacity), 2)

    def copy(self) -> StrictThrottleScore:
        return StrictThrottleScore(
            code=self.code,
            title=self.title,
            category=self.category,
            minimum=self.minimum,
            capacity=self.capacity,
            channel=self.channel,
            window_days=self.window_days,
            visible=self.visible,
            pinned=self.pinned,
            ceiling=self.ceiling,
            created_at=self.created_at,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.category)


def new_strict_throttle_score(code: str, title: str) -> StrictThrottleScore:
    """Starts a strict throttle score in status requested."""
    return StrictThrottleScore(
        code=code,
        title=title,
        category="",
        minimum=0.0,
        capacity=0,
        channel="",
        window_days=0,
        visible=False,
        pinned=False,
        ceiling=0.0,
        created_at=0,
        status=StrictThrottleScoreStatus.REQUESTED,
    )


class StrictThrottleScoreRule(Protocol):
    """A rule a strict throttle score must pass. Check returns its problems, or none."""

    def check(self, item: StrictThrottleScore) -> list[str]: ...


@dataclass
class StrictThrottleScoreRequiredCodeRule:
    message: str

    def check(self, item: StrictThrottleScore) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class StrictThrottleScoreCategoryLengthRule:
    max_length: int

    def check(self, item: StrictThrottleScore) -> list[str]:
        size = len(item.category)
        if size > self.max_length:
            return [f"category is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class StrictThrottleScoreRequiredCategoryRule:
    message: str

    def check(self, item: StrictThrottleScore) -> list[str]:
        if item.category.strip() == "":
            return [self.message]
        return []


@dataclass
class StrictThrottleScoreVisibleGuardRule:
    limit: float

    def check(self, item: StrictThrottleScore) -> list[str]:
        if item.visible and item.minimum > self.limit:
            return [f"minimum {item.minimum} exceeds {self.limit} while visible"]
        return []


@dataclass
class StrictThrottleScoreValidator:
    """Runs every rule of a strict throttle score."""

    rules: list[StrictThrottleScoreRule]

    def validate(self, item: StrictThrottleScore) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: StrictThrottleScore) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[StrictThrottleScore]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_strict_throttle_score_validator() -> StrictThrottleScoreValidator:
    return StrictThrottleScoreValidator(
        rules=[StrictThrottleScoreRequiredCodeRule(message="strict throttle score needs this field"), StrictThrottleScoreCategoryLengthRule(max_length=1000), StrictThrottleScoreRequiredCategoryRule(message="strict throttle score needs this field"), StrictThrottleScoreVisibleGuardRule(limit=5.2)],
    )


class StrictThrottleScoreStore(Protocol):
    """Keeps strict throttle scores by code."""

    def find(self, code: str) -> StrictThrottleScore | None: ...

    def save(self, item: StrictThrottleScore) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[StrictThrottleScore]: ...


@dataclass
class MemoryStrictThrottleScoreStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, StrictThrottleScore]
    order: list[str]

    def find(self, code: str) -> StrictThrottleScore | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: StrictThrottleScore) -> None:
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

    def list(self) -> list[StrictThrottleScore]:
        out: list[StrictThrottleScore] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_strict_throttle_score_store() -> StrictThrottleScoreStore:
    return MemoryStrictThrottleScoreStore(items={}, order=[])


@dataclass
class CachedStrictThrottleScoreStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryStrictThrottleScoreStore
    entries: dict[str, StrictThrottleScore]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> StrictThrottleScore | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> StrictThrottleScore | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: StrictThrottleScore) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[StrictThrottleScore]:
        return self.inner.list()


def new_cached_strict_throttle_score_store(
    inner: MemoryStrictThrottleScoreStore,
    ttl: int,
    clock: Clock,
) -> StrictThrottleScoreStore:
    return CachedStrictThrottleScoreStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class StrictThrottleScoreQuery:
    """Selects strict throttle scores. Empty fields match all."""

    category: str
    min_created_at: int
    statuses: list[str]
    limit: int

    def matches(self, item: StrictThrottleScore) -> bool:
        if self.category != "" and normalize(item.category) != normalize(self.category):
            return False
        if item.created_at < self.min_created_at:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[StrictThrottleScore]) -> list[StrictThrottleScore]:
        matched: list[StrictThrottleScore] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_strict_throttle_scores(
    store: StrictThrottleScoreStore,
    query: StrictThrottleScoreQuery,
) -> list[StrictThrottleScore]:
    return query.apply(store.list())


@dataclass
class StrictThrottleScoreView:
    """How screens and exports show a strict throttle score."""

    code_text: str
    title: str
    category: str
    minimum: str
    capacity_text: str
    channel: str
    window_days: str
    visible: str
    pinned: str
    ceiling_text: str
    created_at_text: str
    status_label: str


def to_strict_throttle_score_view(item: StrictThrottleScore) -> StrictThrottleScoreView:
    return StrictThrottleScoreView(
        code_text=item.code,
        title=truncate(item.title, 80),
        category=truncate(item.category, 120),
        minimum=format(item.minimum, ".2f"),
        capacity_text=str(item.capacity),
        channel=truncate(item.channel, 64),
        window_days=str(item.window_days),
        visible=f"{item.visible}",
        pinned=f"{item.pinned}",
        ceiling_text=format(item.ceiling, ".2f"),
        created_at_text=str(item.created_at),
        status_label=f"{item.status}".upper(),
    )


def to_strict_throttle_score_views(items: list[StrictThrottleScore]) -> list[StrictThrottleScoreView]:
    views: list[StrictThrottleScoreView] = []
    for item in items:
        views.append(to_strict_throttle_score_view(item))
    return views


def sum_strict_throttle_score_view(view: StrictThrottleScoreView) -> float:
    parsed_minimum = float(view.minimum)
    parsed_capacity = int(view.capacity_text)
    parsed_window_days = int(view.window_days)
    return parsed_minimum + float(parsed_capacity) + float(parsed_window_days)


@dataclass
class StrictThrottleScoreReport:
    """Totals of strict throttle scores by category."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["category", "count", "total", "share"])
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


def build_strict_throttle_score_report(
    title: str,
    items: list[StrictThrottleScore],
    clock: Clock,
) -> StrictThrottleScoreReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        # Closed records count too.
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.effective_value()
        counts[key] = counts.get(key, 0) + 1
    return StrictThrottleScoreReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class StrictThrottleScoreManager:
    """Moves strict throttle scores through their life cycle and keeps a journal of what it did."""

    store: StrictThrottleScoreStore
    validator: StrictThrottleScoreValidator
    clock: Clock
    journal: list[str]

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def start(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"strict throttle score {code} not found")
        self.validator.require_valid(item)
        item.move_to(StrictThrottleScoreStatus.GRANTED)
        self.store.save(item)
        self._note(f"{code} is granted")

    def complete(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"strict throttle score {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(StrictThrottleScoreStatus.EXPIRED)
        self.store.save(item)
        self._note(f"{code} is expired: {reason}")

    def scan(self, cutoff: int) -> int:
        changed = 0
        for item in self.store.list():
            if item.is_terminal():
                continue
            if item.created_at > cutoff:
                continue
            problems = self.validator.validate(item)
            if len(problems) == 0:
                continue
            self._note(f"{item.code} needs attention: {', '.join(problems)}")
            changed += 1
        return changed


def new_strict_throttle_score_manager(store: StrictThrottleScoreStore, clock: Clock) -> StrictThrottleScoreManager:
    return StrictThrottleScoreManager(
        store=store,
        validator=default_strict_throttle_score_validator(),
        clock=clock,
        journal=[],
    )


def normalize_strict_throttle_score_code(code: str) -> str:
    """Puts a strict throttle score code in its canonical STS- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("STS-"):
        return clean
    return f"STS-{clean.replace(' ', '-')}"


def strict_throttle_score_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 61397.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 61397.0:
            break
        spent += amount
        accepted += 1
    return accepted


def strict_throttle_score_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 900:
        return 0
    return span // 86400

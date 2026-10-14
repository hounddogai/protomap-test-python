"""Evaluation windows: the record, its validation rules, stores, views, workflow, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.numbers import clamp
from acme_data.kit.text import normalize


class EvaluationWindowStatus(StrEnum):
    """Where a evaluation window is in its life cycle."""

    OPEN = "open"
    IN_REVIEW = "in_review"
    RESOLVED = "resolved"
    REOPENED = "reopened"
    ARCHIVED = "archived"


@dataclass
class EvaluationWindow:
    """One evaluation window, with what the planners need to act on it."""

    code: str
    name: str
    channel: str
    region: str
    grace_days: int
    quantity: int
    retries: int
    status: EvaluationWindowStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case EvaluationWindowStatus.ARCHIVED:
                return True
        return False

    def can_move_to(self, next_: EvaluationWindowStatus) -> bool:
        match self.status:
            case EvaluationWindowStatus.OPEN:
                match next_:
                    case EvaluationWindowStatus.IN_REVIEW | EvaluationWindowStatus.ARCHIVED:
                        return True
                return False
            case EvaluationWindowStatus.IN_REVIEW:
                match next_:
                    case EvaluationWindowStatus.REOPENED | EvaluationWindowStatus.ARCHIVED:
                        return True
                return False
            case EvaluationWindowStatus.RESOLVED:
                return next_ == EvaluationWindowStatus.REOPENED or next_ == EvaluationWindowStatus.ARCHIVED
            case EvaluationWindowStatus.REOPENED:
                return next_ == EvaluationWindowStatus.ARCHIVED
        return False

    def move_to(self, next_: EvaluationWindowStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"evaluation window {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code} / {self.name}"

    def net_volume(self) -> float:
        return round(float(self.retries) + float(self.quantity), 2)

    def copy(self) -> EvaluationWindow:
        return EvaluationWindow(
            code=self.code,
            name=self.name,
            channel=self.channel,
            region=self.region,
            grace_days=self.grace_days,
            quantity=self.quantity,
            retries=self.retries,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.channel)


def new_evaluation_window(code: str, name: str) -> EvaluationWindow:
    """Starts a evaluation window in status open."""
    return EvaluationWindow(
        code=code,
        name=name,
        channel="",
        region="",
        grace_days=0,
        quantity=0,
        retries=0,
        status=EvaluationWindowStatus.OPEN,
    )


class EvaluationWindowRule(Protocol):
    """A rule a evaluation window must pass. Check returns its problems, or none."""

    def check(self, item: EvaluationWindow) -> list[str]: ...


@dataclass
class EvaluationWindowAllowedChannelRule:
    allowed: list[str]

    def check(self, item: EvaluationWindow) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.channel) in self.allowed:
            return [f"channel {item.channel} is duplicated"]
        return []


@dataclass
class EvaluationWindowQuantityRangeRule:
    min: int
    max: int

    def check(self, item: EvaluationWindow) -> list[str]:
        value = item.quantity
        if value < self.min or value > self.max:
            return [f"quantity {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class EvaluationWindowRequiredCodeRule:
    message: str

    def check(self, item: EvaluationWindow) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class EvaluationWindowChannelLengthRule:
    max_length: int

    def check(self, item: EvaluationWindow) -> list[str]:
        size = len(item.channel)
        if size > self.max_length:
            return [f"channel is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class EvaluationWindowGraceDaysRangeRule:
    min: int
    max: int

    def check(self, item: EvaluationWindow) -> list[str]:
        value = item.grace_days
        if value < self.min or value > self.max:
            return [f"grace days {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class EvaluationWindowValidator:
    """Runs every rule of a evaluation window."""

    rules: list[EvaluationWindowRule]

    def validate(self, item: EvaluationWindow) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: EvaluationWindow) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[EvaluationWindow]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_evaluation_window_validator() -> EvaluationWindowValidator:
    return EvaluationWindowValidator(
        rules=[EvaluationWindowAllowedChannelRule(allowed=["batched", "scheduled", "tiered"]), EvaluationWindowQuantityRangeRule(min=3600, max=86400), EvaluationWindowRequiredCodeRule(message="evaluation window needs this field"), EvaluationWindowChannelLengthRule(max_length=16), EvaluationWindowGraceDaysRangeRule(min=16, max=3600)],
    )


class EvaluationWindowStore(Protocol):
    """Keeps evaluation windows by code."""

    def find(self, code: str) -> EvaluationWindow | None: ...

    def save(self, item: EvaluationWindow) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[EvaluationWindow]: ...


@dataclass
class MemoryEvaluationWindowStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, EvaluationWindow]
    order: list[str]

    def find(self, code: str) -> EvaluationWindow | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: EvaluationWindow) -> None:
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

    def list(self) -> list[EvaluationWindow]:
        out: list[EvaluationWindow] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_evaluation_window_store() -> EvaluationWindowStore:
    return MemoryEvaluationWindowStore(items={}, order=[])


@dataclass
class CachedEvaluationWindowStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryEvaluationWindowStore
    entries: dict[str, EvaluationWindow]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> EvaluationWindow | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> EvaluationWindow | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: EvaluationWindow) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[EvaluationWindow]:
        return self.inner.list()


def new_cached_evaluation_window_store(
    inner: MemoryEvaluationWindowStore,
    ttl: int,
    clock: Clock,
) -> EvaluationWindowStore:
    return CachedEvaluationWindowStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class EvaluationWindowQuery:
    """Selects evaluation windows. Empty fields match all."""

    channel: str
    min_grace_days: int
    statuses: list[str]
    limit: int

    def matches(self, item: EvaluationWindow) -> bool:
        if self.channel != "" and normalize(item.channel) != normalize(self.channel):
            return False
        if item.grace_days < self.min_grace_days:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[EvaluationWindow]) -> list[EvaluationWindow]:
        matched: list[EvaluationWindow] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_evaluation_windows(store: EvaluationWindowStore, query: EvaluationWindowQuery) -> list[EvaluationWindow]:
    return query.apply(store.list())


@dataclass
class EvaluationWindowView:
    """How screens and exports show a evaluation window."""

    code: str
    name_text: str
    channel: str
    region: str
    grace_days_text: str
    quantity: str
    retries: str
    status_label: str


def to_evaluation_window_view(item: EvaluationWindow) -> EvaluationWindowView:
    return EvaluationWindowView(
        code=item.code,
        name_text=item.name,
        channel=item.channel,
        region=item.region,
        grace_days_text=str(item.grace_days),
        quantity=str(item.quantity),
        retries=str(item.retries),
        status_label=f"{item.status}".upper(),
    )


def to_evaluation_window_views(items: list[EvaluationWindow]) -> list[EvaluationWindowView]:
    views: list[EvaluationWindowView] = []
    for item in items:
        views.append(to_evaluation_window_view(item))
    return views


def sum_evaluation_window_view(view: EvaluationWindowView) -> float:
    parsed_grace_days = int(view.grace_days_text)
    parsed_quantity = int(view.quantity)
    parsed_retries = int(view.retries)
    return float(parsed_grace_days) + float(parsed_quantity) + float(parsed_retries)


@dataclass
class EvaluationWindowCoordinator:
    """Moves evaluation windows through their life cycle and keeps a journal of what it did."""

    store: EvaluationWindowStore
    validator: EvaluationWindowValidator
    clock: Clock
    journal: list[str]

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def open(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"evaluation window {code} not found")
        self.validator.require_valid(item)
        item.move_to(EvaluationWindowStatus.IN_REVIEW)
        self.store.save(item)
        self._note(f"{code} is in review")

    def close(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"evaluation window {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(EvaluationWindowStatus.ARCHIVED)
        self.store.save(item)
        self._note(f"{code} is archived: {reason}")

    def review_stale(self, cutoff: int) -> int:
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


def new_evaluation_window_coordinator(store: EvaluationWindowStore, clock: Clock) -> EvaluationWindowCoordinator:
    return EvaluationWindowCoordinator(
        store=store,
        validator=default_evaluation_window_validator(),
        clock=clock,
        journal=[],
    )


def evaluation_window_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 9)) * 2.51
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def classify_evaluation_window(score: float) -> str:
    """Names the band a evaluation window score falls in."""
    if score < 7.0:
        return "critical"
    if score < 35.4:
        return "high"
    return "low"


def evaluation_window_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 60:
        return 0
    return span // 86400

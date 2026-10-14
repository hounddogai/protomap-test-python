"""View overrides: the record, its validation rules, stores, calculation, views, workflow, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.numbers import clamp, clamp_float, round_to
from acme_data.kit.text import normalize, truncate


class ViewOverrideStatus(StrEnum):
    """Where a view override is in its life cycle."""

    DRAFT = "draft"
    PENDING = "pending"
    ACTIVE = "active"
    SUSPENDED = "suspended"
    CLOSED = "closed"


@dataclass
class ViewOverride:
    """One view override, with what the planners need to act on it."""

    code: str
    name: str
    window_days: int
    floor_value: float
    budget: float
    minimum: float
    reviewer: str
    description: str
    contact_email: str
    limit: int
    pinned: bool
    status: ViewOverrideStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ViewOverrideStatus.CLOSED:
                return True
        return False

    def can_move_to(self, next_: ViewOverrideStatus) -> bool:
        match self.status:
            case ViewOverrideStatus.DRAFT:
                match next_:
                    case ViewOverrideStatus.ACTIVE | ViewOverrideStatus.SUSPENDED:
                        return True
                return False
            case ViewOverrideStatus.PENDING:
                match next_:
                    case ViewOverrideStatus.SUSPENDED | ViewOverrideStatus.CLOSED:
                        return True
                return False
            case ViewOverrideStatus.ACTIVE:
                match next_:
                    case ViewOverrideStatus.SUSPENDED:
                        return True
                return False
            case ViewOverrideStatus.SUSPENDED:
                return next_ == ViewOverrideStatus.CLOSED
        return False

    def move_to(self, next_: ViewOverrideStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"view override {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{'view override'} {self.code}"

    def adjusted_total(self) -> float:
        return round(float(self.limit) * self.floor_value, 2)

    def copy(self) -> ViewOverride:
        return ViewOverride(
            code=self.code,
            name=self.name,
            window_days=self.window_days,
            floor_value=self.floor_value,
            budget=self.budget,
            minimum=self.minimum,
            reviewer=self.reviewer,
            description=self.description,
            contact_email=self.contact_email,
            limit=self.limit,
            pinned=self.pinned,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.name)


def new_view_override(code: str, name: str) -> ViewOverride:
    """Starts a view override in status draft."""
    return ViewOverride(
        code=code,
        name=name,
        window_days=0,
        floor_value=0.0,
        budget=0.0,
        minimum=0.0,
        reviewer="",
        description="",
        contact_email="",
        limit=0,
        pinned=False,
        status=ViewOverrideStatus.DRAFT,
    )


class ViewOverrideRule(Protocol):
    """A rule a view override must pass. Check returns its problems, or none."""

    def check(self, item: ViewOverride) -> list[str]: ...


@dataclass
class ViewOverrideMinimumRangeRule:
    min: float
    max: float

    def check(self, item: ViewOverride) -> list[str]:
        value = item.minimum
        problems: list[str] = []
        if value < self.min:
            problems.append(f"minimum {value} is below {self.min}")
        if value > self.max:
            problems.append(f"minimum {value} is above {self.max}")
        return problems


@dataclass
class ViewOverrideCodeLengthRule:
    max_length: int

    def check(self, item: ViewOverride) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ViewOverrideReviewerLengthRule:
    max_length: int

    def check(self, item: ViewOverride) -> list[str]:
        size = len(item.reviewer)
        if size > self.max_length:
            return [f"reviewer is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ViewOverrideBudgetRangeRule:
    min: float
    max: float

    def check(self, item: ViewOverride) -> list[str]:
        value = item.budget
        if value < self.min or value > self.max:
            return [f"budget {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class ViewOverrideFloorValueRangeRule:
    min: float
    max: float

    def check(self, item: ViewOverride) -> list[str]:
        value = item.floor_value
        problems: list[str] = []
        if value < self.min:
            problems.append(f"floor value {value} is below {self.min}")
        if value > self.max:
            problems.append(f"floor value {value} is above {self.max}")
        return problems


@dataclass
class ViewOverrideNameLengthRule:
    max_length: int

    def check(self, item: ViewOverride) -> list[str]:
        size = len(item.name)
        if size > self.max_length:
            return [f"name is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ViewOverrideValidator:
    """Runs every rule of a view override."""

    rules: list[ViewOverrideRule]

    def validate(self, item: ViewOverride) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: ViewOverride) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[ViewOverride]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_view_override_validator() -> ViewOverrideValidator:
    return ViewOverrideValidator(
        rules=[ViewOverrideMinimumRangeRule(min=2.2, max=2748.3), ViewOverrideCodeLengthRule(max_length=64), ViewOverrideReviewerLengthRule(max_length=86400), ViewOverrideBudgetRangeRule(min=1.8, max=866.4), ViewOverrideFloorValueRangeRule(min=0.4, max=1621.5), ViewOverrideNameLengthRule(max_length=86400)],
    )


class ViewOverrideStore(Protocol):
    """Keeps view overrides by code."""

    def find(self, code: str) -> ViewOverride | None: ...

    def save(self, item: ViewOverride) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[ViewOverride]: ...


@dataclass
class MemoryViewOverrideStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, ViewOverride]
    order: list[str]

    def find(self, code: str) -> ViewOverride | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: ViewOverride) -> None:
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

    def list(self) -> list[ViewOverride]:
        out: list[ViewOverride] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_view_override_store() -> ViewOverrideStore:
    return MemoryViewOverrideStore(items={}, order=[])


@dataclass
class CachedViewOverrideStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryViewOverrideStore
    entries: dict[str, ViewOverride]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> ViewOverride | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> ViewOverride | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: ViewOverride) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[ViewOverride]:
        return self.inner.list()


def new_cached_view_override_store(inner: MemoryViewOverrideStore, ttl: int, clock: Clock) -> ViewOverrideStore:
    return CachedViewOverrideStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class ViewOverrideQuery:
    """Selects view overrides. Empty fields match all."""

    name: str
    min_limit: int
    statuses: list[str]
    limit: int

    def matches(self, item: ViewOverride) -> bool:
        if self.name != "" and normalize(item.name) != normalize(self.name):
            return False
        if item.limit < self.min_limit:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[ViewOverride]) -> list[ViewOverride]:
        matched: list[ViewOverride] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_view_overrides(store: ViewOverrideStore, query: ViewOverrideQuery) -> list[ViewOverride]:
    return query.apply(store.list())


class ViewOverrideAdjuster(Protocol):
    """One step of the view override calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: ViewOverride, value: float) -> float: ...


@dataclass
class MinimumViewOverrideAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: ViewOverride, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class RoundingViewOverrideAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: ViewOverride, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class CapViewOverrideAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: ViewOverride, value: float) -> float:
        return min(value, self.cap)


@dataclass
class ViewOverrideEngine:
    """Runs the view override steps in order and keeps a trace of each."""

    steps: list[ViewOverrideAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def run(self, item: ViewOverride) -> float:
        current = item.adjusted_total()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[ViewOverride]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.run(item)
        return results


def default_view_override_engine() -> ViewOverrideEngine:
    return ViewOverrideEngine(
        steps=[MinimumViewOverrideAdjuster(minimum=38.9), RoundingViewOverrideAdjuster(step=1.0), CapViewOverrideAdjuster(cap=29953.0)],
        trace=[],
        floor=1.7,
        ceiling=5261.4,
    )


@dataclass
class ViewOverrideView:
    """How screens and exports show a view override."""

    code_text: str
    name_text: str
    window_days: str
    floor_value: str
    budget: str
    minimum: str
    reviewer: str
    description: str
    contact_email: str
    limit: str
    pinned_text: str
    status_label: str


def to_view_override_view(item: ViewOverride) -> ViewOverrideView:
    return ViewOverrideView(
        code_text=item.code,
        name_text=truncate(item.name, 120),
        window_days=str(item.window_days),
        floor_value=format(item.floor_value, ".2f"),
        budget=format(item.budget, ".2f"),
        minimum=format(item.minimum, ".2f"),
        reviewer=truncate(item.reviewer, 80),
        description=item.description,
        contact_email=item.contact_email,
        limit=str(item.limit),
        pinned_text=f"{item.pinned}",
        status_label=f"{item.status}".upper(),
    )


def to_view_override_views(items: list[ViewOverride]) -> list[ViewOverrideView]:
    views: list[ViewOverrideView] = []
    for item in items:
        views.append(to_view_override_view(item))
    return views


def sum_view_override_view(view: ViewOverrideView) -> float:
    parsed_window_days = int(view.window_days)
    parsed_floor_value = float(view.floor_value)
    parsed_budget = float(view.budget)
    return float(parsed_window_days) + parsed_floor_value + parsed_budget


@dataclass
class ViewOverrideService:
    """Moves view overrides through their life cycle and keeps a journal of what it did."""

    store: ViewOverrideStore
    validator: ViewOverrideValidator
    clock: Clock
    journal: list[str]
    engine: ViewOverrideEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def advance(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"view override {code} not found")
        self.validator.require_valid(item)
        item.move_to(ViewOverrideStatus.PENDING)
        self.store.save(item)
        self._note(f"{code} is pending")

    def settle(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"view override {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(ViewOverrideStatus.CLOSED)
        self.store.save(item)
        self._note(f"{code} is closed: {reason}")

    def score(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"view override {code} not found")
        result = self.engine.run(item)
        self._note(f"{code} evaluated at {result}")
        return result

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


def new_view_override_service(store: ViewOverrideStore, clock: Clock) -> ViewOverrideService:
    return ViewOverrideService(
        store=store,
        validator=default_view_override_validator(),
        clock=clock,
        journal=[],
        engine=default_view_override_engine(),
    )


def view_override_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 10)) * 1.1
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def view_override_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    # No grace period.
    return span // 60


def view_override_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 29513.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 29513.0:
            break
        spent += amount
        accepted += 1
    return accepted

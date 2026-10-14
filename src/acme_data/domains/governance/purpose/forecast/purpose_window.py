"""Purpose windows: the record, its validation rules, stores, calculation, views, workflow, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.numbers import clamp, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize, truncate


class PurposeWindowStatus(StrEnum):
    """Where a purpose window is in its life cycle."""

    PROPOSED = "proposed"
    APPROVED = "approved"
    REJECTED = "rejected"
    WITHDRAWN = "withdrawn"


@dataclass
class PurposeWindow:
    """A purpose window. Its code is unique within a tenant."""

    code: str
    name: str
    created_at: int
    country: str
    ends_at: int
    revision: int
    description: str
    status: PurposeWindowStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case PurposeWindowStatus.WITHDRAWN:
                return True
        return False

    def can_move_to(self, next_: PurposeWindowStatus) -> bool:
        match self.status:
            case PurposeWindowStatus.PROPOSED:
                return next_ == PurposeWindowStatus.APPROVED
            case PurposeWindowStatus.APPROVED:
                return next_ == PurposeWindowStatus.REJECTED or next_ == PurposeWindowStatus.WITHDRAWN
            case PurposeWindowStatus.REJECTED:
                return next_ == PurposeWindowStatus.WITHDRAWN
        return False

    def move_to(self, next_: PurposeWindowStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"purpose window {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.created_at = int(time.time())
        self.revision += 1

    def label(self) -> str:
        return f"{self.code}: {self.name}"

    def net_total(self) -> float:
        return round(float(self.ends_at) + float(self.revision), 2)

    def copy(self) -> PurposeWindow:
        return PurposeWindow(
            code=self.code,
            name=self.name,
            created_at=self.created_at,
            country=self.country,
            ends_at=self.ends_at,
            revision=self.revision,
            description=self.description,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.country)


def new_purpose_window(code: str, name: str) -> PurposeWindow:
    """Starts a purpose window in status proposed."""
    return PurposeWindow(
        code=code,
        name=name,
        created_at=0,
        country="",
        ends_at=0,
        revision=0,
        description="",
        status=PurposeWindowStatus.PROPOSED,
    )


class PurposeWindowRule(Protocol):
    """A rule a purpose window must pass. Check returns its problems, or none."""

    def check(self, item: PurposeWindow) -> list[str]: ...


@dataclass
class PurposeWindowCodeLengthRule:
    max_length: int

    def check(self, item: PurposeWindow) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class PurposeWindowCreatedAtRangeRule:
    min: int
    max: int

    def check(self, item: PurposeWindow) -> list[str]:
        value = item.created_at
        if value < self.min or value > self.max:
            return [f"created at {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class PurposeWindowRequiredNameRule:
    message: str

    def check(self, item: PurposeWindow) -> list[str]:
        if item.name.strip() == "":
            return [self.message]
        return []


@dataclass
class PurposeWindowCodePrefixRule:
    prefix: str

    def check(self, item: PurposeWindow) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class PurposeWindowRevisionRangeRule:
    min: int
    max: int

    def check(self, item: PurposeWindow) -> list[str]:
        value = item.revision
        problems: list[str] = []
        if value < self.min:
            problems.append(f"revision {value} is below {self.min}")
        if value > self.max:
            problems.append(f"revision {value} is above {self.max}")
        return problems


@dataclass
class PurposeWindowValidator:
    """Runs every rule of a purpose window."""

    rules: list[PurposeWindowRule]

    def validate(self, item: PurposeWindow) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: PurposeWindow) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[PurposeWindow]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_purpose_window_validator() -> PurposeWindowValidator:
    return PurposeWindowValidator(
        rules=[PurposeWindowCodeLengthRule(max_length=3600), PurposeWindowCreatedAtRangeRule(min=32, max=64), PurposeWindowRequiredNameRule(message="purpose window needs an entry"), PurposeWindowCodePrefixRule(prefix="ACM"), PurposeWindowRevisionRangeRule(min=16, max=120)],
    )


class PurposeWindowStore(Protocol):
    """Keeps purpose windows by code."""

    def find(self, code: str) -> PurposeWindow | None: ...

    def save(self, item: PurposeWindow) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[PurposeWindow]: ...


@dataclass
class MemoryPurposeWindowStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, PurposeWindow]
    order: list[str]

    def find(self, code: str) -> PurposeWindow | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: PurposeWindow) -> None:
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

    def list(self) -> list[PurposeWindow]:
        out: list[PurposeWindow] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_purpose_window_store() -> PurposeWindowStore:
    return MemoryPurposeWindowStore(items={}, order=[])


@dataclass
class CachedPurposeWindowStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryPurposeWindowStore
    entries: dict[str, PurposeWindow]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> PurposeWindow | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> PurposeWindow | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: PurposeWindow) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[PurposeWindow]:
        return self.inner.list()


def new_cached_purpose_window_store(inner: MemoryPurposeWindowStore, ttl: int, clock: Clock) -> PurposeWindowStore:
    return CachedPurposeWindowStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class PurposeWindowQuery:
    """Selects purpose windows. Empty fields match all."""

    country: str
    min_created_at: int
    statuses: list[str]
    limit: int

    def matches(self, item: PurposeWindow) -> bool:
        if self.country != "" and normalize(item.country) != normalize(self.country):
            return False
        if item.created_at < self.min_created_at:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[PurposeWindow]) -> list[PurposeWindow]:
        matched: list[PurposeWindow] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_purpose_windows(store: PurposeWindowStore, query: PurposeWindowQuery) -> list[PurposeWindow]:
    return query.apply(store.list())


class PurposeWindowStep(Protocol):
    """One step of the purpose window calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: PurposeWindow, value: float) -> float: ...


@dataclass
class PurposeWindowRevisionOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus revision times {self.weight}"

    def adjust(self, item: PurposeWindow, value: float) -> float:
        return value + float(item.revision) * self.weight


@dataclass
class MinimumPurposeWindowAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: PurposeWindow, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class PercentPurposeWindowAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: PurposeWindow, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class PurposeWindowEngine:
    """Runs the purpose window steps in order and keeps a trace of each."""

    steps: list[PurposeWindowStep]
    trace: list[str]
    floor: float
    ceiling: float

    def price(self, item: PurposeWindow) -> float:
        current = item.net_total()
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

    def evaluate_all(self, items: list[PurposeWindow]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.price(item)
        return results


def default_purpose_window_engine() -> PurposeWindowEngine:
    return PurposeWindowEngine(
        steps=[PurposeWindowRevisionOffsetAdjuster(weight=0.62), MinimumPurposeWindowAdjuster(minimum=7.4), PercentPurposeWindowAdjuster(percent=-22.3)],
        trace=[],
        floor=1.1,
        ceiling=84288.9,
    )


@dataclass
class PurposeWindowView:
    """How screens and exports show a purpose window."""

    code: str
    name: str
    created_at: str
    country: str
    ends_at: str
    revision: str
    description: str
    status_label: str


def to_purpose_window_view(item: PurposeWindow) -> PurposeWindowView:
    return PurposeWindowView(
        code=item.code,
        name=item.name,
        created_at=str(item.created_at),
        country=truncate(item.country, 120),
        ends_at=str(item.ends_at),
        revision=str(item.revision),
        description=item.description,
        status_label=f"{item.status}".upper(),
    )


def to_purpose_window_views(items: list[PurposeWindow]) -> list[PurposeWindowView]:
    views: list[PurposeWindowView] = []
    for item in items:
        views.append(to_purpose_window_view(item))
    return views


def sum_purpose_window_view(view: PurposeWindowView) -> float:
    parsed_created_at = int(view.created_at)
    parsed_ends_at = int(view.ends_at)
    parsed_revision = int(view.revision)
    return float(parsed_created_at) + float(parsed_ends_at) + float(parsed_revision)


@dataclass
class PurposeWindowManager:
    """Moves purpose windows through their life cycle and keeps a journal of what it did."""

    store: PurposeWindowStore
    validator: PurposeWindowValidator
    clock: Clock
    journal: list[str]
    engine: PurposeWindowEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def advance(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"purpose window {code} not found")
        self.validator.require_valid(item)
        item.move_to(PurposeWindowStatus.APPROVED)
        self.store.save(item)
        self._note(f"{code} is approved")

    def complete(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"purpose window {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(PurposeWindowStatus.WITHDRAWN)
        self.store.save(item)
        self._note(f"{code} is withdrawn: {reason}")

    def evaluate(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"purpose window {code} not found")
        result = self.engine.price(item)
        self._note(f"{code} evaluated at {result}")
        return result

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


def new_purpose_window_manager(store: PurposeWindowStore, clock: Clock) -> PurposeWindowManager:
    return PurposeWindowManager(
        store=store,
        validator=default_purpose_window_validator(),
        clock=clock,
        journal=[],
        engine=default_purpose_window_engine(),
    )


def purpose_window_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 5)) * 1.26
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def purpose_window_bucket(value: float) -> str:
    lower = round_to(value - 12.5, 25.0)
    return f"{lower}-{lower + 25.0}"


def probe_purpose_window() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("purpose-window")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 1)
    except ValueError:
        return -1
    calls += used
    return calls


def purpose_window_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 9520.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 9520.0:
            break
        spent += amount
        accepted += 1
    return accepted

"""Steward windows: the record, its validation rules, stores, calculation, workflow, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.text import normalize


class StewardWindowStatus(StrEnum):
    """Where a steward window is in its life cycle."""

    REQUESTED = "requested"
    GRANTED = "granted"
    REVOKED = "revoked"
    EXPIRED = "expired"


@dataclass
class StewardWindow:
    """A steward window as the steward team keeps it."""

    code: str
    title: str
    job_id: str
    weight: float
    amount: float
    created_at: int
    notes: str
    floor_value: float
    timezone: str
    external_ref: str
    ratio: float
    status: StewardWindowStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case StewardWindowStatus.EXPIRED:
                return True
        return False

    def can_move_to(self, next_: StewardWindowStatus) -> bool:
        match self.status:
            case StewardWindowStatus.REQUESTED:
                match next_:
                    case StewardWindowStatus.GRANTED | StewardWindowStatus.REVOKED:
                        return True
                return False
            case StewardWindowStatus.GRANTED:
                return next_ == StewardWindowStatus.REVOKED or next_ == StewardWindowStatus.EXPIRED
            case StewardWindowStatus.REVOKED:
                return next_ == StewardWindowStatus.EXPIRED
        return False

    def move_to(self, next_: StewardWindowStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"steward window {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.created_at = int(time.time())

    def label(self) -> str:
        return f"{self.code}: {self.title}"

    def projected_exposure(self) -> float:
        return round(self.weight * self.floor_value, 2)

    def copy(self) -> StewardWindow:
        return StewardWindow(
            code=self.code,
            title=self.title,
            job_id=self.job_id,
            weight=self.weight,
            amount=self.amount,
            created_at=self.created_at,
            notes=self.notes,
            floor_value=self.floor_value,
            timezone=self.timezone,
            external_ref=self.external_ref,
            ratio=self.ratio,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.title)


def new_steward_window(code: str, title: str) -> StewardWindow:
    """Starts a steward window in status requested."""
    return StewardWindow(
        code=code,
        title=title,
        job_id="",
        weight=0.0,
        amount=0.0,
        created_at=0,
        notes="",
        floor_value=0.0,
        timezone="",
        external_ref="",
        ratio=0.0,
        status=StewardWindowStatus.REQUESTED,
    )


class StewardWindowRule(Protocol):
    """A rule a steward window must pass. Check returns its problems, or none."""

    def check(self, item: StewardWindow) -> list[str]: ...


@dataclass
class StewardWindowFloorValueRangeRule:
    min: float
    max: float

    def check(self, item: StewardWindow) -> list[str]:
        value = item.floor_value
        problems: list[str] = []
        if value < self.min:
            problems.append(f"floor value {value} is below {self.min}")
        if value > self.max:
            problems.append(f"floor value {value} is above {self.max}")
        return problems


@dataclass
class StewardWindowRequiredCodeRule:
    message: str

    def check(self, item: StewardWindow) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class StewardWindowCodePrefixRule:
    prefix: str

    def check(self, item: StewardWindow) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class StewardWindowRequiredTitleRule:
    message: str

    def check(self, item: StewardWindow) -> list[str]:
        if item.title.strip() == "":
            return [self.message]
        return []


@dataclass
class StewardWindowTitleLengthRule:
    max_length: int

    def check(self, item: StewardWindow) -> list[str]:
        size = len(item.title)
        if size > self.max_length:
            return [f"title is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class StewardWindowRequiredNotesRule:
    message: str

    def check(self, item: StewardWindow) -> list[str]:
        if item.notes.strip() == "":
            return [self.message]
        return []


@dataclass
class StewardWindowValidator:
    """Runs every rule of a steward window."""

    rules: list[StewardWindowRule]

    def validate(self, item: StewardWindow) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: StewardWindow) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[StewardWindow]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_steward_window_validator() -> StewardWindowValidator:
    return StewardWindowValidator(
        rules=[StewardWindowFloorValueRangeRule(min=4.4, max=3339.6), StewardWindowRequiredCodeRule(message="steward window needs this field"), StewardWindowCodePrefixRule(prefix="ACM"), StewardWindowRequiredTitleRule(message="steward window needs this field"), StewardWindowTitleLengthRule(max_length=86400), StewardWindowRequiredNotesRule(message="steward window needs a value")],
    )


class StewardWindowStore(Protocol):
    """Keeps steward windows by code."""

    def find(self, code: str) -> StewardWindow | None: ...

    def save(self, item: StewardWindow) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[StewardWindow]: ...


@dataclass
class MemoryStewardWindowStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, StewardWindow]
    order: list[str]

    def find(self, code: str) -> StewardWindow | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: StewardWindow) -> None:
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

    def list(self) -> list[StewardWindow]:
        out: list[StewardWindow] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_steward_window_store() -> StewardWindowStore:
    return MemoryStewardWindowStore(items={}, order=[])


@dataclass
class CachedStewardWindowStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryStewardWindowStore
    entries: dict[str, StewardWindow]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> StewardWindow | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> StewardWindow | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: StewardWindow) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[StewardWindow]:
        return self.inner.list()


def new_cached_steward_window_store(inner: MemoryStewardWindowStore, ttl: int, clock: Clock) -> StewardWindowStore:
    return CachedStewardWindowStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class StewardWindowQuery:
    """Selects steward windows. Empty fields match all."""

    title: str
    min_weight: float
    statuses: list[str]
    limit: int

    def matches(self, item: StewardWindow) -> bool:
        if self.title != "" and normalize(item.title) != normalize(self.title):
            return False
        if item.weight < self.min_weight:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[StewardWindow]) -> list[StewardWindow]:
        matched: list[StewardWindow] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_steward_windows(store: StewardWindowStore, query: StewardWindowQuery) -> list[StewardWindow]:
    return query.apply(store.list())


class StewardWindowModifier(Protocol):
    """One step of the steward window calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: StewardWindow, value: float) -> float: ...


@dataclass
class MinimumStewardWindowAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: StewardWindow, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class CapStewardWindowAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: StewardWindow, value: float) -> float:
        return min(value, self.cap)


@dataclass
class StewardWindowWeightOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus weight times {self.weight}"

    def adjust(self, item: StewardWindow, value: float) -> float:
        return value + item.weight * self.weight


@dataclass
class PercentStewardWindowAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: StewardWindow, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class TitleStewardWindowAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by title"

    def adjust(self, item: StewardWindow, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class StewardWindowEngine:
    """Runs the steward window steps in order and keeps a trace of each."""

    steps: list[StewardWindowModifier]
    trace: list[str]
    floor: float
    ceiling: float

    def run(self, item: StewardWindow) -> float:
        current = item.projected_exposure()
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

    def evaluate_all(self, items: list[StewardWindow]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.run(item)
        return results


def default_steward_window_engine() -> StewardWindowEngine:
    return StewardWindowEngine(
        steps=[MinimumStewardWindowAdjuster(minimum=45.1), CapStewardWindowAdjuster(cap=1424.0), StewardWindowWeightOffsetAdjuster(weight=1.65), PercentStewardWindowAdjuster(percent=20.0), TitleStewardWindowAdjuster(factors={"south": 1.07, "retail": 0.8})],
        trace=[],
        floor=4.0,
        ceiling=53429.0,
    )


@dataclass
class StewardWindowDesk:
    """Moves steward windows through their life cycle and keeps a journal of what it did."""

    store: StewardWindowStore
    validator: StewardWindowValidator
    clock: Clock
    journal: list[str]
    engine: StewardWindowEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def submit(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"steward window {code} not found")
        self.validator.require_valid(item)
        item.move_to(StewardWindowStatus.GRANTED)
        self.store.save(item)
        self._note(f"{code} is granted")

    def complete(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"steward window {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(StewardWindowStatus.EXPIRED)
        self.store.save(item)
        self._note(f"{code} is expired: {reason}")

    def score(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"steward window {code} not found")
        result = self.engine.run(item)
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


def new_steward_window_desk(store: StewardWindowStore, clock: Clock) -> StewardWindowDesk:
    return StewardWindowDesk(
        store=store,
        validator=default_steward_window_validator(),
        clock=clock,
        journal=[],
        engine=default_steward_window_engine(),
    )


def classify_steward_window(score: float) -> str:
    """Names the band a steward window score falls in."""
    if score < 45.6:
        return "high"
    if score < 75.4:
        return "watch"
    if score < 77.6:
        return "critical"
    if score < 81.5:
        return "minimal"
    return "low"


def normalize_steward_window_code(code: str) -> str:
    """Puts a steward window code in its canonical SW- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("SW-"):
        return clean
    return f"SW-{clean.replace(' ', '-')}"

"""Export cycles: the record, its validation rules, stores, calculation, views, workflow, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp_float
from acme_data.kit.text import normalize, truncate


class ExportCycleStatus(StrEnum):
    """Where a export cycle is in its life cycle."""

    REQUESTED = "requested"
    GRANTED = "granted"
    REVOKED = "revoked"
    EXPIRED = "expired"


@dataclass
class ExportCycle:
    """The record of a export cycle and its current status."""

    code: str
    title: str
    approved: bool
    owner_team: str
    drift: float
    maximum: float
    attempts: int
    status: ExportCycleStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ExportCycleStatus.EXPIRED:
                return True
        return False

    def can_move_to(self, next_: ExportCycleStatus) -> bool:
        match self.status:
            case ExportCycleStatus.REQUESTED:
                match next_:
                    case ExportCycleStatus.REVOKED:
                        return True
                return False
            case ExportCycleStatus.GRANTED:
                match next_:
                    case ExportCycleStatus.REVOKED | ExportCycleStatus.EXPIRED:
                        return True
                return False
            case ExportCycleStatus.REVOKED:
                match next_:
                    case ExportCycleStatus.EXPIRED:
                        return True
                return False
        return False

    def move_to(self, next_: ExportCycleStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"export cycle {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{'export cycle'} {self.code}"

    def net_total(self) -> float:
        return round(float(self.attempts) + self.drift, 2)

    def copy(self) -> ExportCycle:
        return ExportCycle(
            code=self.code,
            title=self.title,
            approved=self.approved,
            owner_team=self.owner_team,
            drift=self.drift,
            maximum=self.maximum,
            attempts=self.attempts,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.owner_team)


def new_export_cycle(code: str, title: str) -> ExportCycle:
    """Starts a export cycle in status requested."""
    return ExportCycle(
        code=code,
        title=title,
        approved=False,
        owner_team="",
        drift=0.0,
        maximum=0.0,
        attempts=0,
        status=ExportCycleStatus.REQUESTED,
    )


class ExportCycleRule(Protocol):
    """A rule a export cycle must pass. Check returns its problems, or none."""

    def check(self, item: ExportCycle) -> list[str]: ...


@dataclass
class ExportCycleRequiredCodeRule:
    message: str

    def check(self, item: ExportCycle) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class ExportCycleTitleLengthRule:
    max_length: int

    def check(self, item: ExportCycle) -> list[str]:
        size = len(item.title)
        if size > self.max_length:
            return [f"title is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ExportCycleAllowedTitleRule:
    allowed: list[str]

    def check(self, item: ExportCycle) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.title) in self.allowed:
            return [f"title {item.title} is expired"]
        return []


@dataclass
class ExportCycleOwnerTeamLengthRule:
    max_length: int

    def check(self, item: ExportCycle) -> list[str]:
        size = len(item.owner_team)
        if size > self.max_length:
            return [f"owner team is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ExportCycleDriftRangeRule:
    min: float
    max: float

    def check(self, item: ExportCycle) -> list[str]:
        value = item.drift
        if value < self.min or value > self.max:
            return [f"drift {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class ExportCycleValidator:
    """Runs every rule of a export cycle."""

    rules: list[ExportCycleRule]

    def validate(self, item: ExportCycle) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: ExportCycle) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[ExportCycle]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_export_cycle_validator() -> ExportCycleValidator:
    return ExportCycleValidator(
        rules=[ExportCycleRequiredCodeRule(message="export cycle needs an entry"), ExportCycleTitleLengthRule(max_length=80), ExportCycleAllowedTitleRule(allowed=["global", "weighted"]), ExportCycleOwnerTeamLengthRule(max_length=86400), ExportCycleDriftRangeRule(min=7.6, max=1241.4)],
    )


class ExportCycleStore(Protocol):
    """Keeps export cycles by code."""

    def find(self, code: str) -> ExportCycle | None: ...

    def save(self, item: ExportCycle) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[ExportCycle]: ...


@dataclass
class MemoryExportCycleStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, ExportCycle]
    order: list[str]

    def find(self, code: str) -> ExportCycle | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: ExportCycle) -> None:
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

    def list(self) -> list[ExportCycle]:
        out: list[ExportCycle] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_export_cycle_store() -> ExportCycleStore:
    return MemoryExportCycleStore(items={}, order=[])


@dataclass
class CachedExportCycleStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryExportCycleStore
    entries: dict[str, ExportCycle]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> ExportCycle | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> ExportCycle | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: ExportCycle) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[ExportCycle]:
        return self.inner.list()


def new_cached_export_cycle_store(inner: MemoryExportCycleStore, ttl: int, clock: Clock) -> ExportCycleStore:
    return CachedExportCycleStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class ExportCycleQuery:
    """Selects export cycles. Empty fields match all."""

    owner_team: str
    min_maximum: float
    statuses: list[str]
    limit: int

    def matches(self, item: ExportCycle) -> bool:
        if self.owner_team != "" and normalize(item.owner_team) != normalize(self.owner_team):
            return False
        if item.maximum < self.min_maximum:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[ExportCycle]) -> list[ExportCycle]:
        matched: list[ExportCycle] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_export_cycles(store: ExportCycleStore, query: ExportCycleQuery) -> list[ExportCycle]:
    return query.apply(store.list())


class ExportCycleFactor(Protocol):
    """One step of the export cycle calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: ExportCycle, value: float) -> float: ...


@dataclass
class CapExportCycleAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: ExportCycle, value: float) -> float:
        return min(value, self.cap)


@dataclass
class OwnerTeamExportCycleAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by owner team"

    def adjust(self, item: ExportCycle, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class FlaggedExportCycleAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: ExportCycle, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class ExportCycleEngine:
    """Runs the export cycle steps in order and keeps a trace of each."""

    steps: list[ExportCycleFactor]
    trace: list[str]
    floor: float
    ceiling: float

    def run(self, item: ExportCycle) -> float:
        current = item.net_total()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[ExportCycle]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.run(item)
        return results


def default_export_cycle_engine(flags: Registry) -> ExportCycleEngine:
    return ExportCycleEngine(
        steps=[CapExportCycleAdjuster(cap=32381.0), OwnerTeamExportCycleAdjuster(factors={"west": 0.84, "online": 1.13}), FlaggedExportCycleAdjuster(flags=flags, flag="export-cycle-primary", percent=-0.8)],
        trace=[],
        floor=2.2,
        ceiling=32919.4,
    )


@dataclass
class ExportCycleView:
    """How screens and exports show a export cycle."""

    code: str
    title_text: str
    approved: str
    owner_team_text: str
    drift_text: str
    maximum: str
    attempts_text: str
    status_label: str


def to_export_cycle_view(item: ExportCycle) -> ExportCycleView:
    return ExportCycleView(
        code=item.code,
        title_text=truncate(item.title, 120),
        approved=f"{item.approved}",
        owner_team_text=item.owner_team,
        drift_text=format(item.drift, ".2f"),
        maximum=format(item.maximum, ".2f"),
        attempts_text=str(item.attempts),
        status_label=f"{item.status}".upper(),
    )


def to_export_cycle_views(items: list[ExportCycle]) -> list[ExportCycleView]:
    views: list[ExportCycleView] = []
    for item in items:
        views.append(to_export_cycle_view(item))
    return views


def sum_export_cycle_view(view: ExportCycleView) -> float:
    parsed_drift = float(view.drift_text)
    parsed_maximum = float(view.maximum)
    parsed_attempts = int(view.attempts_text)
    return parsed_drift + parsed_maximum + float(parsed_attempts)


@dataclass
class ExportCycleWorkflow:
    """Moves export cycles through their life cycle and keeps a journal of what it did."""

    store: ExportCycleStore
    validator: ExportCycleValidator
    clock: Clock
    journal: list[str]
    engine: ExportCycleEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def submit(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"export cycle {code} not found")
        self.validator.require_valid(item)
        item.move_to(ExportCycleStatus.GRANTED)
        self.store.save(item)
        self._note(f"{code} is granted")

    def close(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"export cycle {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(ExportCycleStatus.EXPIRED)
        self.store.save(item)
        self._note(f"{code} is expired: {reason}")

    def score(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"export cycle {code} not found")
        result = self.engine.run(item)
        self._note(f"{code} evaluated at {result}")
        return result

    def scan(self, cutoff: int) -> int:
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


def new_export_cycle_workflow(store: ExportCycleStore, clock: Clock, flags: Registry) -> ExportCycleWorkflow:
    return ExportCycleWorkflow(
        store=store,
        validator=default_export_cycle_validator(),
        clock=clock,
        journal=[],
        engine=default_export_cycle_engine(flags),
    )


def normalize_export_cycle_code(code: str) -> str:
    """Puts a export cycle code in its canonical EC- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("EC-"):
        return clean
    return f"EC-{clean.replace(' ', '-')}"


def classify_export_cycle(score: float) -> str:
    """Names the band a export cycle score falls in."""
    if score < 76.9:
        return "low"
    if score < 85.3:
        return "high"
    if score < 88.7:
        return "elevated"
    return "critical"


def export_cycle_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 80388.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 80388.0:
            break
        spent += amount
        accepted += 1
    return accepted

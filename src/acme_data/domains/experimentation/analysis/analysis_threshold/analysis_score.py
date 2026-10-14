"""Analysis scores: the record, its validation rules, stores, calculation, views, workflow, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take, unique_strings
from acme_data.kit.flags import Registry
from acme_data.kit.text import normalize, truncate


class AnalysisScoreStatus(StrEnum):
    """Where a analysis score is in its life cycle."""

    DRAFT = "draft"
    PENDING = "pending"
    ACTIVE = "active"
    SUSPENDED = "suspended"
    CLOSED = "closed"


@dataclass
class AnalysisScore:
    """A analysis score as the analysis team keeps it."""

    code: str
    label: str
    created_at: int
    description: str
    name: str
    status: AnalysisScoreStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case AnalysisScoreStatus.CLOSED:
                return True
        return False

    def can_move_to(self, next_: AnalysisScoreStatus) -> bool:
        match self.status:
            case AnalysisScoreStatus.DRAFT:
                match next_:
                    case AnalysisScoreStatus.CLOSED:
                        return True
                return False
            case AnalysisScoreStatus.PENDING:
                match next_:
                    case AnalysisScoreStatus.ACTIVE:
                        return True
                return False
            case AnalysisScoreStatus.ACTIVE:
                return next_ == AnalysisScoreStatus.SUSPENDED or next_ == AnalysisScoreStatus.CLOSED
            case AnalysisScoreStatus.SUSPENDED:
                match next_:
                    case AnalysisScoreStatus.CLOSED:
                        return True
                return False
        return False

    def move_to(self, next_: AnalysisScoreStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"analysis score {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.created_at = int(time.time())

    def display_label(self) -> str:
        return f"{self.code}: {self.label}"

    def measured_value(self) -> float:
        return float(self.created_at)

    def copy(self) -> AnalysisScore:
        return AnalysisScore(
            code=self.code,
            label=self.label,
            created_at=self.created_at,
            description=self.description,
            name=self.name,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.label)


def new_analysis_score(code: str, label: str) -> AnalysisScore:
    """Starts a analysis score in status draft."""
    return AnalysisScore(
        code=code,
        label=label,
        created_at=0,
        description="",
        name="",
        status=AnalysisScoreStatus.DRAFT,
    )


class AnalysisScoreRule(Protocol):
    """A rule a analysis score must pass. Check returns its problems, or none."""

    def check(self, item: AnalysisScore) -> list[str]: ...


@dataclass
class AnalysisScoreAllowedNameRule:
    allowed: list[str]

    def check(self, item: AnalysisScore) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.name) in self.allowed:
            return [f"name {item.name} is expired"]
        return []


@dataclass
class AnalysisScoreRequiredLabelRule:
    message: str

    def check(self, item: AnalysisScore) -> list[str]:
        if item.label.strip() == "":
            return [self.message]
        return []


@dataclass
class AnalysisScoreLabelLengthRule:
    max_length: int

    def check(self, item: AnalysisScore) -> list[str]:
        size = len(item.label)
        if size > self.max_length:
            return [f"label is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class AnalysisScoreValidator:
    """Runs every rule of a analysis score."""

    rules: list[AnalysisScoreRule]

    def validate(self, item: AnalysisScore) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: AnalysisScore) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[AnalysisScore]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_analysis_score_validator() -> AnalysisScoreValidator:
    return AnalysisScoreValidator(
        rules=[AnalysisScoreAllowedNameRule(allowed=[]), AnalysisScoreRequiredLabelRule(message="analysis score needs an entry"), AnalysisScoreLabelLengthRule(max_length=80)],
    )


class AnalysisScoreStore(Protocol):
    """Keeps analysis scores by code."""

    def find(self, code: str) -> AnalysisScore | None: ...

    def save(self, item: AnalysisScore) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[AnalysisScore]: ...


@dataclass
class MemoryAnalysisScoreStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, AnalysisScore]
    order: list[str]

    def find(self, code: str) -> AnalysisScore | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: AnalysisScore) -> None:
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

    def list(self) -> list[AnalysisScore]:
        out: list[AnalysisScore] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_analysis_score_store() -> AnalysisScoreStore:
    return MemoryAnalysisScoreStore(items={}, order=[])


@dataclass
class CachedAnalysisScoreStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryAnalysisScoreStore
    entries: dict[str, AnalysisScore]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> AnalysisScore | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> AnalysisScore | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: AnalysisScore) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[AnalysisScore]:
        return self.inner.list()


def new_cached_analysis_score_store(inner: MemoryAnalysisScoreStore, ttl: int, clock: Clock) -> AnalysisScoreStore:
    return CachedAnalysisScoreStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class AnalysisScoreQuery:
    """Selects analysis scores. Empty fields match all."""

    label: str
    min_created_at: int
    statuses: list[str]
    limit: int

    def matches(self, item: AnalysisScore) -> bool:
        if self.label != "" and normalize(item.label) != normalize(self.label):
            return False
        if item.created_at < self.min_created_at:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[AnalysisScore]) -> list[AnalysisScore]:
        matched: list[AnalysisScore] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_analysis_scores(store: AnalysisScoreStore, query: AnalysisScoreQuery) -> list[AnalysisScore]:
    return query.apply(store.list())


class AnalysisScoreAdjuster(Protocol):
    """One step of the analysis score calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: AnalysisScore, value: float) -> float: ...


@dataclass
class CapAnalysisScoreAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: AnalysisScore, value: float) -> float:
        return min(value, self.cap)


@dataclass
class AnalysisScoreCreatedAtOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus created at times {self.weight}"

    def adjust(self, item: AnalysisScore, value: float) -> float:
        return value + float(item.created_at) * self.weight


@dataclass
class FlaggedAnalysisScoreAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: AnalysisScore, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class AnalysisScoreEngine:
    """Runs the analysis score steps in order and keeps a trace of each."""

    steps: list[AnalysisScoreAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def compute(self, item: AnalysisScore) -> float:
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

    def evaluate_all(self, items: list[AnalysisScore]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.compute(item)
        return results


def default_analysis_score_engine(flags: Registry) -> AnalysisScoreEngine:
    return AnalysisScoreEngine(
        steps=[CapAnalysisScoreAdjuster(cap=31490.0), AnalysisScoreCreatedAtOffsetAdjuster(weight=0.71), FlaggedAnalysisScoreAdjuster(flags=flags, flag="analysis-score-adaptive", percent=-4.7)],
        trace=[],
        floor=2.3,
        ceiling=80942.3,
    )


@dataclass
class AnalysisScoreView:
    """How screens and exports show a analysis score."""

    code_text: str
    label: str
    created_at: str
    description: str
    name: str
    status_label: str


def to_analysis_score_view(item: AnalysisScore) -> AnalysisScoreView:
    return AnalysisScoreView(
        code_text=truncate(item.code, 40),
        label=item.label,
        created_at=str(item.created_at),
        description=item.description,
        name=truncate(item.name, 80),
        status_label=f"{item.status}".upper(),
    )


def to_analysis_score_views(items: list[AnalysisScore]) -> list[AnalysisScoreView]:
    views: list[AnalysisScoreView] = []
    for item in items:
        views.append(to_analysis_score_view(item))
    return views


def sum_analysis_score_view(view: AnalysisScoreView) -> float:
    parsed_created_at = int(view.created_at)
    return float(parsed_created_at)


@dataclass
class AnalysisScoreService:
    """Moves analysis scores through their life cycle and keeps a journal of what it did."""

    store: AnalysisScoreStore
    validator: AnalysisScoreValidator
    clock: Clock
    journal: list[str]
    engine: AnalysisScoreEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def submit(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"analysis score {code} not found")
        self.validator.require_valid(item)
        item.move_to(AnalysisScoreStatus.PENDING)
        self.store.save(item)
        self._note(f"{code} is pending")

    def settle(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"analysis score {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(AnalysisScoreStatus.CLOSED)
        self.store.save(item)
        self._note(f"{code} is closed: {reason}")

    def estimate(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"analysis score {code} not found")
        result = self.engine.compute(item)
        self._note(f"{code} evaluated at {result}")
        return result

    def sweep(self, cutoff: int) -> int:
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


def new_analysis_score_service(store: AnalysisScoreStore, clock: Clock, flags: Registry) -> AnalysisScoreService:
    return AnalysisScoreService(
        store=store,
        validator=default_analysis_score_validator(),
        clock=clock,
        journal=[],
        engine=default_analysis_score_engine(flags),
    )


def merge_analysis_score_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def normalize_analysis_score_code(code: str) -> str:
    """Puts a analysis score code in its canonical AS- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("AS-"):
        return clean
    return f"AS-{clean.replace(' ', '-')}"

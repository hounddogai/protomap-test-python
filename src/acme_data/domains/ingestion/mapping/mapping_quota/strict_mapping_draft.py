"""Strict mapping drafts: the record, its validation rules, stores, calculation, views, workflow, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.numbers import clamp, round_to
from acme_data.kit.text import normalize, truncate


class StrictMappingDraftStatus(StrEnum):
    """Where a strict mapping draft is in its life cycle."""

    OPEN = "open"
    IN_REVIEW = "in_review"
    RESOLVED = "resolved"
    REOPENED = "reopened"
    ARCHIVED = "archived"


@dataclass
class StrictMappingDraft:
    """One strict mapping draft, with what the planners need to act on it."""

    code: str
    label: str
    freshness_hours: int
    ends_at: int
    ceiling: float
    notes: str
    feature_name: str
    timezone: str
    partition: str
    margin: float
    amount: float
    status: StrictMappingDraftStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case StrictMappingDraftStatus.ARCHIVED:
                return True
        return False

    def can_move_to(self, next_: StrictMappingDraftStatus) -> bool:
        match self.status:
            case StrictMappingDraftStatus.OPEN:
                return next_ == StrictMappingDraftStatus.IN_REVIEW
            case StrictMappingDraftStatus.IN_REVIEW:
                return next_ == StrictMappingDraftStatus.RESOLVED
            case StrictMappingDraftStatus.RESOLVED:
                return next_ == StrictMappingDraftStatus.REOPENED or next_ == StrictMappingDraftStatus.ARCHIVED
            case StrictMappingDraftStatus.REOPENED:
                return next_ == StrictMappingDraftStatus.ARCHIVED
        return False

    def move_to(self, next_: StrictMappingDraftStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"strict mapping draft {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.ends_at = int(time.time())

    def display_label(self) -> str:
        return f"{self.code}: {self.label}"

    def net_load(self) -> float:
        return round(self.margin * float(self.ends_at), 2)

    def copy(self) -> StrictMappingDraft:
        return StrictMappingDraft(
            code=self.code,
            label=self.label,
            freshness_hours=self.freshness_hours,
            ends_at=self.ends_at,
            ceiling=self.ceiling,
            notes=self.notes,
            feature_name=self.feature_name,
            timezone=self.timezone,
            partition=self.partition,
            margin=self.margin,
            amount=self.amount,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.label)


def new_strict_mapping_draft(code: str, label: str) -> StrictMappingDraft:
    """Starts a strict mapping draft in status open."""
    return StrictMappingDraft(
        code=code,
        label=label,
        freshness_hours=0,
        ends_at=0,
        ceiling=0.0,
        notes="",
        feature_name="",
        timezone="",
        partition="",
        margin=0.0,
        amount=0.0,
        status=StrictMappingDraftStatus.OPEN,
    )


class StrictMappingDraftRule(Protocol):
    """A rule a strict mapping draft must pass. Check returns its problems, or none."""

    def check(self, item: StrictMappingDraft) -> list[str]: ...


@dataclass
class StrictMappingDraftMarginRangeRule:
    min: float
    max: float

    def check(self, item: StrictMappingDraft) -> list[str]:
        value = item.margin
        problems: list[str] = []
        if value < self.min:
            problems.append(f"margin {value} is below {self.min}")
        if value > self.max:
            problems.append(f"margin {value} is above {self.max}")
        return problems


@dataclass
class StrictMappingDraftFeatureNameLengthRule:
    max_length: int

    def check(self, item: StrictMappingDraft) -> list[str]:
        size = len(item.feature_name)
        if size > self.max_length:
            return [f"feature name is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class StrictMappingDraftCodeLengthRule:
    max_length: int

    def check(self, item: StrictMappingDraft) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class StrictMappingDraftNotesLengthRule:
    max_length: int

    def check(self, item: StrictMappingDraft) -> list[str]:
        size = len(item.notes)
        if size > self.max_length:
            return [f"notes is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class StrictMappingDraftRequiredCodeRule:
    message: str

    def check(self, item: StrictMappingDraft) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class StrictMappingDraftValidator:
    """Runs every rule of a strict mapping draft."""

    rules: list[StrictMappingDraftRule]

    def validate(self, item: StrictMappingDraft) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: StrictMappingDraft) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[StrictMappingDraft]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_strict_mapping_draft_validator() -> StrictMappingDraftValidator:
    return StrictMappingDraftValidator(
        rules=[StrictMappingDraftMarginRangeRule(min=0.5, max=3803.2), StrictMappingDraftFeatureNameLengthRule(max_length=80), StrictMappingDraftCodeLengthRule(max_length=64), StrictMappingDraftNotesLengthRule(max_length=86400), StrictMappingDraftRequiredCodeRule(message="strict mapping draft needs an entry")],
    )


class StrictMappingDraftStore(Protocol):
    """Keeps strict mapping drafts by code."""

    def find(self, code: str) -> StrictMappingDraft | None: ...

    def save(self, item: StrictMappingDraft) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[StrictMappingDraft]: ...


@dataclass
class MemoryStrictMappingDraftStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, StrictMappingDraft]
    order: list[str]

    def find(self, code: str) -> StrictMappingDraft | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: StrictMappingDraft) -> None:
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

    def list(self) -> list[StrictMappingDraft]:
        out: list[StrictMappingDraft] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_strict_mapping_draft_store() -> StrictMappingDraftStore:
    return MemoryStrictMappingDraftStore(items={}, order=[])


@dataclass
class CachedStrictMappingDraftStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryStrictMappingDraftStore
    entries: dict[str, StrictMappingDraft]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> StrictMappingDraft | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> StrictMappingDraft | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: StrictMappingDraft) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[StrictMappingDraft]:
        return self.inner.list()


def new_cached_strict_mapping_draft_store(
    inner: MemoryStrictMappingDraftStore,
    ttl: int,
    clock: Clock,
) -> StrictMappingDraftStore:
    return CachedStrictMappingDraftStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class StrictMappingDraftQuery:
    """Selects strict mapping drafts. Empty fields match all."""

    label: str
    min_ceiling: float
    statuses: list[str]
    limit: int

    def matches(self, item: StrictMappingDraft) -> bool:
        if self.label != "" and normalize(item.label) != normalize(self.label):
            return False
        if item.ceiling < self.min_ceiling:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[StrictMappingDraft]) -> list[StrictMappingDraft]:
        matched: list[StrictMappingDraft] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_strict_mapping_drafts(
    store: StrictMappingDraftStore,
    query: StrictMappingDraftQuery,
) -> list[StrictMappingDraft]:
    return query.apply(store.list())


class StrictMappingDraftAdjuster(Protocol):
    """One step of the strict mapping draft calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: StrictMappingDraft, value: float) -> float: ...


@dataclass
class MinimumStrictMappingDraftAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: StrictMappingDraft, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class TieredStrictMappingDraftAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: StrictMappingDraft, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class StrictMappingDraftEndsAtOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus ends at times {self.weight}"

    def adjust(self, item: StrictMappingDraft, value: float) -> float:
        return value + float(item.ends_at) * self.weight


@dataclass
class StrictMappingDraftEngine:
    """Runs the strict mapping draft steps in order and keeps a trace of each."""

    steps: list[StrictMappingDraftAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def compute(self, item: StrictMappingDraft) -> float:
        current = item.net_load()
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

    def evaluate_all(self, items: list[StrictMappingDraft]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.compute(item)
        return results


def default_strict_mapping_draft_engine() -> StrictMappingDraftEngine:
    return StrictMappingDraftEngine(
        steps=[MinimumStrictMappingDraftAdjuster(minimum=47.3), TieredStrictMappingDraftAdjuster(bounds=[1470.0, 2305.0, 9108.0], rates=[0.82, 1.17, 1.18]), StrictMappingDraftEndsAtOffsetAdjuster(weight=0.5)],
        trace=[],
        floor=4.0,
        ceiling=86002.0,
    )


@dataclass
class StrictMappingDraftView:
    """How screens and exports show a strict mapping draft."""

    code: str
    label: str
    freshness_hours: str
    ends_at: str
    ceiling: str
    notes: str
    feature_name_text: str
    timezone_text: str
    partition: str
    margin: str
    amount: str
    status_label: str


def to_strict_mapping_draft_view(item: StrictMappingDraft) -> StrictMappingDraftView:
    return StrictMappingDraftView(
        code=truncate(item.code, 80),
        label=item.label,
        freshness_hours=str(item.freshness_hours),
        ends_at=str(item.ends_at),
        ceiling=format(item.ceiling, ".2f"),
        notes=item.notes,
        feature_name_text=truncate(item.feature_name, 40),
        timezone_text=item.timezone,
        partition=item.partition,
        margin=format(item.margin, ".2f"),
        amount=format(item.amount, ".2f"),
        status_label=f"{item.status}".upper(),
    )


def to_strict_mapping_draft_views(items: list[StrictMappingDraft]) -> list[StrictMappingDraftView]:
    views: list[StrictMappingDraftView] = []
    for item in items:
        views.append(to_strict_mapping_draft_view(item))
    return views


def sum_strict_mapping_draft_view(view: StrictMappingDraftView) -> float:
    parsed_freshness_hours = int(view.freshness_hours)
    parsed_ends_at = int(view.ends_at)
    parsed_ceiling = float(view.ceiling)
    return float(parsed_freshness_hours) + float(parsed_ends_at) + parsed_ceiling


@dataclass
class StrictMappingDraftWorkflow:
    """Moves strict mapping drafts through their life cycle and keeps a journal of what it did."""

    store: StrictMappingDraftStore
    validator: StrictMappingDraftValidator
    clock: Clock
    journal: list[str]
    engine: StrictMappingDraftEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def open(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"strict mapping draft {code} not found")
        self.validator.require_valid(item)
        item.move_to(StrictMappingDraftStatus.IN_REVIEW)
        self.store.save(item)
        self._note(f"{code} is in review")

    def close(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"strict mapping draft {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(StrictMappingDraftStatus.ARCHIVED)
        self.store.save(item)
        self._note(f"{code} is archived: {reason}")

    def quote(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"strict mapping draft {code} not found")
        result = self.engine.compute(item)
        self._note(f"{code} evaluated at {result}")
        return result

    def review_stale(self, cutoff: int) -> int:
        changed = 0
        for item in self.store.list():
            if item.is_terminal():
                continue
            if item.ends_at > cutoff:
                continue
            problems = self.validator.validate(item)
            if len(problems) == 0:
                continue
            self._note(f"{item.code} needs attention: {', '.join(problems)}")
            changed += 1
        return changed


def new_strict_mapping_draft_workflow(store: StrictMappingDraftStore, clock: Clock) -> StrictMappingDraftWorkflow:
    return StrictMappingDraftWorkflow(
        store=store,
        validator=default_strict_mapping_draft_validator(),
        clock=clock,
        journal=[],
        engine=default_strict_mapping_draft_engine(),
    )


def normalize_strict_mapping_draft_code(code: str) -> str:
    """Puts a strict mapping draft code in its canonical SMD- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("SMD-"):
        return clean
    return f"SMD-{clean.replace(' ', '-')}"


def strict_mapping_draft_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 900:
        return 0
    return span // 60


def strict_mapping_draft_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 5)) * 1.87
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def strict_mapping_draft_bucket(value: float) -> str:
    lower = round_to(value - 5.0, 10.0)
    return f"{lower}-{lower + 10.0}"

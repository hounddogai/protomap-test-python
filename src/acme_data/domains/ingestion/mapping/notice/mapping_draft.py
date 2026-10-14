"""Mapping drafts: the record, its validation rules, stores, calculation, views, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.numbers import clamp, round_to
from acme_data.kit.text import normalize, truncate


class MappingDraftStatus(StrEnum):
    """Where a mapping draft is in its life cycle."""

    IDLE = "idle"
    WARMING = "warming"
    READY = "ready"
    DRAINING = "draining"
    STOPPED = "stopped"


@dataclass
class MappingDraft:
    """The record of a mapping draft and its current status."""

    code: str
    label: str
    timezone: str
    category: str
    score: float
    ceiling: float
    rate: float
    budget: float
    contact_email: str
    column: str
    status: MappingDraftStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case MappingDraftStatus.STOPPED:
                return True
        return False

    def can_move_to(self, next_: MappingDraftStatus) -> bool:
        match self.status:
            case MappingDraftStatus.IDLE:
                match next_:
                    case MappingDraftStatus.WARMING:
                        return True
                return False
            case MappingDraftStatus.WARMING:
                match next_:
                    case MappingDraftStatus.READY | MappingDraftStatus.DRAINING:
                        return True
                return False
            case MappingDraftStatus.READY:
                return next_ == MappingDraftStatus.DRAINING or next_ == MappingDraftStatus.STOPPED
            case MappingDraftStatus.DRAINING:
                return next_ == MappingDraftStatus.STOPPED
        return False

    def move_to(self, next_: MappingDraftStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"mapping draft {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{self.code} ({self.label})"

    def adjusted_load(self) -> float:
        return round(self.score * self.ceiling, 2)

    def copy(self) -> MappingDraft:
        return MappingDraft(
            code=self.code,
            label=self.label,
            timezone=self.timezone,
            category=self.category,
            score=self.score,
            ceiling=self.ceiling,
            rate=self.rate,
            budget=self.budget,
            contact_email=self.contact_email,
            column=self.column,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.category)


def new_mapping_draft(code: str, label: str) -> MappingDraft:
    """Starts a mapping draft in status idle."""
    return MappingDraft(
        code=code,
        label=label,
        timezone="",
        category="",
        score=0.0,
        ceiling=0.0,
        rate=0.0,
        budget=0.0,
        contact_email="",
        column="",
        status=MappingDraftStatus.IDLE,
    )


class MappingDraftRule(Protocol):
    """A rule a mapping draft must pass. Check returns its problems, or none."""

    def check(self, item: MappingDraft) -> list[str]: ...


@dataclass
class MappingDraftBudgetRangeRule:
    min: float
    max: float

    def check(self, item: MappingDraft) -> list[str]:
        value = item.budget
        problems: list[str] = []
        if value < self.min:
            problems.append(f"budget {value} is below {self.min}")
        if value > self.max:
            problems.append(f"budget {value} is above {self.max}")
        return problems


@dataclass
class MappingDraftRequiredCodeRule:
    message: str

    def check(self, item: MappingDraft) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class MappingDraftRequiredTimezoneRule:
    message: str

    def check(self, item: MappingDraft) -> list[str]:
        if item.timezone.strip() == "":
            return [self.message]
        return []


@dataclass
class MappingDraftCodePrefixRule:
    prefix: str

    def check(self, item: MappingDraft) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class MappingDraftLabelLengthRule:
    max_length: int

    def check(self, item: MappingDraft) -> list[str]:
        size = len(item.label)
        if size > self.max_length:
            return [f"label is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class MappingDraftRequiredCategoryRule:
    message: str

    def check(self, item: MappingDraft) -> list[str]:
        if item.category.strip() == "":
            return [self.message]
        return []


@dataclass
class MappingDraftValidator:
    """Runs every rule of a mapping draft."""

    rules: list[MappingDraftRule]

    def validate(self, item: MappingDraft) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: MappingDraft) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[MappingDraft]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_mapping_draft_validator() -> MappingDraftValidator:
    return MappingDraftValidator(
        rules=[MappingDraftBudgetRangeRule(min=4.2, max=2019.9), MappingDraftRequiredCodeRule(message="mapping draft needs this field"), MappingDraftRequiredTimezoneRule(message="mapping draft needs this field"), MappingDraftCodePrefixRule(prefix="ACM"), MappingDraftLabelLengthRule(max_length=80), MappingDraftRequiredCategoryRule(message="mapping draft needs a value")],
    )


class MappingDraftStore(Protocol):
    """Keeps mapping drafts by code."""

    def find(self, code: str) -> MappingDraft | None: ...

    def save(self, item: MappingDraft) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[MappingDraft]: ...


@dataclass
class MemoryMappingDraftStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, MappingDraft]
    order: list[str]

    def find(self, code: str) -> MappingDraft | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: MappingDraft) -> None:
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

    def list(self) -> list[MappingDraft]:
        out: list[MappingDraft] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_mapping_draft_store() -> MappingDraftStore:
    return MemoryMappingDraftStore(items={}, order=[])


@dataclass
class CachedMappingDraftStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryMappingDraftStore
    entries: dict[str, MappingDraft]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> MappingDraft | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> MappingDraft | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: MappingDraft) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[MappingDraft]:
        return self.inner.list()


def new_cached_mapping_draft_store(inner: MemoryMappingDraftStore, ttl: int, clock: Clock) -> MappingDraftStore:
    return CachedMappingDraftStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class MappingDraftQuery:
    """Selects mapping drafts. Empty fields match all."""

    category: str
    min_ceiling: float
    statuses: list[str]
    limit: int

    def matches(self, item: MappingDraft) -> bool:
        if self.category != "" and normalize(item.category) != normalize(self.category):
            return False
        if item.ceiling < self.min_ceiling:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[MappingDraft]) -> list[MappingDraft]:
        matched: list[MappingDraft] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_mapping_drafts(store: MappingDraftStore, query: MappingDraftQuery) -> list[MappingDraft]:
    return query.apply(store.list())


class MappingDraftAdjuster(Protocol):
    """One step of the mapping draft calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: MappingDraft, value: float) -> float: ...


@dataclass
class CapMappingDraftAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: MappingDraft, value: float) -> float:
        return min(value, self.cap)


@dataclass
class MappingDraftBudgetOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus budget times {self.weight}"

    def adjust(self, item: MappingDraft, value: float) -> float:
        return value + item.budget * self.weight


@dataclass
class RoundingMappingDraftAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: MappingDraft, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class CategoryMappingDraftAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by category"

    def adjust(self, item: MappingDraft, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class MappingDraftEngine:
    """Runs the mapping draft steps in order and keeps a trace of each."""

    steps: list[MappingDraftAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def price(self, item: MappingDraft) -> float:
        current = item.adjusted_load()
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

    def evaluate_all(self, items: list[MappingDraft]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.price(item)
        return results


def default_mapping_draft_engine() -> MappingDraftEngine:
    return MappingDraftEngine(
        steps=[CapMappingDraftAdjuster(cap=41166.0), MappingDraftBudgetOffsetAdjuster(weight=0.06), RoundingMappingDraftAdjuster(step=1.0), CategoryMappingDraftAdjuster(factors={"online": 0.97, "central": 0.76})],
        trace=[],
        floor=0.2,
        ceiling=90796.5,
    )


@dataclass
class MappingDraftView:
    """How screens and exports show a mapping draft."""

    code_text: str
    label: str
    timezone: str
    category: str
    score_text: str
    ceiling: str
    rate: str
    budget: str
    contact_email_text: str
    column_text: str
    status_label: str


def to_mapping_draft_view(item: MappingDraft) -> MappingDraftView:
    return MappingDraftView(
        code_text=item.code,
        label=truncate(item.label, 40),
        timezone=item.timezone,
        category=item.category,
        score_text=format(item.score, ".2f"),
        ceiling=format(item.ceiling, ".2f"),
        rate=format(item.rate, ".2f"),
        budget=format(item.budget, ".2f"),
        contact_email_text=truncate(item.contact_email, 64),
        column_text=item.column,
        status_label=f"{item.status}".upper(),
    )


def to_mapping_draft_views(items: list[MappingDraft]) -> list[MappingDraftView]:
    views: list[MappingDraftView] = []
    for item in items:
        views.append(to_mapping_draft_view(item))
    return views


def sum_mapping_draft_view(view: MappingDraftView) -> float:
    parsed_score = float(view.score_text)
    parsed_ceiling = float(view.ceiling)
    parsed_rate = float(view.rate)
    return parsed_score + parsed_ceiling + parsed_rate


def mapping_draft_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 5)) * 2.93
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def classify_mapping_draft(score: float) -> str:
    """Names the band a mapping draft score falls in."""
    if score < 8.4:
        return "critical"
    if score < 16.2:
        return "low"
    if score < 26.9:
        return "watch"
    if score < 46.5:
        return "high"
    return "medium"


def mapping_draft_bucket(value: float) -> str:
    lower = round_to(value - 5.0, 10.0)
    return f"{lower}-{lower + 10.0}"

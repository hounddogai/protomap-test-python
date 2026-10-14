"""Weighted certification drafts: the record, its validation rules, stores, calculation, views, workflow, and policies.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp, round_to
from acme_data.kit.text import normalize, truncate


class WeightedCertificationDraftStatus(StrEnum):
    """Where a weighted certification draft is in its life cycle."""

    PLANNED = "planned"
    SCHEDULED = "scheduled"
    IN_PROGRESS = "in_progress"
    COMPLETED = "completed"
    CANCELLED = "cancelled"


@dataclass
class WeightedCertificationDraft:
    """One weighted certification draft, with what the planners need to act on it."""

    code: str
    title: str
    weight: float
    description: str
    priority: int
    quantity: int
    contact_email: str
    duration_minutes: int
    attempts: int
    channel: str
    timezone: str
    status: WeightedCertificationDraftStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case WeightedCertificationDraftStatus.CANCELLED:
                return True
        return False

    def can_move_to(self, next_: WeightedCertificationDraftStatus) -> bool:
        match self.status:
            case WeightedCertificationDraftStatus.PLANNED:
                return next_ == WeightedCertificationDraftStatus.SCHEDULED or next_ == WeightedCertificationDraftStatus.CANCELLED
            case WeightedCertificationDraftStatus.SCHEDULED:
                match next_:
                    case WeightedCertificationDraftStatus.IN_PROGRESS | WeightedCertificationDraftStatus.CANCELLED:
                        return True
                return False
            case WeightedCertificationDraftStatus.IN_PROGRESS:
                match next_:
                    case WeightedCertificationDraftStatus.CANCELLED:
                        return True
                return False
            case WeightedCertificationDraftStatus.COMPLETED:
                return next_ == WeightedCertificationDraftStatus.CANCELLED
        return False

    def move_to(self, next_: WeightedCertificationDraftStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"weighted certification draft {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code}: {self.title}"

    def projected_volume(self) -> float:
        return round(float(self.priority) - self.weight, 2)

    def copy(self) -> WeightedCertificationDraft:
        return WeightedCertificationDraft(
            code=self.code,
            title=self.title,
            weight=self.weight,
            description=self.description,
            priority=self.priority,
            quantity=self.quantity,
            contact_email=self.contact_email,
            duration_minutes=self.duration_minutes,
            attempts=self.attempts,
            channel=self.channel,
            timezone=self.timezone,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.channel)


def new_weighted_certification_draft(code: str, title: str) -> WeightedCertificationDraft:
    """Starts a weighted certification draft in status planned."""
    return WeightedCertificationDraft(
        code=code,
        title=title,
        weight=0.0,
        description="",
        priority=0,
        quantity=0,
        contact_email="",
        duration_minutes=0,
        attempts=0,
        channel="",
        timezone="",
        status=WeightedCertificationDraftStatus.PLANNED,
    )


class WeightedCertificationDraftRule(Protocol):
    """A rule a weighted certification draft must pass. Check returns its problems, or none."""

    def check(self, item: WeightedCertificationDraft) -> list[str]: ...


@dataclass
class WeightedCertificationDraftCodeLengthRule:
    max_length: int

    def check(self, item: WeightedCertificationDraft) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class WeightedCertificationDraftRequiredContactEmailRule:
    message: str

    def check(self, item: WeightedCertificationDraft) -> list[str]:
        if item.contact_email.strip() == "":
            return [self.message]
        return []


@dataclass
class WeightedCertificationDraftRequiredDescriptionRule:
    message: str

    def check(self, item: WeightedCertificationDraft) -> list[str]:
        if item.description.strip() == "":
            return [self.message]
        return []


@dataclass
class WeightedCertificationDraftQuantityRangeRule:
    min: int
    max: int

    def check(self, item: WeightedCertificationDraft) -> list[str]:
        value = item.quantity
        if value < self.min or value > self.max:
            return [f"quantity {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class WeightedCertificationDraftDurationMinutesRangeRule:
    min: int
    max: int

    def check(self, item: WeightedCertificationDraft) -> list[str]:
        value = item.duration_minutes
        problems: list[str] = []
        if value < self.min:
            problems.append(f"duration minutes {value} is below {self.min}")
        if value > self.max:
            problems.append(f"duration minutes {value} is above {self.max}")
        return problems


@dataclass
class WeightedCertificationDraftWeightRangeRule:
    min: float
    max: float

    def check(self, item: WeightedCertificationDraft) -> list[str]:
        value = item.weight
        if value < self.min or value > self.max:
            return [f"weight {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class WeightedCertificationDraftValidator:
    """Runs every rule of a weighted certification draft."""

    rules: list[WeightedCertificationDraftRule]

    def validate(self, item: WeightedCertificationDraft) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: WeightedCertificationDraft) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[WeightedCertificationDraft]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_weighted_certification_draft_validator() -> WeightedCertificationDraftValidator:
    return WeightedCertificationDraftValidator(
        rules=[WeightedCertificationDraftCodeLengthRule(max_length=86400), WeightedCertificationDraftRequiredContactEmailRule(message="weighted certification draft needs this field"), WeightedCertificationDraftRequiredDescriptionRule(message="weighted certification draft needs this field"), WeightedCertificationDraftQuantityRangeRule(min=64, max=86400), WeightedCertificationDraftDurationMinutesRangeRule(min=255, max=3600), WeightedCertificationDraftWeightRangeRule(min=6.5, max=1434.6)],
    )


class WeightedCertificationDraftStore(Protocol):
    """Keeps weighted certification drafts by code."""

    def find(self, code: str) -> WeightedCertificationDraft | None: ...

    def save(self, item: WeightedCertificationDraft) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[WeightedCertificationDraft]: ...


@dataclass
class MemoryWeightedCertificationDraftStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, WeightedCertificationDraft]
    order: list[str]

    def find(self, code: str) -> WeightedCertificationDraft | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: WeightedCertificationDraft) -> None:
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

    def list(self) -> list[WeightedCertificationDraft]:
        out: list[WeightedCertificationDraft] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_weighted_certification_draft_store() -> WeightedCertificationDraftStore:
    return MemoryWeightedCertificationDraftStore(items={}, order=[])


@dataclass
class CachedWeightedCertificationDraftStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryWeightedCertificationDraftStore
    entries: dict[str, WeightedCertificationDraft]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> WeightedCertificationDraft | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> WeightedCertificationDraft | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: WeightedCertificationDraft) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[WeightedCertificationDraft]:
        return self.inner.list()


def new_cached_weighted_certification_draft_store(
    inner: MemoryWeightedCertificationDraftStore,
    ttl: int,
    clock: Clock,
) -> WeightedCertificationDraftStore:
    return CachedWeightedCertificationDraftStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class WeightedCertificationDraftQuery:
    """Selects weighted certification drafts. Empty fields match all."""

    channel: str
    min_priority: int
    statuses: list[str]
    limit: int

    def matches(self, item: WeightedCertificationDraft) -> bool:
        if self.channel != "" and normalize(item.channel) != normalize(self.channel):
            return False
        if item.priority < self.min_priority:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[WeightedCertificationDraft]) -> list[WeightedCertificationDraft]:
        matched: list[WeightedCertificationDraft] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_weighted_certification_drafts(
    store: WeightedCertificationDraftStore,
    query: WeightedCertificationDraftQuery,
) -> list[WeightedCertificationDraft]:
    return query.apply(store.list())


class WeightedCertificationDraftFactor(Protocol):
    """One step of the weighted certification draft calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: WeightedCertificationDraft, value: float) -> float: ...


@dataclass
class RoundingWeightedCertificationDraftAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: WeightedCertificationDraft, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class FlaggedWeightedCertificationDraftAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: WeightedCertificationDraft, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class MinimumWeightedCertificationDraftAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: WeightedCertificationDraft, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class CapWeightedCertificationDraftAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: WeightedCertificationDraft, value: float) -> float:
        return min(value, self.cap)


@dataclass
class WeightedCertificationDraftEngine:
    """Runs the weighted certification draft steps in order and keeps a trace of each."""

    steps: list[WeightedCertificationDraftFactor]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: WeightedCertificationDraft) -> float:
        current = item.projected_volume()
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

    def evaluate_all(self, items: list[WeightedCertificationDraft]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_weighted_certification_draft_engine(flags: Registry) -> WeightedCertificationDraftEngine:
    return WeightedCertificationDraftEngine(
        steps=[RoundingWeightedCertificationDraftAdjuster(step=0.05), FlaggedWeightedCertificationDraftAdjuster(flags=flags, flag="weighted-certification-draft-weighted", percent=8.5), MinimumWeightedCertificationDraftAdjuster(minimum=34.6), CapWeightedCertificationDraftAdjuster(cap=27623.0)],
        trace=[],
        floor=2.7,
        ceiling=6897.2,
    )


@dataclass
class WeightedCertificationDraftView:
    """How screens and exports show a weighted certification draft."""

    code: str
    title: str
    weight: str
    description: str
    priority_text: str
    quantity_text: str
    contact_email: str
    duration_minutes_text: str
    attempts: str
    channel: str
    timezone_text: str
    status_label: str


def to_weighted_certification_draft_view(item: WeightedCertificationDraft) -> WeightedCertificationDraftView:
    return WeightedCertificationDraftView(
        code=item.code,
        title=truncate(item.title, 64),
        weight=format(item.weight, ".2f"),
        description=item.description,
        priority_text=str(item.priority),
        quantity_text=str(item.quantity),
        contact_email=item.contact_email,
        duration_minutes_text=str(item.duration_minutes),
        attempts=str(item.attempts),
        channel=truncate(item.channel, 64),
        timezone_text=item.timezone,
        status_label=f"{item.status}".upper(),
    )


def to_weighted_certification_draft_views(
    items: list[WeightedCertificationDraft],
) -> list[WeightedCertificationDraftView]:
    views: list[WeightedCertificationDraftView] = []
    for item in items:
        views.append(to_weighted_certification_draft_view(item))
    return views


def sum_weighted_certification_draft_view(view: WeightedCertificationDraftView) -> float:
    parsed_weight = float(view.weight)
    parsed_priority = int(view.priority_text)
    parsed_quantity = int(view.quantity_text)
    return parsed_weight + float(parsed_priority) + float(parsed_quantity)


@dataclass
class WeightedCertificationDraftWorkflow:
    """Moves weighted certification drafts through their life cycle and keeps a journal of what it did."""

    store: WeightedCertificationDraftStore
    validator: WeightedCertificationDraftValidator
    clock: Clock
    journal: list[str]
    engine: WeightedCertificationDraftEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def advance(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"weighted certification draft {code} not found")
        self.validator.require_valid(item)
        item.move_to(WeightedCertificationDraftStatus.SCHEDULED)
        self.store.save(item)
        self._note(f"{code} is scheduled")

    def close(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"weighted certification draft {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(WeightedCertificationDraftStatus.CANCELLED)
        self.store.save(item)
        self._note(f"{code} is cancelled: {reason}")

    def quote(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"weighted certification draft {code} not found")
        result = self.engine.evaluate(item)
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


def new_weighted_certification_draft_workflow(
    store: WeightedCertificationDraftStore,
    clock: Clock,
    flags: Registry,
) -> WeightedCertificationDraftWorkflow:
    return WeightedCertificationDraftWorkflow(
        store=store,
        validator=default_weighted_certification_draft_validator(),
        clock=clock,
        journal=[],
        engine=default_weighted_certification_draft_engine(flags),
    )


def weighted_certification_draft_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 900:
        return 0
    return span // 3600


def weighted_certification_draft_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 5)) * 1.58
    if not active:
        weight = weight / 2.0
    return round(weight, 2)

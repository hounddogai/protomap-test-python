"""Legacy profile checkpoints: the record, its validation rules, stores, calculation, views, workflow, and policies.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take, unique_strings
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp, clamp_float, round_to
from acme_data.kit.text import normalize, truncate


class LegacyProfileCheckpointStatus(StrEnum):
    """Where a legacy profile checkpoint is in its life cycle."""

    OPEN = "open"
    IN_REVIEW = "in_review"
    RESOLVED = "resolved"
    REOPENED = "reopened"
    ARCHIVED = "archived"


@dataclass
class LegacyProfileCheckpoint:
    """A legacy profile checkpoint as the profile team keeps it."""

    code: str
    label: str
    pinned: bool
    title: str
    attributes: dict[str, str]
    ends_at: int
    dataset_id: str
    approved: bool
    status: LegacyProfileCheckpointStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case LegacyProfileCheckpointStatus.ARCHIVED:
                return True
        return False

    def can_move_to(self, next_: LegacyProfileCheckpointStatus) -> bool:
        match self.status:
            case LegacyProfileCheckpointStatus.OPEN:
                match next_:
                    case LegacyProfileCheckpointStatus.IN_REVIEW | LegacyProfileCheckpointStatus.ARCHIVED:
                        return True
                return False
            case LegacyProfileCheckpointStatus.IN_REVIEW:
                match next_:
                    case LegacyProfileCheckpointStatus.REOPENED | LegacyProfileCheckpointStatus.ARCHIVED:
                        return True
                return False
            case LegacyProfileCheckpointStatus.RESOLVED:
                return next_ == LegacyProfileCheckpointStatus.REOPENED or next_ == LegacyProfileCheckpointStatus.ARCHIVED
            case LegacyProfileCheckpointStatus.REOPENED:
                return next_ == LegacyProfileCheckpointStatus.ARCHIVED
        return False

    def move_to(self, next_: LegacyProfileCheckpointStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"legacy profile checkpoint {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.ends_at = int(time.time())

    def display_label(self) -> str:
        return f"{self.code}: {self.label}"

    def attribute(self, key: str, fallback: str) -> str:
        found = self.attributes.get(key)
        if found is None:
            return fallback
        if found.strip() == "":
            return fallback
        return found

    def measured_value(self) -> float:
        return float(self.ends_at)

    def copy(self) -> LegacyProfileCheckpoint:
        return LegacyProfileCheckpoint(
            code=self.code,
            label=self.label,
            pinned=self.pinned,
            title=self.title,
            attributes=self.attributes,
            ends_at=self.ends_at,
            dataset_id=self.dataset_id,
            approved=self.approved,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.label)


def new_legacy_profile_checkpoint(code: str, label: str) -> LegacyProfileCheckpoint:
    """Starts a legacy profile checkpoint in status open."""
    return LegacyProfileCheckpoint(
        code=code,
        label=label,
        pinned=False,
        title="",
        attributes={},
        ends_at=0,
        dataset_id="",
        approved=False,
        status=LegacyProfileCheckpointStatus.OPEN,
    )


class LegacyProfileCheckpointRule(Protocol):
    """A rule a legacy profile checkpoint must pass. Check returns its problems, or none."""

    def check(self, item: LegacyProfileCheckpoint) -> list[str]: ...


@dataclass
class LegacyProfileCheckpointCodeLengthRule:
    max_length: int

    def check(self, item: LegacyProfileCheckpoint) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class LegacyProfileCheckpointRequiredLabelRule:
    message: str

    def check(self, item: LegacyProfileCheckpoint) -> list[str]:
        if item.label.strip() == "":
            return [self.message]
        return []


@dataclass
class LegacyProfileCheckpointTitleLengthRule:
    max_length: int

    def check(self, item: LegacyProfileCheckpoint) -> list[str]:
        size = len(item.title)
        if size > self.max_length:
            return [f"title is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class LegacyProfileCheckpointValidator:
    """Runs every rule of a legacy profile checkpoint."""

    rules: list[LegacyProfileCheckpointRule]

    def validate(self, item: LegacyProfileCheckpoint) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: LegacyProfileCheckpoint) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[LegacyProfileCheckpoint]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_legacy_profile_checkpoint_validator() -> LegacyProfileCheckpointValidator:
    return LegacyProfileCheckpointValidator(
        rules=[LegacyProfileCheckpointCodeLengthRule(max_length=64), LegacyProfileCheckpointRequiredLabelRule(message="legacy profile checkpoint needs a value"), LegacyProfileCheckpointTitleLengthRule(max_length=120)],
    )


class LegacyProfileCheckpointStore(Protocol):
    """Keeps legacy profile checkpoints by code."""

    def find(self, code: str) -> LegacyProfileCheckpoint | None: ...

    def save(self, item: LegacyProfileCheckpoint) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[LegacyProfileCheckpoint]: ...


@dataclass
class MemoryLegacyProfileCheckpointStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, LegacyProfileCheckpoint]
    order: list[str]

    def find(self, code: str) -> LegacyProfileCheckpoint | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: LegacyProfileCheckpoint) -> None:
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

    def list(self) -> list[LegacyProfileCheckpoint]:
        out: list[LegacyProfileCheckpoint] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_legacy_profile_checkpoint_store() -> LegacyProfileCheckpointStore:
    return MemoryLegacyProfileCheckpointStore(items={}, order=[])


@dataclass
class CachedLegacyProfileCheckpointStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryLegacyProfileCheckpointStore
    entries: dict[str, LegacyProfileCheckpoint]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> LegacyProfileCheckpoint | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> LegacyProfileCheckpoint | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: LegacyProfileCheckpoint) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[LegacyProfileCheckpoint]:
        return self.inner.list()


def new_cached_legacy_profile_checkpoint_store(
    inner: MemoryLegacyProfileCheckpointStore,
    ttl: int,
    clock: Clock,
) -> LegacyProfileCheckpointStore:
    return CachedLegacyProfileCheckpointStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class LegacyProfileCheckpointQuery:
    """Selects legacy profile checkpoints. Empty fields match all."""

    label: str
    min_ends_at: int
    statuses: list[str]
    limit: int

    def matches(self, item: LegacyProfileCheckpoint) -> bool:
        if self.label != "" and normalize(item.label) != normalize(self.label):
            return False
        if item.ends_at < self.min_ends_at:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[LegacyProfileCheckpoint]) -> list[LegacyProfileCheckpoint]:
        matched: list[LegacyProfileCheckpoint] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_legacy_profile_checkpoints(
    store: LegacyProfileCheckpointStore,
    query: LegacyProfileCheckpointQuery,
) -> list[LegacyProfileCheckpoint]:
    return query.apply(store.list())


class LegacyProfileCheckpointStep(Protocol):
    """One step of the legacy profile checkpoint calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: LegacyProfileCheckpoint, value: float) -> float: ...


@dataclass
class CapLegacyProfileCheckpointAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: LegacyProfileCheckpoint, value: float) -> float:
        return min(value, self.cap)


@dataclass
class RoundingLegacyProfileCheckpointAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: LegacyProfileCheckpoint, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class FlaggedLegacyProfileCheckpointAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: LegacyProfileCheckpoint, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class LabelLegacyProfileCheckpointAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by label"

    def adjust(self, item: LegacyProfileCheckpoint, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class MinimumLegacyProfileCheckpointAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: LegacyProfileCheckpoint, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class LegacyProfileCheckpointEndsAtOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus ends at times {self.weight}"

    def adjust(self, item: LegacyProfileCheckpoint, value: float) -> float:
        return value + float(item.ends_at) * self.weight


@dataclass
class LegacyProfileCheckpointEngine:
    """Runs the legacy profile checkpoint steps in order and keeps a trace of each."""

    steps: list[LegacyProfileCheckpointStep]
    trace: list[str]
    floor: float
    ceiling: float

    def price(self, item: LegacyProfileCheckpoint) -> float:
        current = item.measured_value()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[LegacyProfileCheckpoint]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.price(item)
        return results


def default_legacy_profile_checkpoint_engine(flags: Registry) -> LegacyProfileCheckpointEngine:
    return LegacyProfileCheckpointEngine(
        steps=[CapLegacyProfileCheckpointAdjuster(cap=14733.0), RoundingLegacyProfileCheckpointAdjuster(step=5.0), FlaggedLegacyProfileCheckpointAdjuster(flags=flags, flag="legacy-profile-checkpoint-strict", percent=7.2), LabelLegacyProfileCheckpointAdjuster(factors={"online": 1.34, "south": 0.9, "retail": 0.82}), MinimumLegacyProfileCheckpointAdjuster(minimum=21.7), LegacyProfileCheckpointEndsAtOffsetAdjuster(weight=1.31)],
        trace=[],
        floor=3.3,
        ceiling=98852.9,
    )


@dataclass
class LegacyProfileCheckpointView:
    """How screens and exports show a legacy profile checkpoint."""

    code_text: str
    label_text: str
    pinned: str
    title: str
    ends_at: str
    dataset_id: str
    approved_text: str
    status_label: str


def to_legacy_profile_checkpoint_view(item: LegacyProfileCheckpoint) -> LegacyProfileCheckpointView:
    return LegacyProfileCheckpointView(
        code_text=truncate(item.code, 40),
        label_text=item.label,
        pinned=f"{item.pinned}",
        title=item.title,
        ends_at=str(item.ends_at),
        dataset_id=truncate(item.dataset_id, 120),
        approved_text=f"{item.approved}",
        status_label=f"{item.status}".upper(),
    )


def to_legacy_profile_checkpoint_views(items: list[LegacyProfileCheckpoint]) -> list[LegacyProfileCheckpointView]:
    views: list[LegacyProfileCheckpointView] = []
    for item in items:
        views.append(to_legacy_profile_checkpoint_view(item))
    return views


def sum_legacy_profile_checkpoint_view(view: LegacyProfileCheckpointView) -> float:
    parsed_ends_at = int(view.ends_at)
    return float(parsed_ends_at)


@dataclass
class LegacyProfileCheckpointManager:
    """Moves legacy profile checkpoints through their life cycle and keeps a journal of what it did."""

    store: LegacyProfileCheckpointStore
    validator: LegacyProfileCheckpointValidator
    clock: Clock
    journal: list[str]
    engine: LegacyProfileCheckpointEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def open(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"legacy profile checkpoint {code} not found")
        self.validator.require_valid(item)
        item.move_to(LegacyProfileCheckpointStatus.IN_REVIEW)
        self.store.save(item)
        self._note(f"{code} is in review")

    def complete(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"legacy profile checkpoint {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(LegacyProfileCheckpointStatus.ARCHIVED)
        self.store.save(item)
        self._note(f"{code} is archived: {reason}")

    def quote(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"legacy profile checkpoint {code} not found")
        result = self.engine.price(item)
        self._note(f"{code} evaluated at {result}")
        return result

    def scan(self, cutoff: int) -> int:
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


def new_legacy_profile_checkpoint_manager(
    store: LegacyProfileCheckpointStore,
    clock: Clock,
    flags: Registry,
) -> LegacyProfileCheckpointManager:
    return LegacyProfileCheckpointManager(
        store=store,
        validator=default_legacy_profile_checkpoint_validator(),
        clock=clock,
        journal=[],
        engine=default_legacy_profile_checkpoint_engine(flags),
    )


def legacy_profile_checkpoint_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 99)) * 0.71
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def merge_legacy_profile_checkpoint_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)

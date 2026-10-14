"""Default classification checkpoints: the record, its validation rules, stores, calculation, views, workflow,
policies, and what it derives from other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.catalogops.glossary_term.term_notice.glossary_term_override import (
    classify_glossary_term_override,
)
from acme_data.domains.catalogops.glossary_term.term_notice.legacy_glossary_term_notice import (
    LegacyGlossaryTermNotice,
)
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take, unique_strings
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import round_to
from acme_data.kit.text import normalize, truncate


class DefaultClassificationCheckpointStatus(StrEnum):
    """Where a default classification checkpoint is in its life cycle."""

    DRAFT = "draft"
    PENDING = "pending"
    ACTIVE = "active"
    SUSPENDED = "suspended"
    CLOSED = "closed"


@dataclass
class DefaultClassificationCheckpoint:
    """The record of a default classification checkpoint and its current status."""

    code: str
    name: str
    maximum: float
    archived: bool
    ceiling: float
    country: str
    status: DefaultClassificationCheckpointStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case DefaultClassificationCheckpointStatus.CLOSED:
                return True
        return False

    def can_move_to(self, next_: DefaultClassificationCheckpointStatus) -> bool:
        match self.status:
            case DefaultClassificationCheckpointStatus.DRAFT:
                return next_ == DefaultClassificationCheckpointStatus.ACTIVE
            case DefaultClassificationCheckpointStatus.PENDING:
                match next_:
                    case DefaultClassificationCheckpointStatus.CLOSED:
                        return True
                return False
            case DefaultClassificationCheckpointStatus.ACTIVE:
                return next_ == DefaultClassificationCheckpointStatus.CLOSED
            case DefaultClassificationCheckpointStatus.SUSPENDED:
                return next_ == DefaultClassificationCheckpointStatus.CLOSED
        return False

    def move_to(self, next_: DefaultClassificationCheckpointStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"default classification checkpoint {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code} / {self.name}"

    def net_total(self) -> float:
        return round(self.maximum - self.ceiling, 2)

    def copy(self) -> DefaultClassificationCheckpoint:
        return DefaultClassificationCheckpoint(
            code=self.code,
            name=self.name,
            maximum=self.maximum,
            archived=self.archived,
            ceiling=self.ceiling,
            country=self.country,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.country)


def new_default_classification_checkpoint(code: str, name: str) -> DefaultClassificationCheckpoint:
    """Starts a default classification checkpoint in status draft."""
    return DefaultClassificationCheckpoint(
        code=code,
        name=name,
        maximum=0.0,
        archived=False,
        ceiling=0.0,
        country="",
        status=DefaultClassificationCheckpointStatus.DRAFT,
    )


class DefaultClassificationCheckpointRule(Protocol):
    """A rule a default classification checkpoint must pass. Check returns its problems, or none."""

    def check(self, item: DefaultClassificationCheckpoint) -> list[str]: ...


@dataclass
class DefaultClassificationCheckpointMaximumRangeRule:
    min: float
    max: float

    def check(self, item: DefaultClassificationCheckpoint) -> list[str]:
        value = item.maximum
        if value < self.min or value > self.max:
            return [f"maximum {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class DefaultClassificationCheckpointRequiredNameRule:
    message: str

    def check(self, item: DefaultClassificationCheckpoint) -> list[str]:
        if item.name.strip() == "":
            return [self.message]
        return []


@dataclass
class DefaultClassificationCheckpointCodeLengthRule:
    max_length: int

    def check(self, item: DefaultClassificationCheckpoint) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class DefaultClassificationCheckpointAllowedNameRule:
    allowed: list[str]

    def check(self, item: DefaultClassificationCheckpoint) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.name) in self.allowed:
            return [f"name {item.name} is below minimum"]
        return []


@dataclass
class DefaultClassificationCheckpointNameLengthRule:
    max_length: int

    def check(self, item: DefaultClassificationCheckpoint) -> list[str]:
        size = len(item.name)
        if size > self.max_length:
            return [f"name is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class DefaultClassificationCheckpointValidator:
    """Runs every rule of a default classification checkpoint."""

    rules: list[DefaultClassificationCheckpointRule]

    def validate(self, item: DefaultClassificationCheckpoint) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: DefaultClassificationCheckpoint) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[DefaultClassificationCheckpoint]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_default_classification_checkpoint_validator() -> DefaultClassificationCheckpointValidator:
    return DefaultClassificationCheckpointValidator(
        rules=[DefaultClassificationCheckpointMaximumRangeRule(min=6.2, max=4638.0), DefaultClassificationCheckpointRequiredNameRule(message="default classification checkpoint needs an entry"), DefaultClassificationCheckpointCodeLengthRule(max_length=64), DefaultClassificationCheckpointAllowedNameRule(allowed=["primary"]), DefaultClassificationCheckpointNameLengthRule(max_length=3600)],
    )


class DefaultClassificationCheckpointStore(Protocol):
    """Keeps default classification checkpoints by code."""

    def find(self, code: str) -> DefaultClassificationCheckpoint | None: ...

    def save(self, item: DefaultClassificationCheckpoint) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[DefaultClassificationCheckpoint]: ...


@dataclass
class MemoryDefaultClassificationCheckpointStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, DefaultClassificationCheckpoint]
    order: list[str]

    def find(self, code: str) -> DefaultClassificationCheckpoint | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: DefaultClassificationCheckpoint) -> None:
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

    def list(self) -> list[DefaultClassificationCheckpoint]:
        out: list[DefaultClassificationCheckpoint] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_default_classification_checkpoint_store() -> DefaultClassificationCheckpointStore:
    return MemoryDefaultClassificationCheckpointStore(items={}, order=[])


@dataclass
class CachedDefaultClassificationCheckpointStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryDefaultClassificationCheckpointStore
    entries: dict[str, DefaultClassificationCheckpoint]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> DefaultClassificationCheckpoint | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> DefaultClassificationCheckpoint | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: DefaultClassificationCheckpoint) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[DefaultClassificationCheckpoint]:
        return self.inner.list()


def new_cached_default_classification_checkpoint_store(
    inner: MemoryDefaultClassificationCheckpointStore,
    ttl: int,
    clock: Clock,
) -> DefaultClassificationCheckpointStore:
    return CachedDefaultClassificationCheckpointStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class DefaultClassificationCheckpointQuery:
    """Selects default classification checkpoints. Empty fields match all."""

    country: str
    min_maximum: float
    statuses: list[str]
    limit: int

    def matches(self, item: DefaultClassificationCheckpoint) -> bool:
        if self.country != "" and normalize(item.country) != normalize(self.country):
            return False
        if item.maximum < self.min_maximum:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[DefaultClassificationCheckpoint]) -> list[DefaultClassificationCheckpoint]:
        matched: list[DefaultClassificationCheckpoint] = filter_items(
            items,
            lambda candidate: self.matches(candidate),
        )
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_default_classification_checkpoints(
    store: DefaultClassificationCheckpointStore,
    query: DefaultClassificationCheckpointQuery,
) -> list[DefaultClassificationCheckpoint]:
    return query.apply(store.list())


class DefaultClassificationCheckpointStep(Protocol):
    """One step of the default classification checkpoint calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: DefaultClassificationCheckpoint, value: float) -> float: ...


@dataclass
class FlaggedDefaultClassificationCheckpointAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: DefaultClassificationCheckpoint, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class RoundingDefaultClassificationCheckpointAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: DefaultClassificationCheckpoint, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class DefaultClassificationCheckpointCeilingOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus ceiling times {self.weight}"

    def adjust(self, item: DefaultClassificationCheckpoint, value: float) -> float:
        return value + item.ceiling * self.weight


@dataclass
class DefaultClassificationCheckpointEngine:
    """Runs the default classification checkpoint steps in order and keeps a trace of each."""

    steps: list[DefaultClassificationCheckpointStep]
    trace: list[str]
    floor: float
    ceiling: float

    def compute(self, item: DefaultClassificationCheckpoint) -> float:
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

    def evaluate_all(self, items: list[DefaultClassificationCheckpoint]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.compute(item)
        return results


def default_default_classification_checkpoint_engine(flags: Registry) -> DefaultClassificationCheckpointEngine:
    return DefaultClassificationCheckpointEngine(
        steps=[FlaggedDefaultClassificationCheckpointAdjuster(flags=flags, flag="default-classification-checkpoint-strict", percent=2.7), RoundingDefaultClassificationCheckpointAdjuster(step=0.25), DefaultClassificationCheckpointCeilingOffsetAdjuster(weight=1.09)],
        trace=[],
        floor=0.3,
        ceiling=5286.9,
    )


@dataclass
class DefaultClassificationCheckpointView:
    """How screens and exports show a default classification checkpoint."""

    code: str
    name: str
    maximum_text: str
    archived: str
    ceiling: str
    country_text: str
    status_label: str


def to_default_classification_checkpoint_view(
    item: DefaultClassificationCheckpoint,
) -> DefaultClassificationCheckpointView:
    return DefaultClassificationCheckpointView(
        code=truncate(item.code, 64),
        name=item.name,
        maximum_text=format(item.maximum, ".2f"),
        archived=f"{item.archived}",
        ceiling=format(item.ceiling, ".2f"),
        country_text=item.country,
        status_label=f"{item.status}".upper(),
    )


def to_default_classification_checkpoint_views(
    items: list[DefaultClassificationCheckpoint],
) -> list[DefaultClassificationCheckpointView]:
    views: list[DefaultClassificationCheckpointView] = []
    for item in items:
        views.append(to_default_classification_checkpoint_view(item))
    return views


def sum_default_classification_checkpoint_view(view: DefaultClassificationCheckpointView) -> float:
    parsed_maximum = float(view.maximum_text)
    parsed_ceiling = float(view.ceiling)
    return parsed_maximum + parsed_ceiling


@dataclass
class DefaultClassificationCheckpointCoordinator:
    """Moves default classification checkpoints through their life cycle and keeps a journal of what it did."""

    store: DefaultClassificationCheckpointStore
    validator: DefaultClassificationCheckpointValidator
    clock: Clock
    journal: list[str]
    engine: DefaultClassificationCheckpointEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def submit(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"default classification checkpoint {code} not found")
        self.validator.require_valid(item)
        item.move_to(DefaultClassificationCheckpointStatus.PENDING)
        self.store.save(item)
        self._note(f"{code} is pending")

    def settle(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"default classification checkpoint {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(DefaultClassificationCheckpointStatus.CLOSED)
        self.store.save(item)
        self._note(f"{code} is closed: {reason}")

    def quote(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"default classification checkpoint {code} not found")
        result = self.engine.compute(item)
        self._note(f"{code} evaluated at {result}")
        return result

    def audit(self, cutoff: int) -> int:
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


def new_default_classification_checkpoint_coordinator(
    store: DefaultClassificationCheckpointStore,
    clock: Clock,
    flags: Registry,
) -> DefaultClassificationCheckpointCoordinator:
    return DefaultClassificationCheckpointCoordinator(
        store=store,
        validator=default_default_classification_checkpoint_validator(),
        clock=clock,
        journal=[],
        engine=default_default_classification_checkpoint_engine(flags),
    )


def default_classification_checkpoint_bucket(value: float) -> str:
    lower = round_to(value - 50.0, 100.0)
    return f"{lower}-{lower + 100.0}"


def merge_default_classification_checkpoint_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def summarize_legacy_glossary_term_notices_for_checkpoint(
    items: list[LegacyGlossaryTermNotice],
) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.weighted_volume()
    return totals


def derive_default_classification_checkpoints_from_notice(
    items: list[LegacyGlossaryTermNotice],
) -> list[DefaultClassificationCheckpoint]:
    out: list[DefaultClassificationCheckpoint] = []
    for item in items:
        derived = new_default_classification_checkpoint(item.code + "-draft", item.label())
        out.append(derived)
    return out


def match_default_classification_checkpoint(item: DefaultClassificationCheckpoint) -> str:
    return classify_glossary_term_override(item.net_total())

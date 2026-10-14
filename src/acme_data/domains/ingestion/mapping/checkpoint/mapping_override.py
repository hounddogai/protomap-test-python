"""Mapping overrides: the record, its validation rules, stores, calculation, workflow, policies, and what it derives
from other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.ingestion.throttle.template.throttle_checkpoint import ThrottleCheckpoint
from acme_data.domains.ingestion.throttle.template.throttle_template import normalize_throttle_template_code
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp
from acme_data.kit.text import normalize


class MappingOverrideStatus(StrEnum):
    """Where a mapping override is in its life cycle."""

    PROPOSED = "proposed"
    APPROVED = "approved"
    REJECTED = "rejected"
    WITHDRAWN = "withdrawn"


@dataclass
class MappingOverride:
    """One mapping override, with what the planners need to act on it."""

    code: str
    name: str
    summary: str
    minimum: float
    sequence: int
    title: str
    margin: float
    tags: list[str]
    category: str
    model_id: str
    status: MappingOverrideStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case MappingOverrideStatus.WITHDRAWN:
                return True
        return False

    def can_move_to(self, next_: MappingOverrideStatus) -> bool:
        match self.status:
            case MappingOverrideStatus.PROPOSED:
                return next_ == MappingOverrideStatus.REJECTED or next_ == MappingOverrideStatus.WITHDRAWN
            case MappingOverrideStatus.APPROVED:
                return next_ == MappingOverrideStatus.REJECTED or next_ == MappingOverrideStatus.WITHDRAWN
            case MappingOverrideStatus.REJECTED:
                match next_:
                    case MappingOverrideStatus.WITHDRAWN:
                        return True
                return False
        return False

    def move_to(self, next_: MappingOverrideStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"mapping override {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code}: {self.name}"

    def has_tag(self, tag: str) -> bool:
        for candidate in self.tags:
            if normalize(candidate) == normalize(tag):
                return True
        return False

    def adjusted_volume(self) -> float:
        return round(self.minimum + self.margin, 2)

    def copy(self) -> MappingOverride:
        return MappingOverride(
            code=self.code,
            name=self.name,
            summary=self.summary,
            minimum=self.minimum,
            sequence=self.sequence,
            title=self.title,
            margin=self.margin,
            tags=self.tags,
            category=self.category,
            model_id=self.model_id,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.category)


def new_mapping_override(code: str, name: str) -> MappingOverride:
    """Starts a mapping override in status proposed."""
    return MappingOverride(
        code=code,
        name=name,
        summary="",
        minimum=0.0,
        sequence=0,
        title="",
        margin=0.0,
        tags=[],
        category="",
        model_id="",
        status=MappingOverrideStatus.PROPOSED,
    )


class MappingOverrideRule(Protocol):
    """A rule a mapping override must pass. Check returns its problems, or none."""

    def check(self, item: MappingOverride) -> list[str]: ...


@dataclass
class MappingOverrideMinimumRangeRule:
    min: float
    max: float

    def check(self, item: MappingOverride) -> list[str]:
        value = item.minimum
        if value < self.min or value > self.max:
            return [f"minimum {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class MappingOverrideRequiredSummaryRule:
    message: str

    def check(self, item: MappingOverride) -> list[str]:
        if item.summary.strip() == "":
            return [self.message]
        return []


@dataclass
class MappingOverrideRequiredCodeRule:
    message: str

    def check(self, item: MappingOverride) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class MappingOverrideRequiredNameRule:
    message: str

    def check(self, item: MappingOverride) -> list[str]:
        if item.name.strip() == "":
            return [self.message]
        return []


@dataclass
class MappingOverrideMarginRangeRule:
    min: float
    max: float

    def check(self, item: MappingOverride) -> list[str]:
        value = item.margin
        if value < self.min or value > self.max:
            return [f"margin {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class MappingOverrideTitleLengthRule:
    max_length: int

    def check(self, item: MappingOverride) -> list[str]:
        size = len(item.title)
        if size > self.max_length:
            return [f"title is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class MappingOverrideValidator:
    """Runs every rule of a mapping override."""

    rules: list[MappingOverrideRule]

    def validate(self, item: MappingOverride) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: MappingOverride) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[MappingOverride]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_mapping_override_validator() -> MappingOverrideValidator:
    return MappingOverrideValidator(
        rules=[MappingOverrideMinimumRangeRule(min=1.0, max=2833.9), MappingOverrideRequiredSummaryRule(message="mapping override needs this field"), MappingOverrideRequiredCodeRule(message="mapping override needs an entry"), MappingOverrideRequiredNameRule(message="mapping override needs a value"), MappingOverrideMarginRangeRule(min=1.6, max=3274.1), MappingOverrideTitleLengthRule(max_length=3600)],
    )


class MappingOverrideStore(Protocol):
    """Keeps mapping overrides by code."""

    def find(self, code: str) -> MappingOverride | None: ...

    def save(self, item: MappingOverride) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[MappingOverride]: ...


@dataclass
class MemoryMappingOverrideStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, MappingOverride]
    order: list[str]

    def find(self, code: str) -> MappingOverride | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: MappingOverride) -> None:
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

    def list(self) -> list[MappingOverride]:
        out: list[MappingOverride] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_mapping_override_store() -> MappingOverrideStore:
    return MemoryMappingOverrideStore(items={}, order=[])


@dataclass
class CachedMappingOverrideStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryMappingOverrideStore
    entries: dict[str, MappingOverride]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> MappingOverride | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> MappingOverride | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: MappingOverride) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[MappingOverride]:
        return self.inner.list()


def new_cached_mapping_override_store(
    inner: MemoryMappingOverrideStore,
    ttl: int,
    clock: Clock,
) -> MappingOverrideStore:
    return CachedMappingOverrideStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class MappingOverrideQuery:
    """Selects mapping overrides. Empty fields match all."""

    category: str
    min_minimum: float
    statuses: list[str]
    limit: int

    def matches(self, item: MappingOverride) -> bool:
        if self.category != "" and normalize(item.category) != normalize(self.category):
            return False
        if item.minimum < self.min_minimum:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[MappingOverride]) -> list[MappingOverride]:
        matched: list[MappingOverride] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_mapping_overrides(store: MappingOverrideStore, query: MappingOverrideQuery) -> list[MappingOverride]:
    return query.apply(store.list())


class MappingOverrideAdjuster(Protocol):
    """One step of the mapping override calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: MappingOverride, value: float) -> float: ...


@dataclass
class FlaggedMappingOverrideAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: MappingOverride, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class TieredMappingOverrideAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: MappingOverride, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class CategoryMappingOverrideAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by category"

    def adjust(self, item: MappingOverride, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class MappingOverrideEngine:
    """Runs the mapping override steps in order and keeps a trace of each."""

    steps: list[MappingOverrideAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def run(self, item: MappingOverride) -> float:
        current = item.adjusted_volume()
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

    def evaluate_all(self, items: list[MappingOverride]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.run(item)
        return results


def default_mapping_override_engine(flags: Registry) -> MappingOverrideEngine:
    return MappingOverrideEngine(
        steps=[FlaggedMappingOverrideAdjuster(flags=flags, flag="mapping-override-batched", percent=-4.9), TieredMappingOverrideAdjuster(bounds=[890.0, 5033.0], rates=[0.85, 1.12]), CategoryMappingOverrideAdjuster(factors={"west": 1.36, "east": 1.23})],
        trace=[],
        floor=1.7,
        ceiling=28779.1,
    )


@dataclass
class MappingOverrideManager:
    """Moves mapping overrides through their life cycle and keeps a journal of what it did."""

    store: MappingOverrideStore
    validator: MappingOverrideValidator
    clock: Clock
    journal: list[str]
    engine: MappingOverrideEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def open(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"mapping override {code} not found")
        self.validator.require_valid(item)
        item.move_to(MappingOverrideStatus.APPROVED)
        self.store.save(item)
        self._note(f"{code} is approved")

    def settle(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"mapping override {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(MappingOverrideStatus.WITHDRAWN)
        self.store.save(item)
        self._note(f"{code} is withdrawn: {reason}")

    def evaluate(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"mapping override {code} not found")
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


def new_mapping_override_manager(
    store: MappingOverrideStore,
    clock: Clock,
    flags: Registry,
) -> MappingOverrideManager:
    return MappingOverrideManager(
        store=store,
        validator=default_mapping_override_validator(),
        clock=clock,
        journal=[],
        engine=default_mapping_override_engine(flags),
    )


def mapping_override_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 10)) * 2.77
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def classify_mapping_override(score: float) -> str:
    """Names the band a mapping override score falls in."""
    if score < 10.8:
        return "medium"
    if score < 29.0:
        return "low"
    if score < 48.2:
        return "minimal"
    if score < 94.5:
        return "ok"
    return "high"


def summarize_throttle_checkpoints_for_override(items: list[ThrottleCheckpoint]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.adjusted_exposure()
    return totals


def derive_mapping_overrides_from_checkpoint(items: list[ThrottleCheckpoint]) -> list[MappingOverride]:
    out: list[MappingOverride] = []
    for item in items:
        derived = new_mapping_override(item.code + "-next", item.label())
        out.append(derived)
    return out


def reconcile_mapping_override(item: MappingOverride) -> str:
    return normalize_throttle_template_code(item.code)

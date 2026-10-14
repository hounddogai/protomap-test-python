"""Default glossary term groups: the record, its validation rules, stores, calculation, views, workflow, policies, and
what it derives from other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.catalogops.tag_policy.adaptive_policy_mapping.rolling_tag_policy_mapping import (
    rolling_tag_policy_mapping_bucket,
)
from acme_data.domains.catalogops.tag_policy.adaptive_policy_mapping.seasonal_tag_policy_tier import (
    SeasonalTagPolicyTier,
)
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take, unique_strings
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp, round_to
from acme_data.kit.text import normalize, truncate


class DefaultGlossaryTermGroupStatus(StrEnum):
    """Where a default glossary term group is in its life cycle."""

    PROPOSED = "proposed"
    APPROVED = "approved"
    REJECTED = "rejected"
    WITHDRAWN = "withdrawn"


@dataclass
class DefaultGlossaryTermGroup:
    """One default glossary term group, with what the planners need to act on it."""

    code: str
    label: str
    title: str
    column: str
    sequence: int
    minimum: float
    status: DefaultGlossaryTermGroupStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case DefaultGlossaryTermGroupStatus.WITHDRAWN:
                return True
        return False

    def can_move_to(self, next_: DefaultGlossaryTermGroupStatus) -> bool:
        match self.status:
            case DefaultGlossaryTermGroupStatus.PROPOSED:
                return next_ == DefaultGlossaryTermGroupStatus.REJECTED
            case DefaultGlossaryTermGroupStatus.APPROVED:
                return next_ == DefaultGlossaryTermGroupStatus.REJECTED
            case DefaultGlossaryTermGroupStatus.REJECTED:
                match next_:
                    case DefaultGlossaryTermGroupStatus.WITHDRAWN:
                        return True
                return False
        return False

    def move_to(self, next_: DefaultGlossaryTermGroupStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"default glossary term group {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{self.code}: {self.label}"

    def weighted_total(self) -> float:
        return round(self.minimum * float(self.sequence), 2)

    def copy(self) -> DefaultGlossaryTermGroup:
        return DefaultGlossaryTermGroup(
            code=self.code,
            label=self.label,
            title=self.title,
            column=self.column,
            sequence=self.sequence,
            minimum=self.minimum,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.label)


def new_default_glossary_term_group(code: str, label: str) -> DefaultGlossaryTermGroup:
    """Starts a default glossary term group in status proposed."""
    return DefaultGlossaryTermGroup(
        code=code,
        label=label,
        title="",
        column="",
        sequence=0,
        minimum=0.0,
        status=DefaultGlossaryTermGroupStatus.PROPOSED,
    )


class DefaultGlossaryTermGroupRule(Protocol):
    """A rule a default glossary term group must pass. Check returns its problems, or none."""

    def check(self, item: DefaultGlossaryTermGroup) -> list[str]: ...


@dataclass
class DefaultGlossaryTermGroupAllowedLabelRule:
    allowed: list[str]

    def check(self, item: DefaultGlossaryTermGroup) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.label) in self.allowed:
            return [f"label {item.label} is duplicated"]
        return []


@dataclass
class DefaultGlossaryTermGroupRequiredCodeRule:
    message: str

    def check(self, item: DefaultGlossaryTermGroup) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class DefaultGlossaryTermGroupSequenceRangeRule:
    min: int
    max: int

    def check(self, item: DefaultGlossaryTermGroup) -> list[str]:
        value = item.sequence
        if value < self.min or value > self.max:
            return [f"sequence {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class DefaultGlossaryTermGroupLabelLengthRule:
    max_length: int

    def check(self, item: DefaultGlossaryTermGroup) -> list[str]:
        size = len(item.label)
        if size > self.max_length:
            return [f"label is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class DefaultGlossaryTermGroupValidator:
    """Runs every rule of a default glossary term group."""

    rules: list[DefaultGlossaryTermGroupRule]

    def validate(self, item: DefaultGlossaryTermGroup) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: DefaultGlossaryTermGroup) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[DefaultGlossaryTermGroup]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_default_glossary_term_group_validator() -> DefaultGlossaryTermGroupValidator:
    return DefaultGlossaryTermGroupValidator(
        rules=[DefaultGlossaryTermGroupAllowedLabelRule(allowed=["fallback"]), DefaultGlossaryTermGroupRequiredCodeRule(message="default glossary term group needs a value"), DefaultGlossaryTermGroupSequenceRangeRule(min=64, max=80), DefaultGlossaryTermGroupLabelLengthRule(max_length=16)],
    )


class DefaultGlossaryTermGroupStore(Protocol):
    """Keeps default glossary term groups by code."""

    def find(self, code: str) -> DefaultGlossaryTermGroup | None: ...

    def save(self, item: DefaultGlossaryTermGroup) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[DefaultGlossaryTermGroup]: ...


@dataclass
class MemoryDefaultGlossaryTermGroupStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, DefaultGlossaryTermGroup]
    order: list[str]

    def find(self, code: str) -> DefaultGlossaryTermGroup | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: DefaultGlossaryTermGroup) -> None:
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

    def list(self) -> list[DefaultGlossaryTermGroup]:
        out: list[DefaultGlossaryTermGroup] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_default_glossary_term_group_store() -> DefaultGlossaryTermGroupStore:
    return MemoryDefaultGlossaryTermGroupStore(items={}, order=[])


@dataclass
class CachedDefaultGlossaryTermGroupStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryDefaultGlossaryTermGroupStore
    entries: dict[str, DefaultGlossaryTermGroup]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> DefaultGlossaryTermGroup | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> DefaultGlossaryTermGroup | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: DefaultGlossaryTermGroup) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[DefaultGlossaryTermGroup]:
        return self.inner.list()


def new_cached_default_glossary_term_group_store(
    inner: MemoryDefaultGlossaryTermGroupStore,
    ttl: int,
    clock: Clock,
) -> DefaultGlossaryTermGroupStore:
    return CachedDefaultGlossaryTermGroupStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class DefaultGlossaryTermGroupQuery:
    """Selects default glossary term groups. Empty fields match all."""

    label: str
    min_sequence: int
    statuses: list[str]
    limit: int

    def matches(self, item: DefaultGlossaryTermGroup) -> bool:
        if self.label != "" and normalize(item.label) != normalize(self.label):
            return False
        if item.sequence < self.min_sequence:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[DefaultGlossaryTermGroup]) -> list[DefaultGlossaryTermGroup]:
        matched: list[DefaultGlossaryTermGroup] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_default_glossary_term_groups(
    store: DefaultGlossaryTermGroupStore,
    query: DefaultGlossaryTermGroupQuery,
) -> list[DefaultGlossaryTermGroup]:
    return query.apply(store.list())


class DefaultGlossaryTermGroupFactor(Protocol):
    """One step of the default glossary term group calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: DefaultGlossaryTermGroup, value: float) -> float: ...


@dataclass
class FlaggedDefaultGlossaryTermGroupAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: DefaultGlossaryTermGroup, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class CapDefaultGlossaryTermGroupAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: DefaultGlossaryTermGroup, value: float) -> float:
        return min(value, self.cap)


@dataclass
class RoundingDefaultGlossaryTermGroupAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: DefaultGlossaryTermGroup, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class MinimumDefaultGlossaryTermGroupAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: DefaultGlossaryTermGroup, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class LabelDefaultGlossaryTermGroupAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by label"

    def adjust(self, item: DefaultGlossaryTermGroup, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class DefaultGlossaryTermGroupSequenceOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus sequence times {self.weight}"

    def adjust(self, item: DefaultGlossaryTermGroup, value: float) -> float:
        return value + float(item.sequence) * self.weight


@dataclass
class DefaultGlossaryTermGroupEngine:
    """Runs the default glossary term group steps in order and keeps a trace of each."""

    steps: list[DefaultGlossaryTermGroupFactor]
    trace: list[str]
    floor: float
    ceiling: float

    def price(self, item: DefaultGlossaryTermGroup) -> float:
        current = item.weighted_total()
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

    def evaluate_all(self, items: list[DefaultGlossaryTermGroup]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.price(item)
        return results


def default_default_glossary_term_group_engine(flags: Registry) -> DefaultGlossaryTermGroupEngine:
    return DefaultGlossaryTermGroupEngine(
        steps=[FlaggedDefaultGlossaryTermGroupAdjuster(flags=flags, flag="default-glossary-term-group-pending", percent=-3.7), CapDefaultGlossaryTermGroupAdjuster(cap=27083.0), RoundingDefaultGlossaryTermGroupAdjuster(step=5.0), MinimumDefaultGlossaryTermGroupAdjuster(minimum=27.6), LabelDefaultGlossaryTermGroupAdjuster(factors={"north": 0.79}), DefaultGlossaryTermGroupSequenceOffsetAdjuster(weight=1.96)],
        trace=[],
        floor=0.3,
        ceiling=74863.1,
    )


@dataclass
class DefaultGlossaryTermGroupView:
    """How screens and exports show a default glossary term group."""

    code: str
    label: str
    title: str
    column: str
    sequence: str
    minimum: str
    status_label: str


def to_default_glossary_term_group_view(item: DefaultGlossaryTermGroup) -> DefaultGlossaryTermGroupView:
    return DefaultGlossaryTermGroupView(
        code=item.code,
        label=truncate(item.label, 120),
        title=item.title,
        column=item.column,
        sequence=str(item.sequence),
        minimum=format(item.minimum, ".2f"),
        status_label=f"{item.status}".upper(),
    )


def to_default_glossary_term_group_views(
    items: list[DefaultGlossaryTermGroup],
) -> list[DefaultGlossaryTermGroupView]:
    views: list[DefaultGlossaryTermGroupView] = []
    for item in items:
        views.append(to_default_glossary_term_group_view(item))
    return views


def sum_default_glossary_term_group_view(view: DefaultGlossaryTermGroupView) -> float:
    parsed_sequence = int(view.sequence)
    parsed_minimum = float(view.minimum)
    return float(parsed_sequence) + parsed_minimum


@dataclass
class DefaultGlossaryTermGroupService:
    """Moves default glossary term groups through their life cycle and keeps a journal of what it did."""

    store: DefaultGlossaryTermGroupStore
    validator: DefaultGlossaryTermGroupValidator
    clock: Clock
    journal: list[str]
    engine: DefaultGlossaryTermGroupEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def open(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"default glossary term group {code} not found")
        self.validator.require_valid(item)
        item.move_to(DefaultGlossaryTermGroupStatus.APPROVED)
        self.store.save(item)
        self._note(f"{code} is approved")

    def complete(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"default glossary term group {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(DefaultGlossaryTermGroupStatus.WITHDRAWN)
        self.store.save(item)
        self._note(f"{code} is withdrawn: {reason}")

    def evaluate(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"default glossary term group {code} not found")
        result = self.engine.price(item)
        self._note(f"{code} evaluated at {result}")
        return result

    def sweep(self, cutoff: int) -> int:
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


def new_default_glossary_term_group_service(
    store: DefaultGlossaryTermGroupStore,
    clock: Clock,
    flags: Registry,
) -> DefaultGlossaryTermGroupService:
    return DefaultGlossaryTermGroupService(
        store=store,
        validator=default_default_glossary_term_group_validator(),
        clock=clock,
        journal=[],
        engine=default_default_glossary_term_group_engine(flags),
    )


def merge_default_glossary_term_group_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def classify_default_glossary_term_group(score: float) -> str:
    """Names the band a default glossary term group score falls in."""
    if score < 71.6:
        return "high"
    if score < 91.9:
        return "elevated"
    return "ok"


def default_glossary_term_group_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 5)) * 2.27
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def summarize_seasonal_tag_policy_tiers_for_group(items: list[SeasonalTagPolicyTier]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.effective_load()
    return totals


def derive_default_glossary_term_groups_from_tier(
    items: list[SeasonalTagPolicyTier],
) -> list[DefaultGlossaryTermGroup]:
    out: list[DefaultGlossaryTermGroup] = []
    for item in items:
        derived = new_default_glossary_term_group(item.code + "-plan", item.label())
        out.append(derived)
    return out


def derive_default_glossary_term_group(item: DefaultGlossaryTermGroup) -> str:
    return rolling_tag_policy_mapping_bucket(item.weighted_total())

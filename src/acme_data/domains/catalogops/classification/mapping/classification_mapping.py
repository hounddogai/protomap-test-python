"""Classification mappings: the record, its validation rules, stores, calculation, views, workflow, policies, and what
it derives from other records.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.catalogops.glossary_term.term_cycle.lenient_glossary_term_ledger import (
    LenientGlossaryTermLedger,
    lenient_glossary_term_ledger_weight,
)
from acme_data.domains.catalogops.tag_policy.policy_tier.global_tag_policy_tier import global_tag_policy_tier_weight
from acme_data.domains.catalogops.tag_policy.policy_tier.tag_policy_assignment import TagPolicyAssignment
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take, unique_strings
from acme_data.kit.numbers import clamp_float, round_to
from acme_data.kit.text import normalize, truncate


class ClassificationMappingStatus(StrEnum):
    """Where a classification mapping is in its life cycle."""

    PROPOSED = "proposed"
    APPROVED = "approved"
    REJECTED = "rejected"
    WITHDRAWN = "withdrawn"


@dataclass
class ClassificationMapping:
    """One classification mapping, with what the planners need to act on it."""

    code: str
    name: str
    window_days: int
    rate: float
    expires_at: int
    starts_at: int
    freshness_hours: int
    watermark: int
    status: ClassificationMappingStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ClassificationMappingStatus.WITHDRAWN:
                return True
        return False

    def can_move_to(self, next_: ClassificationMappingStatus) -> bool:
        match self.status:
            case ClassificationMappingStatus.PROPOSED:
                match next_:
                    case ClassificationMappingStatus.WITHDRAWN:
                        return True
                return False
            case ClassificationMappingStatus.APPROVED:
                return next_ == ClassificationMappingStatus.REJECTED or next_ == ClassificationMappingStatus.WITHDRAWN
            case ClassificationMappingStatus.REJECTED:
                match next_:
                    case ClassificationMappingStatus.WITHDRAWN:
                        return True
                return False
        return False

    def move_to(self, next_: ClassificationMappingStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"classification mapping {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.expires_at = int(time.time())

    def label(self) -> str:
        return f"{self.code} [{self.name}]"

    def effective_volume(self) -> float:
        return round(self.rate * float(self.window_days), 2)

    def copy(self) -> ClassificationMapping:
        return ClassificationMapping(
            code=self.code,
            name=self.name,
            window_days=self.window_days,
            rate=self.rate,
            expires_at=self.expires_at,
            starts_at=self.starts_at,
            freshness_hours=self.freshness_hours,
            watermark=self.watermark,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.name)


def new_classification_mapping(code: str, name: str) -> ClassificationMapping:
    """Starts a classification mapping in status proposed."""
    return ClassificationMapping(
        code=code,
        name=name,
        window_days=0,
        rate=0.0,
        expires_at=0,
        starts_at=0,
        freshness_hours=0,
        watermark=0,
        status=ClassificationMappingStatus.PROPOSED,
    )


class ClassificationMappingRule(Protocol):
    """A rule a classification mapping must pass. Check returns its problems, or none."""

    def check(self, item: ClassificationMapping) -> list[str]: ...


@dataclass
class ClassificationMappingRequiredCodeRule:
    message: str

    def check(self, item: ClassificationMapping) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class ClassificationMappingNameLengthRule:
    max_length: int

    def check(self, item: ClassificationMapping) -> list[str]:
        size = len(item.name)
        if size > self.max_length:
            return [f"name is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ClassificationMappingAllowedCodeRule:
    allowed: list[str]

    def check(self, item: ClassificationMapping) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.code) in self.allowed:
            return [f"code {item.code} is unknown"]
        return []


@dataclass
class ClassificationMappingCodePrefixRule:
    prefix: str

    def check(self, item: ClassificationMapping) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class ClassificationMappingValidator:
    """Runs every rule of a classification mapping."""

    rules: list[ClassificationMappingRule]

    def validate(self, item: ClassificationMapping) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: ClassificationMapping) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[ClassificationMapping]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_classification_mapping_validator() -> ClassificationMappingValidator:
    return ClassificationMappingValidator(
        rules=[ClassificationMappingRequiredCodeRule(message="classification mapping needs this field"), ClassificationMappingNameLengthRule(max_length=1000), ClassificationMappingAllowedCodeRule(allowed=["scheduled", "legacy", "default"]), ClassificationMappingCodePrefixRule(prefix="REF")],
    )


class ClassificationMappingStore(Protocol):
    """Keeps classification mappings by code."""

    def find(self, code: str) -> ClassificationMapping | None: ...

    def save(self, item: ClassificationMapping) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[ClassificationMapping]: ...


@dataclass
class MemoryClassificationMappingStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, ClassificationMapping]
    order: list[str]

    def find(self, code: str) -> ClassificationMapping | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: ClassificationMapping) -> None:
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

    def list(self) -> list[ClassificationMapping]:
        out: list[ClassificationMapping] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_classification_mapping_store() -> ClassificationMappingStore:
    return MemoryClassificationMappingStore(items={}, order=[])


@dataclass
class CachedClassificationMappingStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryClassificationMappingStore
    entries: dict[str, ClassificationMapping]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> ClassificationMapping | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> ClassificationMapping | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: ClassificationMapping) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[ClassificationMapping]:
        return self.inner.list()


def new_cached_classification_mapping_store(
    inner: MemoryClassificationMappingStore,
    ttl: int,
    clock: Clock,
) -> ClassificationMappingStore:
    return CachedClassificationMappingStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class ClassificationMappingQuery:
    """Selects classification mappings. Empty fields match all."""

    name: str
    min_expires_at: int
    statuses: list[str]
    limit: int

    def matches(self, item: ClassificationMapping) -> bool:
        if self.name != "" and normalize(item.name) != normalize(self.name):
            return False
        if item.expires_at < self.min_expires_at:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[ClassificationMapping]) -> list[ClassificationMapping]:
        matched: list[ClassificationMapping] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_classification_mappings(
    store: ClassificationMappingStore,
    query: ClassificationMappingQuery,
) -> list[ClassificationMapping]:
    return query.apply(store.list())


class ClassificationMappingModifier(Protocol):
    """One step of the classification mapping calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: ClassificationMapping, value: float) -> float: ...


@dataclass
class PercentClassificationMappingAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: ClassificationMapping, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class NameClassificationMappingAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by name"

    def adjust(self, item: ClassificationMapping, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class CapClassificationMappingAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: ClassificationMapping, value: float) -> float:
        return min(value, self.cap)


@dataclass
class RoundingClassificationMappingAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: ClassificationMapping, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class TieredClassificationMappingAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: ClassificationMapping, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class ClassificationMappingEngine:
    """Runs the classification mapping steps in order and keeps a trace of each."""

    steps: list[ClassificationMappingModifier]
    trace: list[str]
    floor: float
    ceiling: float

    def run(self, item: ClassificationMapping) -> float:
        current = item.effective_volume()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[ClassificationMapping]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.run(item)
        return results


def default_classification_mapping_engine() -> ClassificationMappingEngine:
    return ClassificationMappingEngine(
        steps=[PercentClassificationMappingAdjuster(percent=3.1), NameClassificationMappingAdjuster(factors={"east": 1.29, "central": 0.98, "online": 0.91}), CapClassificationMappingAdjuster(cap=28149.0), RoundingClassificationMappingAdjuster(step=0.1), TieredClassificationMappingAdjuster(bounds=[423.0, 1854.0, 5188.0, 7382.0], rates=[1.05, 0.84, 0.84, 0.99])],
        trace=[],
        floor=4.4,
        ceiling=19977.6,
    )


@dataclass
class ClassificationMappingView:
    """How screens and exports show a classification mapping."""

    code: str
    name: str
    window_days: str
    rate: str
    expires_at: str
    starts_at_text: str
    freshness_hours_text: str
    watermark_text: str
    status_label: str


def to_classification_mapping_view(item: ClassificationMapping) -> ClassificationMappingView:
    return ClassificationMappingView(
        code=truncate(item.code, 80),
        name=item.name,
        window_days=str(item.window_days),
        rate=format(item.rate, ".2f"),
        expires_at=str(item.expires_at),
        starts_at_text=str(item.starts_at),
        freshness_hours_text=str(item.freshness_hours),
        watermark_text=str(item.watermark),
        status_label=f"{item.status}".upper(),
    )


def to_classification_mapping_views(items: list[ClassificationMapping]) -> list[ClassificationMappingView]:
    views: list[ClassificationMappingView] = []
    for item in items:
        views.append(to_classification_mapping_view(item))
    return views


def sum_classification_mapping_view(view: ClassificationMappingView) -> float:
    parsed_window_days = int(view.window_days)
    parsed_rate = float(view.rate)
    parsed_expires_at = int(view.expires_at)
    return float(parsed_window_days) + parsed_rate + float(parsed_expires_at)


@dataclass
class ClassificationMappingCoordinator:
    """Moves classification mappings through their life cycle and keeps a journal of what it did."""

    store: ClassificationMappingStore
    validator: ClassificationMappingValidator
    clock: Clock
    journal: list[str]
    engine: ClassificationMappingEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def advance(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"classification mapping {code} not found")
        self.validator.require_valid(item)
        item.move_to(ClassificationMappingStatus.APPROVED)
        self.store.save(item)
        self._note(f"{code} is approved")

    def close(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"classification mapping {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(ClassificationMappingStatus.WITHDRAWN)
        self.store.save(item)
        self._note(f"{code} is withdrawn: {reason}")

    def score(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"classification mapping {code} not found")
        result = self.engine.run(item)
        self._note(f"{code} evaluated at {result}")
        return result

    def sweep(self, cutoff: int) -> int:
        changed = 0
        for item in self.store.list():
            if item.is_terminal():
                continue
            if item.expires_at > cutoff:
                continue
            problems = self.validator.validate(item)
            if len(problems) == 0:
                continue
            self._note(f"{item.code} needs attention: {', '.join(problems)}")
            changed += 1
        return changed


def new_classification_mapping_coordinator(
    store: ClassificationMappingStore,
    clock: Clock,
) -> ClassificationMappingCoordinator:
    return ClassificationMappingCoordinator(
        store=store,
        validator=default_classification_mapping_validator(),
        clock=clock,
        journal=[],
        engine=default_classification_mapping_engine(),
    )


def classification_mapping_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 55125.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 55125.0:
            break
        spent += amount
        accepted += 1
    return accepted


def normalize_classification_mapping_code(code: str) -> str:
    """Puts a classification mapping code in its canonical CM- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("CM-"):
        return clean
    return f"CM-{clean.replace(' ', '-')}"


def merge_classification_mapping_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def summarize_tag_policy_assignments_for_mapping(items: list[TagPolicyAssignment]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.weighted_value()
    return totals


def derive_classification_mappings_from_assignment(items: list[TagPolicyAssignment]) -> list[ClassificationMapping]:
    out: list[ClassificationMapping] = []
    for item in items:
        derived = new_classification_mapping(item.code + "-draft", item.label())
        out.append(derived)
    return out


def merge_classification_mapping(item: ClassificationMapping) -> float:
    return global_tag_policy_tier_weight(1, True)


def summarize_lenient_glossary_term_ledgers_for_mapping(items: list[LenientGlossaryTermLedger]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.net_exposure()
    return totals


def derive_classification_mappings_from_ledger(
    items: list[LenientGlossaryTermLedger],
) -> list[ClassificationMapping]:
    out: list[ClassificationMapping] = []
    for item in items:
        derived = new_classification_mapping(item.code + "-plan", item.display_label())
        out.append(derived)
    return out


def allocate_classification_mapping(item: ClassificationMapping) -> float:
    return lenient_glossary_term_ledger_weight(9, True)

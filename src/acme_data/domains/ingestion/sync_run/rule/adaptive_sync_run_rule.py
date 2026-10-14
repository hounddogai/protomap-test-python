"""Adaptive sync run rules: the record, its validation rules, stores, calculation, views, workflow, policies, and what
it derives from other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.ingestion.throttle.window.legacy_throttle_agreement import (
    LegacyThrottleAgreement,
    normalize_legacy_throttle_agreement_code,
)
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take, unique_strings
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp, clamp_float, round_to
from acme_data.kit.text import normalize, truncate


class AdaptiveSyncRunRuleStatus(StrEnum):
    """Where a adaptive sync run rule is in its life cycle."""

    PLANNED = "planned"
    SCHEDULED = "scheduled"
    IN_PROGRESS = "in_progress"
    COMPLETED = "completed"
    CANCELLED = "cancelled"


@dataclass
class AdaptiveSyncRunRule:
    """One adaptive sync run rule, with what the planners need to act on it."""

    code: str
    name: str
    window_days: int
    row_count: int
    accuracy: float
    feature_name: str
    status: AdaptiveSyncRunRuleStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case AdaptiveSyncRunRuleStatus.CANCELLED:
                return True
        return False

    def can_move_to(self, next_: AdaptiveSyncRunRuleStatus) -> bool:
        match self.status:
            case AdaptiveSyncRunRuleStatus.PLANNED:
                return next_ == AdaptiveSyncRunRuleStatus.SCHEDULED or next_ == AdaptiveSyncRunRuleStatus.CANCELLED
            case AdaptiveSyncRunRuleStatus.SCHEDULED:
                return next_ == AdaptiveSyncRunRuleStatus.IN_PROGRESS
            case AdaptiveSyncRunRuleStatus.IN_PROGRESS:
                match next_:
                    case AdaptiveSyncRunRuleStatus.CANCELLED:
                        return True
                return False
            case AdaptiveSyncRunRuleStatus.COMPLETED:
                return next_ == AdaptiveSyncRunRuleStatus.CANCELLED
        return False

    def move_to(self, next_: AdaptiveSyncRunRuleStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"adaptive sync run rule {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{'adaptive sync run rule'} {self.code}"

    def effective_total(self) -> float:
        return round(float(self.window_days) + float(self.row_count), 2)

    def copy(self) -> AdaptiveSyncRunRule:
        return AdaptiveSyncRunRule(
            code=self.code,
            name=self.name,
            window_days=self.window_days,
            row_count=self.row_count,
            accuracy=self.accuracy,
            feature_name=self.feature_name,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.name)


def new_adaptive_sync_run_rule(code: str, name: str) -> AdaptiveSyncRunRule:
    """Starts a adaptive sync run rule in status planned."""
    return AdaptiveSyncRunRule(
        code=code,
        name=name,
        window_days=0,
        row_count=0,
        accuracy=0.0,
        feature_name="",
        status=AdaptiveSyncRunRuleStatus.PLANNED,
    )


class AdaptiveSyncRunRuleRule(Protocol):
    """A rule a adaptive sync run rule must pass. Check returns its problems, or none."""

    def check(self, item: AdaptiveSyncRunRule) -> list[str]: ...


@dataclass
class AdaptiveSyncRunRuleNameLengthRule:
    max_length: int

    def check(self, item: AdaptiveSyncRunRule) -> list[str]:
        size = len(item.name)
        if size > self.max_length:
            return [f"name is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class AdaptiveSyncRunRuleCodeLengthRule:
    max_length: int

    def check(self, item: AdaptiveSyncRunRule) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class AdaptiveSyncRunRuleRequiredCodeRule:
    message: str

    def check(self, item: AdaptiveSyncRunRule) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class AdaptiveSyncRunRuleAccuracyRangeRule:
    min: float
    max: float

    def check(self, item: AdaptiveSyncRunRule) -> list[str]:
        value = item.accuracy
        problems: list[str] = []
        if value < self.min:
            problems.append(f"accuracy {value} is below {self.min}")
        if value > self.max:
            problems.append(f"accuracy {value} is above {self.max}")
        return problems


@dataclass
class AdaptiveSyncRunRuleValidator:
    """Runs every rule of a adaptive sync run rule."""

    rules: list[AdaptiveSyncRunRuleRule]

    def validate(self, item: AdaptiveSyncRunRule) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: AdaptiveSyncRunRule) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[AdaptiveSyncRunRule]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_adaptive_sync_run_rule_validator() -> AdaptiveSyncRunRuleValidator:
    return AdaptiveSyncRunRuleValidator(
        rules=[AdaptiveSyncRunRuleNameLengthRule(max_length=120), AdaptiveSyncRunRuleCodeLengthRule(max_length=86400), AdaptiveSyncRunRuleRequiredCodeRule(message="adaptive sync run rule needs this field"), AdaptiveSyncRunRuleAccuracyRangeRule(min=7.0, max=2297.4)],
    )


class AdaptiveSyncRunRuleStore(Protocol):
    """Keeps adaptive sync run rules by code."""

    def find(self, code: str) -> AdaptiveSyncRunRule | None: ...

    def save(self, item: AdaptiveSyncRunRule) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[AdaptiveSyncRunRule]: ...


@dataclass
class MemoryAdaptiveSyncRunRuleStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, AdaptiveSyncRunRule]
    order: list[str]

    def find(self, code: str) -> AdaptiveSyncRunRule | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: AdaptiveSyncRunRule) -> None:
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

    def list(self) -> list[AdaptiveSyncRunRule]:
        out: list[AdaptiveSyncRunRule] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_adaptive_sync_run_rule_store() -> AdaptiveSyncRunRuleStore:
    return MemoryAdaptiveSyncRunRuleStore(items={}, order=[])


@dataclass
class CachedAdaptiveSyncRunRuleStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryAdaptiveSyncRunRuleStore
    entries: dict[str, AdaptiveSyncRunRule]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> AdaptiveSyncRunRule | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> AdaptiveSyncRunRule | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: AdaptiveSyncRunRule) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[AdaptiveSyncRunRule]:
        return self.inner.list()


def new_cached_adaptive_sync_run_rule_store(
    inner: MemoryAdaptiveSyncRunRuleStore,
    ttl: int,
    clock: Clock,
) -> AdaptiveSyncRunRuleStore:
    return CachedAdaptiveSyncRunRuleStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class AdaptiveSyncRunRuleQuery:
    """Selects adaptive sync run rules. Empty fields match all."""

    name: str
    min_row_count: int
    statuses: list[str]
    limit: int

    def matches(self, item: AdaptiveSyncRunRule) -> bool:
        if self.name != "" and normalize(item.name) != normalize(self.name):
            return False
        if item.row_count < self.min_row_count:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[AdaptiveSyncRunRule]) -> list[AdaptiveSyncRunRule]:
        matched: list[AdaptiveSyncRunRule] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_adaptive_sync_run_rules(
    store: AdaptiveSyncRunRuleStore,
    query: AdaptiveSyncRunRuleQuery,
) -> list[AdaptiveSyncRunRule]:
    return query.apply(store.list())


class AdaptiveSyncRunRuleFactor(Protocol):
    """One step of the adaptive sync run rule calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: AdaptiveSyncRunRule, value: float) -> float: ...


@dataclass
class TieredAdaptiveSyncRunRuleAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: AdaptiveSyncRunRule, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class CapAdaptiveSyncRunRuleAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: AdaptiveSyncRunRule, value: float) -> float:
        return min(value, self.cap)


@dataclass
class FlaggedAdaptiveSyncRunRuleAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: AdaptiveSyncRunRule, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class PercentAdaptiveSyncRunRuleAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: AdaptiveSyncRunRule, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class AdaptiveSyncRunRuleWindowDaysOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus window days times {self.weight}"

    def adjust(self, item: AdaptiveSyncRunRule, value: float) -> float:
        return value + float(item.window_days) * self.weight


@dataclass
class NameAdaptiveSyncRunRuleAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by name"

    def adjust(self, item: AdaptiveSyncRunRule, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class AdaptiveSyncRunRuleEngine:
    """Runs the adaptive sync run rule steps in order and keeps a trace of each."""

    steps: list[AdaptiveSyncRunRuleFactor]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: AdaptiveSyncRunRule) -> float:
        current = item.effective_total()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[AdaptiveSyncRunRule]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_adaptive_sync_run_rule_engine(flags: Registry) -> AdaptiveSyncRunRuleEngine:
    return AdaptiveSyncRunRuleEngine(
        steps=[TieredAdaptiveSyncRunRuleAdjuster(bounds=[2686.0, 5093.0], rates=[0.97, 1.04]), CapAdaptiveSyncRunRuleAdjuster(cap=2224.0), FlaggedAdaptiveSyncRunRuleAdjuster(flags=flags, flag="adaptive-sync-run-rule-seasonal", percent=1.5), PercentAdaptiveSyncRunRuleAdjuster(percent=-6.6), AdaptiveSyncRunRuleWindowDaysOffsetAdjuster(weight=1.24), NameAdaptiveSyncRunRuleAdjuster(factors={"north": 0.91, "retail": 1.1})],
        trace=[],
        floor=4.0,
        ceiling=79945.1,
    )


@dataclass
class AdaptiveSyncRunRuleView:
    """How screens and exports show a adaptive sync run rule."""

    code: str
    name: str
    window_days: str
    row_count: str
    accuracy_text: str
    feature_name: str
    status_label: str


def to_adaptive_sync_run_rule_view(item: AdaptiveSyncRunRule) -> AdaptiveSyncRunRuleView:
    return AdaptiveSyncRunRuleView(
        code=truncate(item.code, 40),
        name=truncate(item.name, 40),
        window_days=str(item.window_days),
        row_count=str(item.row_count),
        accuracy_text=format(item.accuracy, ".2f"),
        feature_name=item.feature_name,
        status_label=f"{item.status}".upper(),
    )


def to_adaptive_sync_run_rule_views(items: list[AdaptiveSyncRunRule]) -> list[AdaptiveSyncRunRuleView]:
    views: list[AdaptiveSyncRunRuleView] = []
    for item in items:
        views.append(to_adaptive_sync_run_rule_view(item))
    return views


def sum_adaptive_sync_run_rule_view(view: AdaptiveSyncRunRuleView) -> float:
    parsed_window_days = int(view.window_days)
    parsed_row_count = int(view.row_count)
    parsed_accuracy = float(view.accuracy_text)
    return float(parsed_window_days) + float(parsed_row_count) + parsed_accuracy


@dataclass
class AdaptiveSyncRunRuleService:
    """Moves adaptive sync run rules through their life cycle and keeps a journal of what it did."""

    store: AdaptiveSyncRunRuleStore
    validator: AdaptiveSyncRunRuleValidator
    clock: Clock
    journal: list[str]
    engine: AdaptiveSyncRunRuleEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def submit(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"adaptive sync run rule {code} not found")
        self.validator.require_valid(item)
        item.move_to(AdaptiveSyncRunRuleStatus.SCHEDULED)
        self.store.save(item)
        self._note(f"{code} is scheduled")

    def complete(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"adaptive sync run rule {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(AdaptiveSyncRunRuleStatus.CANCELLED)
        self.store.save(item)
        self._note(f"{code} is cancelled: {reason}")

    def evaluate(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"adaptive sync run rule {code} not found")
        result = self.engine.evaluate(item)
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


def new_adaptive_sync_run_rule_service(
    store: AdaptiveSyncRunRuleStore,
    clock: Clock,
    flags: Registry,
) -> AdaptiveSyncRunRuleService:
    return AdaptiveSyncRunRuleService(
        store=store,
        validator=default_adaptive_sync_run_rule_validator(),
        clock=clock,
        journal=[],
        engine=default_adaptive_sync_run_rule_engine(flags),
    )


def adaptive_sync_run_rule_bucket(value: float) -> str:
    lower = round_to(value - 5.0, 10.0)
    return f"{lower}-{lower + 10.0}"


def adaptive_sync_run_rule_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 300:
        return 0
    return span // 3600


def merge_adaptive_sync_run_rule_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def adaptive_sync_run_rule_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 99)) * 2.59
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def summarize_legacy_throttle_agreements_for_rule(items: list[LegacyThrottleAgreement]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.projected_value()
    return totals


def derive_adaptive_sync_run_rules_from_agreement(
    items: list[LegacyThrottleAgreement],
) -> list[AdaptiveSyncRunRule]:
    out: list[AdaptiveSyncRunRule] = []
    for item in items:
        derived = new_adaptive_sync_run_rule(item.code + "-draft", item.display_label())
        out.append(derived)
    return out


def allocate_adaptive_sync_run_rule(item: AdaptiveSyncRunRule) -> str:
    return normalize_legacy_throttle_agreement_code(item.code)

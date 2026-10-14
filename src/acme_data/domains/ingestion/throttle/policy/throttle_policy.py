"""Throttle policies: the record, its validation rules, stores, calculation, views, workflow, policies, and what it
derives from other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.ingestion.mapping.summary.mapping_assignment import (
    MappingAssignment,
    normalize_mapping_assignment_code,
)
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take, unique_strings
from acme_data.kit.flags import Registry
from acme_data.kit.text import normalize, truncate


class ThrottlePolicyStatus(StrEnum):
    """Where a throttle policy is in its life cycle."""

    PLANNED = "planned"
    SCHEDULED = "scheduled"
    IN_PROGRESS = "in_progress"
    COMPLETED = "completed"
    CANCELLED = "cancelled"


@dataclass
class ThrottlePolicy:
    """A throttle policy as the throttle team keeps it."""

    code: str
    title: str
    attributes: dict[str, str]
    locale: str
    budget: float
    margin: float
    status: ThrottlePolicyStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ThrottlePolicyStatus.CANCELLED:
                return True
        return False

    def can_move_to(self, next_: ThrottlePolicyStatus) -> bool:
        match self.status:
            case ThrottlePolicyStatus.PLANNED:
                return next_ == ThrottlePolicyStatus.SCHEDULED
            case ThrottlePolicyStatus.SCHEDULED:
                match next_:
                    case ThrottlePolicyStatus.COMPLETED | ThrottlePolicyStatus.CANCELLED:
                        return True
                return False
            case ThrottlePolicyStatus.IN_PROGRESS:
                return next_ == ThrottlePolicyStatus.CANCELLED
            case ThrottlePolicyStatus.COMPLETED:
                return next_ == ThrottlePolicyStatus.CANCELLED
        return False

    def move_to(self, next_: ThrottlePolicyStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"throttle policy {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code} / {self.title}"

    def attribute(self, key: str, fallback: str) -> str:
        found = self.attributes.get(key)
        if found is None:
            return fallback
        if found.strip() == "":
            return fallback
        return found

    def weighted_value(self) -> float:
        return round(self.budget - self.margin, 2)

    def copy(self) -> ThrottlePolicy:
        return ThrottlePolicy(
            code=self.code,
            title=self.title,
            attributes=self.attributes,
            locale=self.locale,
            budget=self.budget,
            margin=self.margin,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.locale)


def new_throttle_policy(code: str, title: str) -> ThrottlePolicy:
    """Starts a throttle policy in status planned."""
    return ThrottlePolicy(
        code=code,
        title=title,
        attributes={},
        locale="",
        budget=0.0,
        margin=0.0,
        status=ThrottlePolicyStatus.PLANNED,
    )


class ThrottlePolicyRule(Protocol):
    """A rule a throttle policy must pass. Check returns its problems, or none."""

    def check(self, item: ThrottlePolicy) -> list[str]: ...


@dataclass
class ThrottlePolicyRequiredLocaleRule:
    message: str

    def check(self, item: ThrottlePolicy) -> list[str]:
        if item.locale.strip() == "":
            return [self.message]
        return []


@dataclass
class ThrottlePolicyRequiredTitleRule:
    message: str

    def check(self, item: ThrottlePolicy) -> list[str]:
        if item.title.strip() == "":
            return [self.message]
        return []


@dataclass
class ThrottlePolicyCodePrefixRule:
    prefix: str

    def check(self, item: ThrottlePolicy) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class ThrottlePolicyLocaleLengthRule:
    max_length: int

    def check(self, item: ThrottlePolicy) -> list[str]:
        size = len(item.locale)
        if size > self.max_length:
            return [f"locale is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ThrottlePolicyValidator:
    """Runs every rule of a throttle policy."""

    rules: list[ThrottlePolicyRule]

    def validate(self, item: ThrottlePolicy) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: ThrottlePolicy) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[ThrottlePolicy]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_throttle_policy_validator() -> ThrottlePolicyValidator:
    return ThrottlePolicyValidator(
        rules=[ThrottlePolicyRequiredLocaleRule(message="throttle policy needs this field"), ThrottlePolicyRequiredTitleRule(message="throttle policy needs an entry"), ThrottlePolicyCodePrefixRule(prefix="OPS"), ThrottlePolicyLocaleLengthRule(max_length=120)],
    )


class ThrottlePolicyStore(Protocol):
    """Keeps throttle policies by code."""

    def find(self, code: str) -> ThrottlePolicy | None: ...

    def save(self, item: ThrottlePolicy) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[ThrottlePolicy]: ...


@dataclass
class MemoryThrottlePolicyStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, ThrottlePolicy]
    order: list[str]

    def find(self, code: str) -> ThrottlePolicy | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: ThrottlePolicy) -> None:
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

    def list(self) -> list[ThrottlePolicy]:
        out: list[ThrottlePolicy] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_throttle_policy_store() -> ThrottlePolicyStore:
    return MemoryThrottlePolicyStore(items={}, order=[])


@dataclass
class CachedThrottlePolicyStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryThrottlePolicyStore
    entries: dict[str, ThrottlePolicy]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> ThrottlePolicy | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> ThrottlePolicy | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: ThrottlePolicy) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[ThrottlePolicy]:
        return self.inner.list()


def new_cached_throttle_policy_store(
    inner: MemoryThrottlePolicyStore,
    ttl: int,
    clock: Clock,
) -> ThrottlePolicyStore:
    return CachedThrottlePolicyStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class ThrottlePolicyQuery:
    """Selects throttle policies. Empty fields match all."""

    locale: str
    min_margin: float
    statuses: list[str]
    limit: int

    def matches(self, item: ThrottlePolicy) -> bool:
        if self.locale != "" and normalize(item.locale) != normalize(self.locale):
            return False
        if item.margin < self.min_margin:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[ThrottlePolicy]) -> list[ThrottlePolicy]:
        matched: list[ThrottlePolicy] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_throttle_policies(store: ThrottlePolicyStore, query: ThrottlePolicyQuery) -> list[ThrottlePolicy]:
    return query.apply(store.list())


class ThrottlePolicyStep(Protocol):
    """One step of the throttle policy calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: ThrottlePolicy, value: float) -> float: ...


@dataclass
class ThrottlePolicyMarginOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus margin times {self.weight}"

    def adjust(self, item: ThrottlePolicy, value: float) -> float:
        return value + item.margin * self.weight


@dataclass
class MinimumThrottlePolicyAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: ThrottlePolicy, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class FlaggedThrottlePolicyAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: ThrottlePolicy, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class LocaleThrottlePolicyAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by locale"

    def adjust(self, item: ThrottlePolicy, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class ThrottlePolicyEngine:
    """Runs the throttle policy steps in order and keeps a trace of each."""

    steps: list[ThrottlePolicyStep]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: ThrottlePolicy) -> float:
        current = item.weighted_value()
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

    def evaluate_all(self, items: list[ThrottlePolicy]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_throttle_policy_engine(flags: Registry) -> ThrottlePolicyEngine:
    return ThrottlePolicyEngine(
        steps=[ThrottlePolicyMarginOffsetAdjuster(weight=0.56), MinimumThrottlePolicyAdjuster(minimum=7.8), FlaggedThrottlePolicyAdjuster(flags=flags, flag="throttle-policy-fallback", percent=-10.0), LocaleThrottlePolicyAdjuster(factors={"north": 1.26})],
        trace=[],
        floor=3.2,
        ceiling=67071.5,
    )


@dataclass
class ThrottlePolicyView:
    """How screens and exports show a throttle policy."""

    code: str
    title: str
    locale_text: str
    budget: str
    margin_text: str
    status_label: str


def to_throttle_policy_view(item: ThrottlePolicy) -> ThrottlePolicyView:
    return ThrottlePolicyView(
        code=item.code,
        title=truncate(item.title, 80),
        locale_text=truncate(item.locale, 64),
        budget=format(item.budget, ".2f"),
        margin_text=format(item.margin, ".2f"),
        status_label=f"{item.status}".upper(),
    )


def to_throttle_policy_views(items: list[ThrottlePolicy]) -> list[ThrottlePolicyView]:
    views: list[ThrottlePolicyView] = []
    for item in items:
        views.append(to_throttle_policy_view(item))
    return views


def sum_throttle_policy_view(view: ThrottlePolicyView) -> float:
    parsed_budget = float(view.budget)
    parsed_margin = float(view.margin_text)
    return parsed_budget + parsed_margin


@dataclass
class ThrottlePolicyService:
    """Moves throttle policies through their life cycle and keeps a journal of what it did."""

    store: ThrottlePolicyStore
    validator: ThrottlePolicyValidator
    clock: Clock
    journal: list[str]
    engine: ThrottlePolicyEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def start(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"throttle policy {code} not found")
        self.validator.require_valid(item)
        item.move_to(ThrottlePolicyStatus.SCHEDULED)
        self.store.save(item)
        self._note(f"{code} is scheduled")

    def close(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"throttle policy {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(ThrottlePolicyStatus.CANCELLED)
        self.store.save(item)
        self._note(f"{code} is cancelled: {reason}")

    def evaluate(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"throttle policy {code} not found")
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


def new_throttle_policy_service(store: ThrottlePolicyStore, clock: Clock, flags: Registry) -> ThrottlePolicyService:
    return ThrottlePolicyService(
        store=store,
        validator=default_throttle_policy_validator(),
        clock=clock,
        journal=[],
        engine=default_throttle_policy_engine(flags),
    )


def merge_throttle_policy_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def normalize_throttle_policy_code(code: str) -> str:
    """Puts a throttle policy code in its canonical TP- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("TP-"):
        return clean
    return f"TP-{clean.replace(' ', '-')}"


def summarize_mapping_assignments_for_policy(items: list[MappingAssignment]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.effective_total()
    return totals


def derive_throttle_policies_from_assignment(items: list[MappingAssignment]) -> list[ThrottlePolicy]:
    out: list[ThrottlePolicy] = []
    for item in items:
        derived = new_throttle_policy(item.code + "-draft", item.label())
        out.append(derived)
    return out


def match_throttle_policy(item: ThrottlePolicy) -> str:
    return normalize_mapping_assignment_code(item.code)

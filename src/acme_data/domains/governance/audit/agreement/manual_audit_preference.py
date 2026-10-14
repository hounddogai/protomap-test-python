"""Manual audit preferences: the record, its validation rules, stores, calculation, views, workflow, and policies.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.numbers import clamp_float, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize, truncate


class ManualAuditPreferenceStatus(StrEnum):
    """Where a manual audit preference is in its life cycle."""

    OPEN = "open"
    IN_REVIEW = "in_review"
    RESOLVED = "resolved"
    REOPENED = "reopened"
    ARCHIVED = "archived"


@dataclass
class ManualAuditPreference:
    """The record of a manual audit preference and its current status."""

    code: str
    name: str
    attributes: dict[str, str]
    discount: float
    pinned: bool
    timezone: str
    status: ManualAuditPreferenceStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ManualAuditPreferenceStatus.ARCHIVED:
                return True
        return False

    def can_move_to(self, next_: ManualAuditPreferenceStatus) -> bool:
        match self.status:
            case ManualAuditPreferenceStatus.OPEN:
                return next_ == ManualAuditPreferenceStatus.IN_REVIEW or next_ == ManualAuditPreferenceStatus.ARCHIVED
            case ManualAuditPreferenceStatus.IN_REVIEW:
                match next_:
                    case ManualAuditPreferenceStatus.REOPENED:
                        return True
                return False
            case ManualAuditPreferenceStatus.RESOLVED:
                return next_ == ManualAuditPreferenceStatus.REOPENED
            case ManualAuditPreferenceStatus.REOPENED:
                match next_:
                    case ManualAuditPreferenceStatus.ARCHIVED:
                        return True
                return False
        return False

    def move_to(self, next_: ManualAuditPreferenceStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"manual audit preference {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code} / {self.name}"

    def attribute(self, key: str, fallback: str) -> str:
        found = self.attributes.get(key)
        if found is None:
            return fallback
        if found.strip() == "":
            return fallback
        return found

    def measured_value(self) -> float:
        return self.discount

    def copy(self) -> ManualAuditPreference:
        return ManualAuditPreference(
            code=self.code,
            name=self.name,
            attributes=self.attributes,
            discount=self.discount,
            pinned=self.pinned,
            timezone=self.timezone,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.name)


def new_manual_audit_preference(code: str, name: str) -> ManualAuditPreference:
    """Starts a manual audit preference in status open."""
    return ManualAuditPreference(
        code=code,
        name=name,
        attributes={},
        discount=0.0,
        pinned=False,
        timezone="",
        status=ManualAuditPreferenceStatus.OPEN,
    )


class ManualAuditPreferenceRule(Protocol):
    """A rule a manual audit preference must pass. Check returns its problems, or none."""

    def check(self, item: ManualAuditPreference) -> list[str]: ...


@dataclass
class ManualAuditPreferenceRequiredTimezoneRule:
    message: str

    def check(self, item: ManualAuditPreference) -> list[str]:
        if item.timezone.strip() == "":
            return [self.message]
        return []


@dataclass
class ManualAuditPreferenceAllowedTimezoneRule:
    allowed: list[str]

    def check(self, item: ManualAuditPreference) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.timezone) in self.allowed:
            return [f"timezone {item.timezone} is unknown"]
        return []


@dataclass
class ManualAuditPreferenceCodePrefixRule:
    prefix: str

    def check(self, item: ManualAuditPreference) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class ManualAuditPreferenceRequiredCodeRule:
    message: str

    def check(self, item: ManualAuditPreference) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class ManualAuditPreferenceValidator:
    """Runs every rule of a manual audit preference."""

    rules: list[ManualAuditPreferenceRule]

    def validate(self, item: ManualAuditPreference) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: ManualAuditPreference) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[ManualAuditPreference]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_manual_audit_preference_validator() -> ManualAuditPreferenceValidator:
    return ManualAuditPreferenceValidator(
        rules=[ManualAuditPreferenceRequiredTimezoneRule(message="manual audit preference needs an entry"), ManualAuditPreferenceAllowedTimezoneRule(allowed=["seasonal", "capped"]), ManualAuditPreferenceCodePrefixRule(prefix="OPS"), ManualAuditPreferenceRequiredCodeRule(message="manual audit preference needs a value")],
    )


class ManualAuditPreferenceStore(Protocol):
    """Keeps manual audit preferences by code."""

    def find(self, code: str) -> ManualAuditPreference | None: ...

    def save(self, item: ManualAuditPreference) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[ManualAuditPreference]: ...


@dataclass
class MemoryManualAuditPreferenceStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, ManualAuditPreference]
    order: list[str]

    def find(self, code: str) -> ManualAuditPreference | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: ManualAuditPreference) -> None:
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

    def list(self) -> list[ManualAuditPreference]:
        out: list[ManualAuditPreference] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_manual_audit_preference_store() -> ManualAuditPreferenceStore:
    return MemoryManualAuditPreferenceStore(items={}, order=[])


@dataclass
class CachedManualAuditPreferenceStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryManualAuditPreferenceStore
    entries: dict[str, ManualAuditPreference]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> ManualAuditPreference | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> ManualAuditPreference | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: ManualAuditPreference) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[ManualAuditPreference]:
        return self.inner.list()


def new_cached_manual_audit_preference_store(
    inner: MemoryManualAuditPreferenceStore,
    ttl: int,
    clock: Clock,
) -> ManualAuditPreferenceStore:
    return CachedManualAuditPreferenceStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class ManualAuditPreferenceQuery:
    """Selects manual audit preferences. Empty fields match all."""

    name: str
    min_discount: float
    statuses: list[str]
    limit: int

    def matches(self, item: ManualAuditPreference) -> bool:
        if self.name != "" and normalize(item.name) != normalize(self.name):
            return False
        if item.discount < self.min_discount:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[ManualAuditPreference]) -> list[ManualAuditPreference]:
        matched: list[ManualAuditPreference] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_manual_audit_preferences(
    store: ManualAuditPreferenceStore,
    query: ManualAuditPreferenceQuery,
) -> list[ManualAuditPreference]:
    return query.apply(store.list())


class ManualAuditPreferenceStep(Protocol):
    """One step of the manual audit preference calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: ManualAuditPreference, value: float) -> float: ...


@dataclass
class NameManualAuditPreferenceAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by name"

    def adjust(self, item: ManualAuditPreference, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class RoundingManualAuditPreferenceAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: ManualAuditPreference, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class CapManualAuditPreferenceAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: ManualAuditPreference, value: float) -> float:
        return min(value, self.cap)


@dataclass
class PercentManualAuditPreferenceAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: ManualAuditPreference, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class MinimumManualAuditPreferenceAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: ManualAuditPreference, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class ManualAuditPreferenceEngine:
    """Runs the manual audit preference steps in order and keeps a trace of each."""

    steps: list[ManualAuditPreferenceStep]
    trace: list[str]
    floor: float
    ceiling: float

    def compute(self, item: ManualAuditPreference) -> float:
        current = item.measured_value()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[ManualAuditPreference]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.compute(item)
        return results


def default_manual_audit_preference_engine() -> ManualAuditPreferenceEngine:
    return ManualAuditPreferenceEngine(
        steps=[NameManualAuditPreferenceAdjuster(factors={"east": 0.99}), RoundingManualAuditPreferenceAdjuster(step=0.1), CapManualAuditPreferenceAdjuster(cap=6121.0), PercentManualAuditPreferenceAdjuster(percent=11.1), MinimumManualAuditPreferenceAdjuster(minimum=45.9)],
        trace=[],
        floor=2.8,
        ceiling=53001.5,
    )


@dataclass
class ManualAuditPreferenceView:
    """How screens and exports show a manual audit preference."""

    code_text: str
    name: str
    discount: str
    pinned: str
    timezone: str
    status_label: str


def to_manual_audit_preference_view(item: ManualAuditPreference) -> ManualAuditPreferenceView:
    return ManualAuditPreferenceView(
        code_text=truncate(item.code, 80),
        name=truncate(item.name, 40),
        discount=format(item.discount, ".2f"),
        pinned=f"{item.pinned}",
        timezone=item.timezone,
        status_label=f"{item.status}".upper(),
    )


def to_manual_audit_preference_views(items: list[ManualAuditPreference]) -> list[ManualAuditPreferenceView]:
    views: list[ManualAuditPreferenceView] = []
    for item in items:
        views.append(to_manual_audit_preference_view(item))
    return views


def sum_manual_audit_preference_view(view: ManualAuditPreferenceView) -> float:
    parsed_discount = float(view.discount)
    return parsed_discount


@dataclass
class ManualAuditPreferenceWorkflow:
    """Moves manual audit preferences through their life cycle and keeps a journal of what it did."""

    store: ManualAuditPreferenceStore
    validator: ManualAuditPreferenceValidator
    clock: Clock
    journal: list[str]
    engine: ManualAuditPreferenceEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def open(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"manual audit preference {code} not found")
        self.validator.require_valid(item)
        item.move_to(ManualAuditPreferenceStatus.IN_REVIEW)
        self.store.save(item)
        self._note(f"{code} is in review")

    def settle(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"manual audit preference {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(ManualAuditPreferenceStatus.ARCHIVED)
        self.store.save(item)
        self._note(f"{code} is archived: {reason}")

    def quote(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"manual audit preference {code} not found")
        result = self.engine.compute(item)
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


def new_manual_audit_preference_workflow(
    store: ManualAuditPreferenceStore,
    clock: Clock,
) -> ManualAuditPreferenceWorkflow:
    return ManualAuditPreferenceWorkflow(
        store=store,
        validator=default_manual_audit_preference_validator(),
        clock=clock,
        journal=[],
        engine=default_manual_audit_preference_engine(),
    )


def probe_manual_audit_preference() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("manual-audit-preference")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 2)
    except ValueError:
        return -1
    calls += used
    return calls


def manual_audit_preference_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 69717.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 69717.0:
            break
        spent += amount
        accepted += 1
    return accepted

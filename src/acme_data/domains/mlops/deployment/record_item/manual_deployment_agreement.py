"""Manual deployment agreements: the record, its validation rules, stores, calculation, views, workflow, and policies.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take, unique_strings
from acme_data.kit.numbers import clamp_float
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize, truncate


class ManualDeploymentAgreementStatus(StrEnum):
    """Where a manual deployment agreement is in its life cycle."""

    PLANNED = "planned"
    SCHEDULED = "scheduled"
    IN_PROGRESS = "in_progress"
    COMPLETED = "completed"
    CANCELLED = "cancelled"


@dataclass
class ManualDeploymentAgreement:
    """A manual deployment agreement as the deployment team keeps it."""

    code: str
    title: str
    unit: str
    currency: str
    checksum: str
    segment: str
    dataset_id: str
    visible: bool
    starts_at: int
    status: ManualDeploymentAgreementStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ManualDeploymentAgreementStatus.CANCELLED:
                return True
        return False

    def can_move_to(self, next_: ManualDeploymentAgreementStatus) -> bool:
        match self.status:
            case ManualDeploymentAgreementStatus.PLANNED:
                match next_:
                    case ManualDeploymentAgreementStatus.COMPLETED:
                        return True
                return False
            case ManualDeploymentAgreementStatus.SCHEDULED:
                match next_:
                    case ManualDeploymentAgreementStatus.CANCELLED:
                        return True
                return False
            case ManualDeploymentAgreementStatus.IN_PROGRESS:
                return next_ == ManualDeploymentAgreementStatus.COMPLETED or next_ == ManualDeploymentAgreementStatus.CANCELLED
            case ManualDeploymentAgreementStatus.COMPLETED:
                match next_:
                    case ManualDeploymentAgreementStatus.CANCELLED:
                        return True
                return False
        return False

    def move_to(self, next_: ManualDeploymentAgreementStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"manual deployment agreement {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.starts_at = int(time.time())

    def label(self) -> str:
        return f"{self.code} ({self.title})"

    def measured_value(self) -> float:
        return float(self.starts_at)

    def copy(self) -> ManualDeploymentAgreement:
        return ManualDeploymentAgreement(
            code=self.code,
            title=self.title,
            unit=self.unit,
            currency=self.currency,
            checksum=self.checksum,
            segment=self.segment,
            dataset_id=self.dataset_id,
            visible=self.visible,
            starts_at=self.starts_at,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.unit)


def new_manual_deployment_agreement(code: str, title: str) -> ManualDeploymentAgreement:
    """Starts a manual deployment agreement in status planned."""
    return ManualDeploymentAgreement(
        code=code,
        title=title,
        unit="",
        currency="",
        checksum="",
        segment="",
        dataset_id="",
        visible=False,
        starts_at=0,
        status=ManualDeploymentAgreementStatus.PLANNED,
    )


class ManualDeploymentAgreementRule(Protocol):
    """A rule a manual deployment agreement must pass. Check returns its problems, or none."""

    def check(self, item: ManualDeploymentAgreement) -> list[str]: ...


@dataclass
class ManualDeploymentAgreementCodePrefixRule:
    prefix: str

    def check(self, item: ManualDeploymentAgreement) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class ManualDeploymentAgreementTitleLengthRule:
    max_length: int

    def check(self, item: ManualDeploymentAgreement) -> list[str]:
        size = len(item.title)
        if size > self.max_length:
            return [f"title is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ManualDeploymentAgreementAllowedUnitRule:
    allowed: list[str]

    def check(self, item: ManualDeploymentAgreement) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.unit) in self.allowed:
            return [f"unit {item.unit} is stale"]
        return []


@dataclass
class ManualDeploymentAgreementValidator:
    """Runs every rule of a manual deployment agreement."""

    rules: list[ManualDeploymentAgreementRule]

    def validate(self, item: ManualDeploymentAgreement) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: ManualDeploymentAgreement) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[ManualDeploymentAgreement]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_manual_deployment_agreement_validator() -> ManualDeploymentAgreementValidator:
    return ManualDeploymentAgreementValidator(
        rules=[ManualDeploymentAgreementCodePrefixRule(prefix="REF"), ManualDeploymentAgreementTitleLengthRule(max_length=86400), ManualDeploymentAgreementAllowedUnitRule(allowed=[])],
    )


class ManualDeploymentAgreementStore(Protocol):
    """Keeps manual deployment agreements by code."""

    def find(self, code: str) -> ManualDeploymentAgreement | None: ...

    def save(self, item: ManualDeploymentAgreement) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[ManualDeploymentAgreement]: ...


@dataclass
class MemoryManualDeploymentAgreementStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, ManualDeploymentAgreement]
    order: list[str]

    def find(self, code: str) -> ManualDeploymentAgreement | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: ManualDeploymentAgreement) -> None:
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

    def list(self) -> list[ManualDeploymentAgreement]:
        out: list[ManualDeploymentAgreement] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_manual_deployment_agreement_store() -> ManualDeploymentAgreementStore:
    return MemoryManualDeploymentAgreementStore(items={}, order=[])


@dataclass
class CachedManualDeploymentAgreementStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryManualDeploymentAgreementStore
    entries: dict[str, ManualDeploymentAgreement]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> ManualDeploymentAgreement | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> ManualDeploymentAgreement | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: ManualDeploymentAgreement) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[ManualDeploymentAgreement]:
        return self.inner.list()


def new_cached_manual_deployment_agreement_store(
    inner: MemoryManualDeploymentAgreementStore,
    ttl: int,
    clock: Clock,
) -> ManualDeploymentAgreementStore:
    return CachedManualDeploymentAgreementStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class ManualDeploymentAgreementQuery:
    """Selects manual deployment agreements. Empty fields match all."""

    unit: str
    min_starts_at: int
    statuses: list[str]
    limit: int

    def matches(self, item: ManualDeploymentAgreement) -> bool:
        if self.unit != "" and normalize(item.unit) != normalize(self.unit):
            return False
        if item.starts_at < self.min_starts_at:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[ManualDeploymentAgreement]) -> list[ManualDeploymentAgreement]:
        matched: list[ManualDeploymentAgreement] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_manual_deployment_agreements(
    store: ManualDeploymentAgreementStore,
    query: ManualDeploymentAgreementQuery,
) -> list[ManualDeploymentAgreement]:
    return query.apply(store.list())


class ManualDeploymentAgreementStep(Protocol):
    """One step of the manual deployment agreement calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: ManualDeploymentAgreement, value: float) -> float: ...


@dataclass
class UnitManualDeploymentAgreementAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by unit"

    def adjust(self, item: ManualDeploymentAgreement, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class CapManualDeploymentAgreementAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: ManualDeploymentAgreement, value: float) -> float:
        return min(value, self.cap)


@dataclass
class ManualDeploymentAgreementStartsAtOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus starts at times {self.weight}"

    def adjust(self, item: ManualDeploymentAgreement, value: float) -> float:
        return value + float(item.starts_at) * self.weight


@dataclass
class MinimumManualDeploymentAgreementAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: ManualDeploymentAgreement, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class TieredManualDeploymentAgreementAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: ManualDeploymentAgreement, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class ManualDeploymentAgreementEngine:
    """Runs the manual deployment agreement steps in order and keeps a trace of each."""

    steps: list[ManualDeploymentAgreementStep]
    trace: list[str]
    floor: float
    ceiling: float

    def run(self, item: ManualDeploymentAgreement) -> float:
        current = item.measured_value()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[ManualDeploymentAgreement]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.run(item)
        return results


def default_manual_deployment_agreement_engine() -> ManualDeploymentAgreementEngine:
    return ManualDeploymentAgreementEngine(
        steps=[UnitManualDeploymentAgreementAdjuster(factors={"central": 0.84, "south": 0.92}), CapManualDeploymentAgreementAdjuster(cap=40913.0), ManualDeploymentAgreementStartsAtOffsetAdjuster(weight=1.35), MinimumManualDeploymentAgreementAdjuster(minimum=35.7), TieredManualDeploymentAgreementAdjuster(bounds=[46.0, 1328.0], rates=[0.98, 0.86])],
        trace=[],
        floor=4.0,
        ceiling=38808.9,
    )


@dataclass
class ManualDeploymentAgreementView:
    """How screens and exports show a manual deployment agreement."""

    code: str
    title: str
    unit_text: str
    currency: str
    checksum: str
    segment: str
    dataset_id: str
    visible: str
    starts_at_text: str
    status_label: str


def to_manual_deployment_agreement_view(item: ManualDeploymentAgreement) -> ManualDeploymentAgreementView:
    return ManualDeploymentAgreementView(
        code=item.code,
        title=item.title,
        unit_text=item.unit,
        currency=item.currency,
        checksum=truncate(item.checksum, 64),
        segment=truncate(item.segment, 64),
        dataset_id=item.dataset_id,
        visible=f"{item.visible}",
        starts_at_text=str(item.starts_at),
        status_label=f"{item.status}".upper(),
    )


def to_manual_deployment_agreement_views(
    items: list[ManualDeploymentAgreement],
) -> list[ManualDeploymentAgreementView]:
    views: list[ManualDeploymentAgreementView] = []
    for item in items:
        views.append(to_manual_deployment_agreement_view(item))
    return views


def sum_manual_deployment_agreement_view(view: ManualDeploymentAgreementView) -> float:
    parsed_starts_at = int(view.starts_at_text)
    return float(parsed_starts_at)


@dataclass
class ManualDeploymentAgreementCoordinator:
    """Moves manual deployment agreements through their life cycle and keeps a journal of what it did."""

    store: ManualDeploymentAgreementStore
    validator: ManualDeploymentAgreementValidator
    clock: Clock
    journal: list[str]
    engine: ManualDeploymentAgreementEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def submit(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"manual deployment agreement {code} not found")
        self.validator.require_valid(item)
        item.move_to(ManualDeploymentAgreementStatus.SCHEDULED)
        self.store.save(item)
        self._note(f"{code} is scheduled")

    def retire(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"manual deployment agreement {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(ManualDeploymentAgreementStatus.CANCELLED)
        self.store.save(item)
        self._note(f"{code} is cancelled: {reason}")

    def estimate(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"manual deployment agreement {code} not found")
        result = self.engine.run(item)
        self._note(f"{code} evaluated at {result}")
        return result

    def review_stale(self, cutoff: int) -> int:
        changed = 0
        for item in self.store.list():
            if item.is_terminal():
                continue
            if item.starts_at > cutoff:
                continue
            problems = self.validator.validate(item)
            if len(problems) == 0:
                continue
            self._note(f"{item.code} needs attention: {', '.join(problems)}")
            changed += 1
        return changed


def new_manual_deployment_agreement_coordinator(
    store: ManualDeploymentAgreementStore,
    clock: Clock,
) -> ManualDeploymentAgreementCoordinator:
    return ManualDeploymentAgreementCoordinator(
        store=store,
        validator=default_manual_deployment_agreement_validator(),
        clock=clock,
        journal=[],
        engine=default_manual_deployment_agreement_engine(),
    )


def merge_manual_deployment_agreement_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def probe_manual_deployment_agreement() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("manual-deployment-agreement")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 5)
    except ValueError:
        return -1
    calls += used
    return calls

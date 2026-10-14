"""Weighted evaluation slots: the record, its validation rules, stores, views, workflow, policies, and what it derives
from other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.mlops.deployment.cycle.capped_deployment_cycle import CappedDeploymentCycle
from acme_data.domains.mlops.deployment.cycle.strict_deployment_budget import classify_strict_deployment_budget
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.numbers import round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize, truncate


class WeightedEvaluationSlotStatus(StrEnum):
    """Where a weighted evaluation slot is in its life cycle."""

    PROPOSED = "proposed"
    APPROVED = "approved"
    REJECTED = "rejected"
    WITHDRAWN = "withdrawn"


@dataclass
class WeightedEvaluationSlot:
    """The record of a weighted evaluation slot and its current status."""

    code: str
    label: str
    duration_minutes: int
    notes: str
    source: str
    amount: float
    segment: str
    accuracy: float
    dataset_id: str
    title: str
    status: WeightedEvaluationSlotStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case WeightedEvaluationSlotStatus.WITHDRAWN:
                return True
        return False

    def can_move_to(self, next_: WeightedEvaluationSlotStatus) -> bool:
        match self.status:
            case WeightedEvaluationSlotStatus.PROPOSED:
                match next_:
                    case WeightedEvaluationSlotStatus.APPROVED | WeightedEvaluationSlotStatus.WITHDRAWN:
                        return True
                return False
            case WeightedEvaluationSlotStatus.APPROVED:
                return next_ == WeightedEvaluationSlotStatus.REJECTED or next_ == WeightedEvaluationSlotStatus.WITHDRAWN
            case WeightedEvaluationSlotStatus.REJECTED:
                match next_:
                    case WeightedEvaluationSlotStatus.WITHDRAWN:
                        return True
                return False
        return False

    def move_to(self, next_: WeightedEvaluationSlotStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"weighted evaluation slot {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{'weighted evaluation slot'} {self.code}"

    def projected_value(self) -> float:
        return round(self.amount + self.accuracy, 2)

    def copy(self) -> WeightedEvaluationSlot:
        return WeightedEvaluationSlot(
            code=self.code,
            label=self.label,
            duration_minutes=self.duration_minutes,
            notes=self.notes,
            source=self.source,
            amount=self.amount,
            segment=self.segment,
            accuracy=self.accuracy,
            dataset_id=self.dataset_id,
            title=self.title,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.source)


def new_weighted_evaluation_slot(code: str, label: str) -> WeightedEvaluationSlot:
    """Starts a weighted evaluation slot in status proposed."""
    return WeightedEvaluationSlot(
        code=code,
        label=label,
        duration_minutes=0,
        notes="",
        source="",
        amount=0.0,
        segment="",
        accuracy=0.0,
        dataset_id="",
        title="",
        status=WeightedEvaluationSlotStatus.PROPOSED,
    )


class WeightedEvaluationSlotRule(Protocol):
    """A rule a weighted evaluation slot must pass. Check returns its problems, or none."""

    def check(self, item: WeightedEvaluationSlot) -> list[str]: ...


@dataclass
class WeightedEvaluationSlotRequiredSourceRule:
    message: str

    def check(self, item: WeightedEvaluationSlot) -> list[str]:
        if item.source.strip() == "":
            return [self.message]
        return []


@dataclass
class WeightedEvaluationSlotAmountRangeRule:
    min: float
    max: float

    def check(self, item: WeightedEvaluationSlot) -> list[str]:
        value = item.amount
        problems: list[str] = []
        if value < self.min:
            problems.append(f"amount {value} is below {self.min}")
        if value > self.max:
            problems.append(f"amount {value} is above {self.max}")
        return problems


@dataclass
class WeightedEvaluationSlotAllowedDatasetIdRule:
    allowed: list[str]

    def check(self, item: WeightedEvaluationSlot) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.dataset_id) in self.allowed:
            return [f"dataset id {item.dataset_id} is stale"]
        return []


@dataclass
class WeightedEvaluationSlotValidator:
    """Runs every rule of a weighted evaluation slot."""

    rules: list[WeightedEvaluationSlotRule]

    def validate(self, item: WeightedEvaluationSlot) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: WeightedEvaluationSlot) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[WeightedEvaluationSlot]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_weighted_evaluation_slot_validator() -> WeightedEvaluationSlotValidator:
    return WeightedEvaluationSlotValidator(
        rules=[WeightedEvaluationSlotRequiredSourceRule(message="weighted evaluation slot needs this field"), WeightedEvaluationSlotAmountRangeRule(min=5.0, max=780.1), WeightedEvaluationSlotAllowedDatasetIdRule(allowed=["batched", "rolling", "batched"])],
    )


class WeightedEvaluationSlotStore(Protocol):
    """Keeps weighted evaluation slots by code."""

    def find(self, code: str) -> WeightedEvaluationSlot | None: ...

    def save(self, item: WeightedEvaluationSlot) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[WeightedEvaluationSlot]: ...


@dataclass
class MemoryWeightedEvaluationSlotStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, WeightedEvaluationSlot]
    order: list[str]

    def find(self, code: str) -> WeightedEvaluationSlot | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: WeightedEvaluationSlot) -> None:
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

    def list(self) -> list[WeightedEvaluationSlot]:
        out: list[WeightedEvaluationSlot] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_weighted_evaluation_slot_store() -> WeightedEvaluationSlotStore:
    return MemoryWeightedEvaluationSlotStore(items={}, order=[])


@dataclass
class CachedWeightedEvaluationSlotStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryWeightedEvaluationSlotStore
    entries: dict[str, WeightedEvaluationSlot]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> WeightedEvaluationSlot | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> WeightedEvaluationSlot | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: WeightedEvaluationSlot) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[WeightedEvaluationSlot]:
        return self.inner.list()


def new_cached_weighted_evaluation_slot_store(
    inner: MemoryWeightedEvaluationSlotStore,
    ttl: int,
    clock: Clock,
) -> WeightedEvaluationSlotStore:
    return CachedWeightedEvaluationSlotStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class WeightedEvaluationSlotQuery:
    """Selects weighted evaluation slots. Empty fields match all."""

    source: str
    min_duration_minutes: int
    statuses: list[str]
    limit: int

    def matches(self, item: WeightedEvaluationSlot) -> bool:
        if self.source != "" and normalize(item.source) != normalize(self.source):
            return False
        if item.duration_minutes < self.min_duration_minutes:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[WeightedEvaluationSlot]) -> list[WeightedEvaluationSlot]:
        matched: list[WeightedEvaluationSlot] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_weighted_evaluation_slots(
    store: WeightedEvaluationSlotStore,
    query: WeightedEvaluationSlotQuery,
) -> list[WeightedEvaluationSlot]:
    return query.apply(store.list())


@dataclass
class WeightedEvaluationSlotView:
    """How screens and exports show a weighted evaluation slot."""

    code_text: str
    label_text: str
    duration_minutes: str
    notes: str
    source: str
    amount: str
    segment: str
    accuracy: str
    dataset_id_text: str
    title: str
    status_label: str


def to_weighted_evaluation_slot_view(item: WeightedEvaluationSlot) -> WeightedEvaluationSlotView:
    return WeightedEvaluationSlotView(
        code_text=truncate(item.code, 40),
        label_text=truncate(item.label, 120),
        duration_minutes=str(item.duration_minutes),
        notes=item.notes,
        source=item.source,
        amount=format(item.amount, ".2f"),
        segment=truncate(item.segment, 80),
        accuracy=format(item.accuracy, ".2f"),
        dataset_id_text=item.dataset_id,
        title=item.title,
        status_label=f"{item.status}".upper(),
    )


def to_weighted_evaluation_slot_views(items: list[WeightedEvaluationSlot]) -> list[WeightedEvaluationSlotView]:
    views: list[WeightedEvaluationSlotView] = []
    for item in items:
        views.append(to_weighted_evaluation_slot_view(item))
    return views


def sum_weighted_evaluation_slot_view(view: WeightedEvaluationSlotView) -> float:
    parsed_duration_minutes = int(view.duration_minutes)
    parsed_amount = float(view.amount)
    parsed_accuracy = float(view.accuracy)
    return float(parsed_duration_minutes) + parsed_amount + parsed_accuracy


@dataclass
class WeightedEvaluationSlotService:
    """Moves weighted evaluation slots through their life cycle and keeps a journal of what it did."""

    store: WeightedEvaluationSlotStore
    validator: WeightedEvaluationSlotValidator
    clock: Clock
    journal: list[str]

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def open(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"weighted evaluation slot {code} not found")
        self.validator.require_valid(item)
        item.move_to(WeightedEvaluationSlotStatus.APPROVED)
        self.store.save(item)
        self._note(f"{code} is approved")

    def retire(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"weighted evaluation slot {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(WeightedEvaluationSlotStatus.WITHDRAWN)
        self.store.save(item)
        self._note(f"{code} is withdrawn: {reason}")

    def scan(self, cutoff: int) -> int:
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


def new_weighted_evaluation_slot_service(
    store: WeightedEvaluationSlotStore,
    clock: Clock,
) -> WeightedEvaluationSlotService:
    return WeightedEvaluationSlotService(
        store=store,
        validator=default_weighted_evaluation_slot_validator(),
        clock=clock,
        journal=[],
    )


def weighted_evaluation_slot_bucket(value: float) -> str:
    lower = round_to(value - 25.0, 50.0)
    return f"{lower}-{lower + 50.0}"


def probe_weighted_evaluation_slot() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("weighted-evaluation-slot")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 2)
    except ValueError:
        return -1
    calls += used
    return calls


def normalize_weighted_evaluation_slot_code(code: str) -> str:
    """Puts a weighted evaluation slot code in its canonical WES- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("WES-"):
        return clean
    return f"WES-{clean.replace(' ', '-')}"


def summarize_capped_deployment_cycles_for_slot(items: list[CappedDeploymentCycle]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.net_exposure()
    return totals


def derive_weighted_evaluation_slots_from_cycle(items: list[CappedDeploymentCycle]) -> list[WeightedEvaluationSlot]:
    out: list[WeightedEvaluationSlot] = []
    for item in items:
        derived = new_weighted_evaluation_slot(item.code + "-copy", item.label())
        out.append(derived)
    return out


def derive_weighted_evaluation_slot(item: WeightedEvaluationSlot) -> str:
    return classify_strict_deployment_budget(item.projected_value())

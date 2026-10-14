"""Batched consent assignments: the record, its validation rules, stores, calculation, views, reports, workflow,
policies, and what it derives from other records.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.governance.masking_rule.manifests.masking_rule_template import (
    MaskingRuleTemplate,
    classify_masking_rule_template,
)
from acme_data.domains.governance.retention.allocation.capped_retention_target import CappedRetentionTarget
from acme_data.domains.governance.retention.allocation.retention_profile import retention_profile_weight
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take, unique_strings
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp, percent
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class BatchedConsentAssignmentStatus(StrEnum):
    """Where a batched consent assignment is in its life cycle."""

    NEW = "new"
    QUEUED = "queued"
    RUNNING = "running"
    DONE = "done"
    FAILED = "failed"


@dataclass
class BatchedConsentAssignment:
    """One batched consent assignment, with what the planners need to act on it."""

    code: str
    label: str
    quantity: int
    budget: float
    accuracy: float
    updated_at: int
    status: BatchedConsentAssignmentStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case BatchedConsentAssignmentStatus.FAILED:
                return True
        return False

    def can_move_to(self, next_: BatchedConsentAssignmentStatus) -> bool:
        match self.status:
            case BatchedConsentAssignmentStatus.NEW:
                return next_ == BatchedConsentAssignmentStatus.DONE
            case BatchedConsentAssignmentStatus.QUEUED:
                return next_ == BatchedConsentAssignmentStatus.RUNNING or next_ == BatchedConsentAssignmentStatus.FAILED
            case BatchedConsentAssignmentStatus.RUNNING:
                return next_ == BatchedConsentAssignmentStatus.FAILED
            case BatchedConsentAssignmentStatus.DONE:
                match next_:
                    case BatchedConsentAssignmentStatus.FAILED:
                        return True
                return False
        return False

    def move_to(self, next_: BatchedConsentAssignmentStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"batched consent assignment {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.updated_at = int(time.time())

    def display_label(self) -> str:
        return f"{self.code}: {self.label}"

    def effective_value(self) -> float:
        return round(self.accuracy + float(self.quantity), 2)

    def copy(self) -> BatchedConsentAssignment:
        return BatchedConsentAssignment(
            code=self.code,
            label=self.label,
            quantity=self.quantity,
            budget=self.budget,
            accuracy=self.accuracy,
            updated_at=self.updated_at,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.label)


def new_batched_consent_assignment(code: str, label: str) -> BatchedConsentAssignment:
    """Starts a batched consent assignment in status new."""
    return BatchedConsentAssignment(
        code=code,
        label=label,
        quantity=0,
        budget=0.0,
        accuracy=0.0,
        updated_at=0,
        status=BatchedConsentAssignmentStatus.NEW,
    )


class BatchedConsentAssignmentRule(Protocol):
    """A rule a batched consent assignment must pass. Check returns its problems, or none."""

    def check(self, item: BatchedConsentAssignment) -> list[str]: ...


@dataclass
class BatchedConsentAssignmentBudgetRangeRule:
    min: float
    max: float

    def check(self, item: BatchedConsentAssignment) -> list[str]:
        value = item.budget
        problems: list[str] = []
        if value < self.min:
            problems.append(f"budget {value} is below {self.min}")
        if value > self.max:
            problems.append(f"budget {value} is above {self.max}")
        return problems


@dataclass
class BatchedConsentAssignmentRequiredCodeRule:
    message: str

    def check(self, item: BatchedConsentAssignment) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class BatchedConsentAssignmentQuantityRangeRule:
    min: int
    max: int

    def check(self, item: BatchedConsentAssignment) -> list[str]:
        value = item.quantity
        if value < self.min or value > self.max:
            return [f"quantity {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class BatchedConsentAssignmentCodeLengthRule:
    max_length: int

    def check(self, item: BatchedConsentAssignment) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class BatchedConsentAssignmentCodePrefixRule:
    prefix: str

    def check(self, item: BatchedConsentAssignment) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class BatchedConsentAssignmentValidator:
    """Runs every rule of a batched consent assignment."""

    rules: list[BatchedConsentAssignmentRule]

    def validate(self, item: BatchedConsentAssignment) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: BatchedConsentAssignment) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[BatchedConsentAssignment]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_batched_consent_assignment_validator() -> BatchedConsentAssignmentValidator:
    return BatchedConsentAssignmentValidator(
        rules=[BatchedConsentAssignmentBudgetRangeRule(min=3.7, max=492.0), BatchedConsentAssignmentRequiredCodeRule(message="batched consent assignment needs this field"), BatchedConsentAssignmentQuantityRangeRule(min=64, max=255), BatchedConsentAssignmentCodeLengthRule(max_length=64), BatchedConsentAssignmentCodePrefixRule(prefix="REF")],
    )


class BatchedConsentAssignmentStore(Protocol):
    """Keeps batched consent assignments by code."""

    def find(self, code: str) -> BatchedConsentAssignment | None: ...

    def save(self, item: BatchedConsentAssignment) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[BatchedConsentAssignment]: ...


@dataclass
class MemoryBatchedConsentAssignmentStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, BatchedConsentAssignment]
    order: list[str]

    def find(self, code: str) -> BatchedConsentAssignment | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: BatchedConsentAssignment) -> None:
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

    def list(self) -> list[BatchedConsentAssignment]:
        out: list[BatchedConsentAssignment] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_batched_consent_assignment_store() -> BatchedConsentAssignmentStore:
    return MemoryBatchedConsentAssignmentStore(items={}, order=[])


@dataclass
class CachedBatchedConsentAssignmentStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryBatchedConsentAssignmentStore
    entries: dict[str, BatchedConsentAssignment]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> BatchedConsentAssignment | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> BatchedConsentAssignment | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: BatchedConsentAssignment) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[BatchedConsentAssignment]:
        return self.inner.list()


def new_cached_batched_consent_assignment_store(
    inner: MemoryBatchedConsentAssignmentStore,
    ttl: int,
    clock: Clock,
) -> BatchedConsentAssignmentStore:
    return CachedBatchedConsentAssignmentStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class BatchedConsentAssignmentQuery:
    """Selects batched consent assignments. Empty fields match all."""

    label: str
    min_updated_at: int
    statuses: list[str]
    limit: int

    def matches(self, item: BatchedConsentAssignment) -> bool:
        if self.label != "" and normalize(item.label) != normalize(self.label):
            return False
        if item.updated_at < self.min_updated_at:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[BatchedConsentAssignment]) -> list[BatchedConsentAssignment]:
        matched: list[BatchedConsentAssignment] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_batched_consent_assignments(
    store: BatchedConsentAssignmentStore,
    query: BatchedConsentAssignmentQuery,
) -> list[BatchedConsentAssignment]:
    return query.apply(store.list())


class BatchedConsentAssignmentModifier(Protocol):
    """One step of the batched consent assignment calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: BatchedConsentAssignment, value: float) -> float: ...


@dataclass
class PercentBatchedConsentAssignmentAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: BatchedConsentAssignment, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class BatchedConsentAssignmentQuantityOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus quantity times {self.weight}"

    def adjust(self, item: BatchedConsentAssignment, value: float) -> float:
        return value + float(item.quantity) * self.weight


@dataclass
class FlaggedBatchedConsentAssignmentAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: BatchedConsentAssignment, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class BatchedConsentAssignmentEngine:
    """Runs the batched consent assignment steps in order and keeps a trace of each."""

    steps: list[BatchedConsentAssignmentModifier]
    trace: list[str]
    floor: float
    ceiling: float

    def price(self, item: BatchedConsentAssignment) -> float:
        current = item.effective_value()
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

    def evaluate_all(self, items: list[BatchedConsentAssignment]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.price(item)
        return results


def default_batched_consent_assignment_engine(flags: Registry) -> BatchedConsentAssignmentEngine:
    return BatchedConsentAssignmentEngine(
        steps=[PercentBatchedConsentAssignmentAdjuster(percent=17.6), BatchedConsentAssignmentQuantityOffsetAdjuster(weight=1.84), FlaggedBatchedConsentAssignmentAdjuster(flags=flags, flag="batched-consent-assignment-lenient", percent=-3.3)],
        trace=[],
        floor=4.5,
        ceiling=49901.1,
    )


@dataclass
class BatchedConsentAssignmentView:
    """How screens and exports show a batched consent assignment."""

    code_text: str
    label: str
    quantity: str
    budget: str
    accuracy: str
    updated_at_text: str
    status_label: str


def to_batched_consent_assignment_view(item: BatchedConsentAssignment) -> BatchedConsentAssignmentView:
    return BatchedConsentAssignmentView(
        code_text=item.code,
        label=truncate(item.label, 40),
        quantity=str(item.quantity),
        budget=format(item.budget, ".2f"),
        accuracy=format(item.accuracy, ".2f"),
        updated_at_text=str(item.updated_at),
        status_label=f"{item.status}".upper(),
    )


def to_batched_consent_assignment_views(
    items: list[BatchedConsentAssignment],
) -> list[BatchedConsentAssignmentView]:
    views: list[BatchedConsentAssignmentView] = []
    for item in items:
        views.append(to_batched_consent_assignment_view(item))
    return views


def sum_batched_consent_assignment_view(view: BatchedConsentAssignmentView) -> float:
    parsed_quantity = int(view.quantity)
    parsed_budget = float(view.budget)
    parsed_accuracy = float(view.accuracy)
    return float(parsed_quantity) + parsed_budget + parsed_accuracy


@dataclass
class BatchedConsentAssignmentReport:
    """Totals of batched consent assignments by label."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["label", "count", "total", "share"])
        grand = 0.0
        for key in sorted(self.totals):
            total = self.totals[key]
            grand += total
        for key in sorted(self.totals):
            total = self.totals[key]
            try:
                table.add_row(
                    [key, str(self.counts.get(key, 0)), format(total, ".2f"), f"{percent(total, grand)}%"],
                )
            except ValueError:
                continue
        return table.render()


def build_batched_consent_assignment_report(
    title: str,
    items: list[BatchedConsentAssignment],
    clock: Clock,
) -> BatchedConsentAssignmentReport:
    groups: dict[str, list[BatchedConsentAssignment]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[BatchedConsentAssignment] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.effective_value()), 2)
        counts[key] = len(members)
    return BatchedConsentAssignmentReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class BatchedConsentAssignmentService:
    """Moves batched consent assignments through their life cycle and keeps a journal of what it did."""

    store: BatchedConsentAssignmentStore
    validator: BatchedConsentAssignmentValidator
    clock: Clock
    journal: list[str]
    engine: BatchedConsentAssignmentEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def advance(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"batched consent assignment {code} not found")
        self.validator.require_valid(item)
        item.move_to(BatchedConsentAssignmentStatus.QUEUED)
        self.store.save(item)
        self._note(f"{code} is queued")

    def settle(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"batched consent assignment {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(BatchedConsentAssignmentStatus.FAILED)
        self.store.save(item)
        self._note(f"{code} is failed: {reason}")

    def estimate(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"batched consent assignment {code} not found")
        result = self.engine.price(item)
        self._note(f"{code} evaluated at {result}")
        return result

    def scan(self, cutoff: int) -> int:
        changed = 0
        for item in self.store.list():
            if item.is_terminal():
                continue
            if item.updated_at > cutoff:
                continue
            problems = self.validator.validate(item)
            if len(problems) == 0:
                continue
            self._note(f"{item.code} needs attention: {', '.join(problems)}")
            changed += 1
        return changed


def new_batched_consent_assignment_service(
    store: BatchedConsentAssignmentStore,
    clock: Clock,
    flags: Registry,
) -> BatchedConsentAssignmentService:
    return BatchedConsentAssignmentService(
        store=store,
        validator=default_batched_consent_assignment_validator(),
        clock=clock,
        journal=[],
        engine=default_batched_consent_assignment_engine(flags),
    )


def batched_consent_assignment_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 5)) * 2.33
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def probe_batched_consent_assignment() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("batched-consent-assignment")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 3)
    except ValueError:
        return -1
    calls += used
    return calls


def batched_consent_assignment_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 53164.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 53164.0:
            break
        spent += amount
        accepted += 1
    return accepted


def merge_batched_consent_assignment_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def summarize_capped_retention_targets_for_assignment(items: list[CappedRetentionTarget]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.effective_volume()
    return totals


def derive_batched_consent_assignments_from_target(
    items: list[CappedRetentionTarget],
) -> list[BatchedConsentAssignment]:
    out: list[BatchedConsentAssignment] = []
    for item in items:
        derived = new_batched_consent_assignment(item.code + "-draft", item.display_label())
        out.append(derived)
    return out


def reconcile_batched_consent_assignment(item: BatchedConsentAssignment) -> float:
    return retention_profile_weight(2, True)


def summarize_masking_rule_templates_for_assignment(items: list[MaskingRuleTemplate]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.projected_value()
    return totals


def derive_batched_consent_assignments_from_template(
    items: list[MaskingRuleTemplate],
) -> list[BatchedConsentAssignment]:
    out: list[BatchedConsentAssignment] = []
    for item in items:
        derived = new_batched_consent_assignment(item.code + "-next", item.display_label())
        out.append(derived)
    return out


def resolve_batched_consent_assignment(item: BatchedConsentAssignment) -> str:
    return classify_masking_rule_template(item.effective_value())

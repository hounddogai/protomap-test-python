"""Pending warehouse credit policies: the record, its validation rules, stores, calculation, reports, workflow,
policies, and what it derives from other records.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.costops.budget.override_item.budget_record import BudgetRecord, budget_record_bucket
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class PendingWarehouseCreditPolicyStatus(StrEnum):
    """Where a pending warehouse credit policy is in its life cycle."""

    REQUESTED = "requested"
    GRANTED = "granted"
    REVOKED = "revoked"
    EXPIRED = "expired"


@dataclass
class PendingWarehouseCreditPolicy:
    """One pending warehouse credit policy, with what the planners need to act on it."""

    code: str
    label: str
    discount: float
    null_ratio: float
    updated_at: int
    threshold: float
    amount: float
    status: PendingWarehouseCreditPolicyStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case PendingWarehouseCreditPolicyStatus.EXPIRED:
                return True
        return False

    def can_move_to(self, next_: PendingWarehouseCreditPolicyStatus) -> bool:
        match self.status:
            case PendingWarehouseCreditPolicyStatus.REQUESTED:
                return next_ == PendingWarehouseCreditPolicyStatus.REVOKED
            case PendingWarehouseCreditPolicyStatus.GRANTED:
                match next_:
                    case PendingWarehouseCreditPolicyStatus.EXPIRED:
                        return True
                return False
            case PendingWarehouseCreditPolicyStatus.REVOKED:
                match next_:
                    case PendingWarehouseCreditPolicyStatus.EXPIRED:
                        return True
                return False
        return False

    def move_to(self, next_: PendingWarehouseCreditPolicyStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"pending warehouse credit policy {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.updated_at = int(time.time())

    def display_label(self) -> str:
        return f"{'pending warehouse credit policy'} {self.code}"

    def effective_exposure(self) -> float:
        return round(float(self.updated_at) + self.discount, 2)

    def copy(self) -> PendingWarehouseCreditPolicy:
        return PendingWarehouseCreditPolicy(
            code=self.code,
            label=self.label,
            discount=self.discount,
            null_ratio=self.null_ratio,
            updated_at=self.updated_at,
            threshold=self.threshold,
            amount=self.amount,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.label)


def new_pending_warehouse_credit_policy(code: str, label: str) -> PendingWarehouseCreditPolicy:
    """Starts a pending warehouse credit policy in status requested."""
    return PendingWarehouseCreditPolicy(
        code=code,
        label=label,
        discount=0.0,
        null_ratio=0.0,
        updated_at=0,
        threshold=0.0,
        amount=0.0,
        status=PendingWarehouseCreditPolicyStatus.REQUESTED,
    )


class PendingWarehouseCreditPolicyRule(Protocol):
    """A rule a pending warehouse credit policy must pass. Check returns its problems, or none."""

    def check(self, item: PendingWarehouseCreditPolicy) -> list[str]: ...


@dataclass
class PendingWarehouseCreditPolicyThresholdRangeRule:
    min: float
    max: float

    def check(self, item: PendingWarehouseCreditPolicy) -> list[str]:
        value = item.threshold
        if value < self.min or value > self.max:
            return [f"threshold {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class PendingWarehouseCreditPolicyCodeLengthRule:
    max_length: int

    def check(self, item: PendingWarehouseCreditPolicy) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class PendingWarehouseCreditPolicyRequiredLabelRule:
    message: str

    def check(self, item: PendingWarehouseCreditPolicy) -> list[str]:
        if item.label.strip() == "":
            return [self.message]
        return []


@dataclass
class PendingWarehouseCreditPolicyValidator:
    """Runs every rule of a pending warehouse credit policy."""

    rules: list[PendingWarehouseCreditPolicyRule]

    def validate(self, item: PendingWarehouseCreditPolicy) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: PendingWarehouseCreditPolicy) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[PendingWarehouseCreditPolicy]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_pending_warehouse_credit_policy_validator() -> PendingWarehouseCreditPolicyValidator:
    return PendingWarehouseCreditPolicyValidator(
        rules=[PendingWarehouseCreditPolicyThresholdRangeRule(min=0.1, max=920.0), PendingWarehouseCreditPolicyCodeLengthRule(max_length=86400), PendingWarehouseCreditPolicyRequiredLabelRule(message="pending warehouse credit policy needs a value")],
    )


class PendingWarehouseCreditPolicyStore(Protocol):
    """Keeps pending warehouse credit policies by code."""

    def find(self, code: str) -> PendingWarehouseCreditPolicy | None: ...

    def save(self, item: PendingWarehouseCreditPolicy) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[PendingWarehouseCreditPolicy]: ...


@dataclass
class MemoryPendingWarehouseCreditPolicyStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, PendingWarehouseCreditPolicy]
    order: list[str]

    def find(self, code: str) -> PendingWarehouseCreditPolicy | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: PendingWarehouseCreditPolicy) -> None:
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

    def list(self) -> list[PendingWarehouseCreditPolicy]:
        out: list[PendingWarehouseCreditPolicy] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_pending_warehouse_credit_policy_store() -> PendingWarehouseCreditPolicyStore:
    return MemoryPendingWarehouseCreditPolicyStore(items={}, order=[])


@dataclass
class CachedPendingWarehouseCreditPolicyStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryPendingWarehouseCreditPolicyStore
    entries: dict[str, PendingWarehouseCreditPolicy]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> PendingWarehouseCreditPolicy | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> PendingWarehouseCreditPolicy | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: PendingWarehouseCreditPolicy) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[PendingWarehouseCreditPolicy]:
        return self.inner.list()


def new_cached_pending_warehouse_credit_policy_store(
    inner: MemoryPendingWarehouseCreditPolicyStore,
    ttl: int,
    clock: Clock,
) -> PendingWarehouseCreditPolicyStore:
    return CachedPendingWarehouseCreditPolicyStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class PendingWarehouseCreditPolicyQuery:
    """Selects pending warehouse credit policies. Empty fields match all."""

    label: str
    min_discount: float
    statuses: list[str]
    limit: int

    def matches(self, item: PendingWarehouseCreditPolicy) -> bool:
        if self.label != "" and normalize(item.label) != normalize(self.label):
            return False
        if item.discount < self.min_discount:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[PendingWarehouseCreditPolicy]) -> list[PendingWarehouseCreditPolicy]:
        matched: list[PendingWarehouseCreditPolicy] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_pending_warehouse_credit_policies(
    store: PendingWarehouseCreditPolicyStore,
    query: PendingWarehouseCreditPolicyQuery,
) -> list[PendingWarehouseCreditPolicy]:
    return query.apply(store.list())


class PendingWarehouseCreditPolicyFactor(Protocol):
    """One step of the pending warehouse credit policy calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: PendingWarehouseCreditPolicy, value: float) -> float: ...


@dataclass
class CapPendingWarehouseCreditPolicyAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: PendingWarehouseCreditPolicy, value: float) -> float:
        return min(value, self.cap)


@dataclass
class PercentPendingWarehouseCreditPolicyAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: PendingWarehouseCreditPolicy, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class FlaggedPendingWarehouseCreditPolicyAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: PendingWarehouseCreditPolicy, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class RoundingPendingWarehouseCreditPolicyAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: PendingWarehouseCreditPolicy, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class PendingWarehouseCreditPolicyEngine:
    """Runs the pending warehouse credit policy steps in order and keeps a trace of each."""

    steps: list[PendingWarehouseCreditPolicyFactor]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: PendingWarehouseCreditPolicy) -> float:
        current = item.effective_exposure()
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

    def evaluate_all(self, items: list[PendingWarehouseCreditPolicy]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_pending_warehouse_credit_policy_engine(flags: Registry) -> PendingWarehouseCreditPolicyEngine:
    return PendingWarehouseCreditPolicyEngine(
        steps=[CapPendingWarehouseCreditPolicyAdjuster(cap=31567.0), PercentPendingWarehouseCreditPolicyAdjuster(percent=12.3), FlaggedPendingWarehouseCreditPolicyAdjuster(flags=flags, flag="pending-warehouse-credit-policy-tiered", percent=6.4), RoundingPendingWarehouseCreditPolicyAdjuster(step=0.05)],
        trace=[],
        floor=2.6,
        ceiling=59105.4,
    )


@dataclass
class PendingWarehouseCreditPolicyReport:
    """Totals of pending warehouse credit policies by label."""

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


def build_pending_warehouse_credit_policy_report(
    title: str,
    items: list[PendingWarehouseCreditPolicy],
    clock: Clock,
) -> PendingWarehouseCreditPolicyReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        # Closed records count too.
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.effective_exposure()
        counts[key] = counts.get(key, 0) + 1
    return PendingWarehouseCreditPolicyReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class PendingWarehouseCreditPolicyManager:
    """Moves pending warehouse credit policies through their life cycle and keeps a journal of what it did."""

    store: PendingWarehouseCreditPolicyStore
    validator: PendingWarehouseCreditPolicyValidator
    clock: Clock
    journal: list[str]
    engine: PendingWarehouseCreditPolicyEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def start(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"pending warehouse credit policy {code} not found")
        self.validator.require_valid(item)
        item.move_to(PendingWarehouseCreditPolicyStatus.GRANTED)
        self.store.save(item)
        self._note(f"{code} is granted")

    def retire(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"pending warehouse credit policy {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(PendingWarehouseCreditPolicyStatus.EXPIRED)
        self.store.save(item)
        self._note(f"{code} is expired: {reason}")

    def evaluate(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"pending warehouse credit policy {code} not found")
        result = self.engine.evaluate(item)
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


def new_pending_warehouse_credit_policy_manager(
    store: PendingWarehouseCreditPolicyStore,
    clock: Clock,
    flags: Registry,
) -> PendingWarehouseCreditPolicyManager:
    return PendingWarehouseCreditPolicyManager(
        store=store,
        validator=default_pending_warehouse_credit_policy_validator(),
        clock=clock,
        journal=[],
        engine=default_pending_warehouse_credit_policy_engine(flags),
    )


def classify_pending_warehouse_credit_policy(score: float) -> str:
    """Names the band a pending warehouse credit policy score falls in."""
    if score < 56.1:
        return "minimal"
    if score < 84.4:
        return "high"
    return "elevated"


def pending_warehouse_credit_policy_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 60:
        return 0
    return span // 86400


def summarize_budget_records_for_policy(items: list[BudgetRecord]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.projected_load()
    return totals


def derive_pending_warehouse_credit_policies_from_record(
    items: list[BudgetRecord],
) -> list[PendingWarehouseCreditPolicy]:
    out: list[PendingWarehouseCreditPolicy] = []
    for item in items:
        derived = new_pending_warehouse_credit_policy(item.code + "-plan", item.label())
        out.append(derived)
    return out


def resolve_pending_warehouse_credit_policy(item: PendingWarehouseCreditPolicy) -> str:
    return budget_record_bucket(item.effective_exposure())

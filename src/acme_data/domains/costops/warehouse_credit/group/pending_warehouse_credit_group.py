"""Pending warehouse credit groups: the record, its validation rules, stores, calculation, views, reports, workflow,
policies, and what it derives from other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.costops.chargeback.plan.primary_chargeback_plan import (
    PrimaryChargebackPlan,
    primary_chargeback_plan_weight,
)
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take, unique_strings
from acme_data.kit.numbers import percent, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class PendingWarehouseCreditGroupStatus(StrEnum):
    """Where a pending warehouse credit group is in its life cycle."""

    CREATED = "created"
    VALIDATED = "validated"
    PUBLISHED = "published"
    RETIRED = "retired"


@dataclass
class PendingWarehouseCreditGroup:
    """A pending warehouse credit group. Its code is unique within a tenant."""

    code: str
    label: str
    score: float
    checksum: str
    cost: float
    status: PendingWarehouseCreditGroupStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case PendingWarehouseCreditGroupStatus.RETIRED:
                return True
        return False

    def can_move_to(self, next_: PendingWarehouseCreditGroupStatus) -> bool:
        match self.status:
            case PendingWarehouseCreditGroupStatus.CREATED:
                match next_:
                    case PendingWarehouseCreditGroupStatus.PUBLISHED | PendingWarehouseCreditGroupStatus.RETIRED:
                        return True
                return False
            case PendingWarehouseCreditGroupStatus.VALIDATED:
                match next_:
                    case PendingWarehouseCreditGroupStatus.PUBLISHED | PendingWarehouseCreditGroupStatus.RETIRED:
                        return True
                return False
            case PendingWarehouseCreditGroupStatus.PUBLISHED:
                match next_:
                    case PendingWarehouseCreditGroupStatus.RETIRED:
                        return True
                return False
        return False

    def move_to(self, next_: PendingWarehouseCreditGroupStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"pending warehouse credit group {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{'pending warehouse credit group'} {self.code}"

    def projected_load(self) -> float:
        return round(self.cost + self.score, 2)

    def copy(self) -> PendingWarehouseCreditGroup:
        return PendingWarehouseCreditGroup(
            code=self.code,
            label=self.label,
            score=self.score,
            checksum=self.checksum,
            cost=self.cost,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.label)


def new_pending_warehouse_credit_group(code: str, label: str) -> PendingWarehouseCreditGroup:
    """Starts a pending warehouse credit group in status created."""
    return PendingWarehouseCreditGroup(
        code=code,
        label=label,
        score=0.0,
        checksum="",
        cost=0.0,
        status=PendingWarehouseCreditGroupStatus.CREATED,
    )


class PendingWarehouseCreditGroupRule(Protocol):
    """A rule a pending warehouse credit group must pass. Check returns its problems, or none."""

    def check(self, item: PendingWarehouseCreditGroup) -> list[str]: ...


@dataclass
class PendingWarehouseCreditGroupRequiredCodeRule:
    message: str

    def check(self, item: PendingWarehouseCreditGroup) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class PendingWarehouseCreditGroupLabelLengthRule:
    max_length: int

    def check(self, item: PendingWarehouseCreditGroup) -> list[str]:
        size = len(item.label)
        if size > self.max_length:
            return [f"label is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class PendingWarehouseCreditGroupRequiredChecksumRule:
    message: str

    def check(self, item: PendingWarehouseCreditGroup) -> list[str]:
        if item.checksum.strip() == "":
            return [self.message]
        return []


@dataclass
class PendingWarehouseCreditGroupValidator:
    """Runs every rule of a pending warehouse credit group."""

    rules: list[PendingWarehouseCreditGroupRule]

    def validate(self, item: PendingWarehouseCreditGroup) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: PendingWarehouseCreditGroup) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[PendingWarehouseCreditGroup]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_pending_warehouse_credit_group_validator() -> PendingWarehouseCreditGroupValidator:
    return PendingWarehouseCreditGroupValidator(
        rules=[PendingWarehouseCreditGroupRequiredCodeRule(message="pending warehouse credit group needs an entry"), PendingWarehouseCreditGroupLabelLengthRule(max_length=120), PendingWarehouseCreditGroupRequiredChecksumRule(message="pending warehouse credit group needs a value")],
    )


class PendingWarehouseCreditGroupStore(Protocol):
    """Keeps pending warehouse credit groups by code."""

    def find(self, code: str) -> PendingWarehouseCreditGroup | None: ...

    def save(self, item: PendingWarehouseCreditGroup) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[PendingWarehouseCreditGroup]: ...


@dataclass
class MemoryPendingWarehouseCreditGroupStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, PendingWarehouseCreditGroup]
    order: list[str]

    def find(self, code: str) -> PendingWarehouseCreditGroup | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: PendingWarehouseCreditGroup) -> None:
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

    def list(self) -> list[PendingWarehouseCreditGroup]:
        out: list[PendingWarehouseCreditGroup] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_pending_warehouse_credit_group_store() -> PendingWarehouseCreditGroupStore:
    return MemoryPendingWarehouseCreditGroupStore(items={}, order=[])


@dataclass
class CachedPendingWarehouseCreditGroupStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryPendingWarehouseCreditGroupStore
    entries: dict[str, PendingWarehouseCreditGroup]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> PendingWarehouseCreditGroup | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> PendingWarehouseCreditGroup | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: PendingWarehouseCreditGroup) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[PendingWarehouseCreditGroup]:
        return self.inner.list()


def new_cached_pending_warehouse_credit_group_store(
    inner: MemoryPendingWarehouseCreditGroupStore,
    ttl: int,
    clock: Clock,
) -> PendingWarehouseCreditGroupStore:
    return CachedPendingWarehouseCreditGroupStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class PendingWarehouseCreditGroupQuery:
    """Selects pending warehouse credit groups. Empty fields match all."""

    label: str
    min_score: float
    statuses: list[str]
    limit: int

    def matches(self, item: PendingWarehouseCreditGroup) -> bool:
        if self.label != "" and normalize(item.label) != normalize(self.label):
            return False
        if item.score < self.min_score:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[PendingWarehouseCreditGroup]) -> list[PendingWarehouseCreditGroup]:
        matched: list[PendingWarehouseCreditGroup] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_pending_warehouse_credit_groups(
    store: PendingWarehouseCreditGroupStore,
    query: PendingWarehouseCreditGroupQuery,
) -> list[PendingWarehouseCreditGroup]:
    return query.apply(store.list())


class PendingWarehouseCreditGroupAdjuster(Protocol):
    """One step of the pending warehouse credit group calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: PendingWarehouseCreditGroup, value: float) -> float: ...


@dataclass
class LabelPendingWarehouseCreditGroupAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by label"

    def adjust(self, item: PendingWarehouseCreditGroup, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class RoundingPendingWarehouseCreditGroupAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: PendingWarehouseCreditGroup, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class CapPendingWarehouseCreditGroupAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: PendingWarehouseCreditGroup, value: float) -> float:
        return min(value, self.cap)


@dataclass
class PendingWarehouseCreditGroupScoreOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus score times {self.weight}"

    def adjust(self, item: PendingWarehouseCreditGroup, value: float) -> float:
        return value + item.score * self.weight


@dataclass
class PendingWarehouseCreditGroupEngine:
    """Runs the pending warehouse credit group steps in order and keeps a trace of each."""

    steps: list[PendingWarehouseCreditGroupAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def compute(self, item: PendingWarehouseCreditGroup) -> float:
        current = item.projected_load()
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

    def evaluate_all(self, items: list[PendingWarehouseCreditGroup]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.compute(item)
        return results


def default_pending_warehouse_credit_group_engine() -> PendingWarehouseCreditGroupEngine:
    return PendingWarehouseCreditGroupEngine(
        steps=[LabelPendingWarehouseCreditGroupAdjuster(factors={"north": 1.28}), RoundingPendingWarehouseCreditGroupAdjuster(step=0.5), CapPendingWarehouseCreditGroupAdjuster(cap=6372.0), PendingWarehouseCreditGroupScoreOffsetAdjuster(weight=0.29)],
        trace=[],
        floor=4.3,
        ceiling=58905.1,
    )


@dataclass
class PendingWarehouseCreditGroupView:
    """How screens and exports show a pending warehouse credit group."""

    code: str
    label: str
    score: str
    checksum: str
    cost: str
    status_label: str


def to_pending_warehouse_credit_group_view(item: PendingWarehouseCreditGroup) -> PendingWarehouseCreditGroupView:
    return PendingWarehouseCreditGroupView(
        code=item.code,
        label=item.label,
        score=format(item.score, ".2f"),
        checksum=item.checksum,
        cost=format(item.cost, ".2f"),
        status_label=f"{item.status}".upper(),
    )


def to_pending_warehouse_credit_group_views(
    items: list[PendingWarehouseCreditGroup],
) -> list[PendingWarehouseCreditGroupView]:
    views: list[PendingWarehouseCreditGroupView] = []
    for item in items:
        views.append(to_pending_warehouse_credit_group_view(item))
    return views


def sum_pending_warehouse_credit_group_view(view: PendingWarehouseCreditGroupView) -> float:
    parsed_score = float(view.score)
    parsed_cost = float(view.cost)
    return parsed_score + parsed_cost


@dataclass
class PendingWarehouseCreditGroupReport:
    """Totals of pending warehouse credit groups by label."""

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


def build_pending_warehouse_credit_group_report(
    title: str,
    items: list[PendingWarehouseCreditGroup],
    clock: Clock,
) -> PendingWarehouseCreditGroupReport:
    groups: dict[str, list[PendingWarehouseCreditGroup]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[PendingWarehouseCreditGroup] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.projected_load()), 2)
        counts[key] = len(members)
    return PendingWarehouseCreditGroupReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class PendingWarehouseCreditGroupDesk:
    """Moves pending warehouse credit groups through their life cycle and keeps a journal of what it did."""

    store: PendingWarehouseCreditGroupStore
    validator: PendingWarehouseCreditGroupValidator
    clock: Clock
    journal: list[str]
    engine: PendingWarehouseCreditGroupEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def start(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"pending warehouse credit group {code} not found")
        self.validator.require_valid(item)
        item.move_to(PendingWarehouseCreditGroupStatus.VALIDATED)
        self.store.save(item)
        self._note(f"{code} is validated")

    def close(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"pending warehouse credit group {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(PendingWarehouseCreditGroupStatus.RETIRED)
        self.store.save(item)
        self._note(f"{code} is retired: {reason}")

    def quote(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"pending warehouse credit group {code} not found")
        result = self.engine.compute(item)
        self._note(f"{code} evaluated at {result}")
        return result

    def audit(self, cutoff: int) -> int:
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


def new_pending_warehouse_credit_group_desk(
    store: PendingWarehouseCreditGroupStore,
    clock: Clock,
) -> PendingWarehouseCreditGroupDesk:
    return PendingWarehouseCreditGroupDesk(
        store=store,
        validator=default_pending_warehouse_credit_group_validator(),
        clock=clock,
        journal=[],
        engine=default_pending_warehouse_credit_group_engine(),
    )


def merge_pending_warehouse_credit_group_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def pending_warehouse_credit_group_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 35989.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 35989.0:
            break
        spent += amount
        accepted += 1
    return accepted


def normalize_pending_warehouse_credit_group_code(code: str) -> str:
    """Puts a pending warehouse credit group code in its canonical PWCG- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("PWCG-"):
        return clean
    return f"PWCG-{clean.replace(' ', '-')}"


def probe_pending_warehouse_credit_group() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("pending-warehouse-credit-group")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 4)
    except ValueError:
        return -1
    calls += used
    return calls


def summarize_primary_chargeback_plans_for_group(items: list[PrimaryChargebackPlan]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.effective_volume()
    return totals


def derive_pending_warehouse_credit_groups_from_plan(
    items: list[PrimaryChargebackPlan],
) -> list[PendingWarehouseCreditGroup]:
    out: list[PendingWarehouseCreditGroup] = []
    for item in items:
        derived = new_pending_warehouse_credit_group(item.code + "-draft", item.label())
        out.append(derived)
    return out


def compute_pending_warehouse_credit_group(item: PendingWarehouseCreditGroup) -> float:
    return primary_chargeback_plan_weight(5, True)

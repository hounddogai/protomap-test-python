"""Pending experiment groups: the record, its validation rules, stores, reports, workflow, policies, and what it
derives from other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.experimentation.metric.proposal.adaptive_metric_proposal import (
    adaptive_metric_proposal_weight,
)
from acme_data.domains.experimentation.metric.proposal.regional_metric_allocation import RegionalMetricAllocation
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take, unique_strings
from acme_data.kit.numbers import percent
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class PendingExperimentGroupStatus(StrEnum):
    """Where a pending experiment group is in its life cycle."""

    IDLE = "idle"
    WARMING = "warming"
    READY = "ready"
    DRAINING = "draining"
    STOPPED = "stopped"


@dataclass
class PendingExperimentGroup:
    """A pending experiment group. Its code is unique within a tenant."""

    code: str
    label: str
    archived: bool
    description: str
    currency: str
    sequence: int
    discount: float
    floor_value: float
    status: PendingExperimentGroupStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case PendingExperimentGroupStatus.STOPPED:
                return True
        return False

    def can_move_to(self, next_: PendingExperimentGroupStatus) -> bool:
        match self.status:
            case PendingExperimentGroupStatus.IDLE:
                match next_:
                    case PendingExperimentGroupStatus.READY | PendingExperimentGroupStatus.STOPPED:
                        return True
                return False
            case PendingExperimentGroupStatus.WARMING:
                return next_ == PendingExperimentGroupStatus.READY or next_ == PendingExperimentGroupStatus.STOPPED
            case PendingExperimentGroupStatus.READY:
                return next_ == PendingExperimentGroupStatus.STOPPED
            case PendingExperimentGroupStatus.DRAINING:
                return next_ == PendingExperimentGroupStatus.STOPPED
        return False

    def move_to(self, next_: PendingExperimentGroupStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"pending experiment group {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{self.code} / {self.label}"

    def adjusted_total(self) -> float:
        return round(self.discount * self.floor_value, 2)

    def copy(self) -> PendingExperimentGroup:
        return PendingExperimentGroup(
            code=self.code,
            label=self.label,
            archived=self.archived,
            description=self.description,
            currency=self.currency,
            sequence=self.sequence,
            discount=self.discount,
            floor_value=self.floor_value,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.label)


def new_pending_experiment_group(code: str, label: str) -> PendingExperimentGroup:
    """Starts a pending experiment group in status idle."""
    return PendingExperimentGroup(
        code=code,
        label=label,
        archived=False,
        description="",
        currency="",
        sequence=0,
        discount=0.0,
        floor_value=0.0,
        status=PendingExperimentGroupStatus.IDLE,
    )


class PendingExperimentGroupRule(Protocol):
    """A rule a pending experiment group must pass. Check returns its problems, or none."""

    def check(self, item: PendingExperimentGroup) -> list[str]: ...


@dataclass
class PendingExperimentGroupFloorValueRangeRule:
    min: float
    max: float

    def check(self, item: PendingExperimentGroup) -> list[str]:
        value = item.floor_value
        if value < self.min or value > self.max:
            return [f"floor value {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class PendingExperimentGroupRequiredCurrencyRule:
    message: str

    def check(self, item: PendingExperimentGroup) -> list[str]:
        if item.currency.strip() == "":
            return [self.message]
        return []


@dataclass
class PendingExperimentGroupRequiredDescriptionRule:
    message: str

    def check(self, item: PendingExperimentGroup) -> list[str]:
        if item.description.strip() == "":
            return [self.message]
        return []


@dataclass
class PendingExperimentGroupCodePrefixRule:
    prefix: str

    def check(self, item: PendingExperimentGroup) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class PendingExperimentGroupRequiredCodeRule:
    message: str

    def check(self, item: PendingExperimentGroup) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class PendingExperimentGroupCurrencyLengthRule:
    max_length: int

    def check(self, item: PendingExperimentGroup) -> list[str]:
        size = len(item.currency)
        if size > self.max_length:
            return [f"currency is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class PendingExperimentGroupValidator:
    """Runs every rule of a pending experiment group."""

    rules: list[PendingExperimentGroupRule]

    def validate(self, item: PendingExperimentGroup) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: PendingExperimentGroup) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[PendingExperimentGroup]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_pending_experiment_group_validator() -> PendingExperimentGroupValidator:
    return PendingExperimentGroupValidator(
        rules=[PendingExperimentGroupFloorValueRangeRule(min=6.8, max=4144.9), PendingExperimentGroupRequiredCurrencyRule(message="pending experiment group needs this field"), PendingExperimentGroupRequiredDescriptionRule(message="pending experiment group needs an entry"), PendingExperimentGroupCodePrefixRule(prefix="OPS"), PendingExperimentGroupRequiredCodeRule(message="pending experiment group needs this field"), PendingExperimentGroupCurrencyLengthRule(max_length=120)],
    )


class PendingExperimentGroupStore(Protocol):
    """Keeps pending experiment groups by code."""

    def find(self, code: str) -> PendingExperimentGroup | None: ...

    def save(self, item: PendingExperimentGroup) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[PendingExperimentGroup]: ...


@dataclass
class MemoryPendingExperimentGroupStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, PendingExperimentGroup]
    order: list[str]

    def find(self, code: str) -> PendingExperimentGroup | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: PendingExperimentGroup) -> None:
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

    def list(self) -> list[PendingExperimentGroup]:
        out: list[PendingExperimentGroup] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_pending_experiment_group_store() -> PendingExperimentGroupStore:
    return MemoryPendingExperimentGroupStore(items={}, order=[])


@dataclass
class CachedPendingExperimentGroupStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryPendingExperimentGroupStore
    entries: dict[str, PendingExperimentGroup]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> PendingExperimentGroup | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> PendingExperimentGroup | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: PendingExperimentGroup) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[PendingExperimentGroup]:
        return self.inner.list()


def new_cached_pending_experiment_group_store(
    inner: MemoryPendingExperimentGroupStore,
    ttl: int,
    clock: Clock,
) -> PendingExperimentGroupStore:
    return CachedPendingExperimentGroupStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class PendingExperimentGroupQuery:
    """Selects pending experiment groups. Empty fields match all."""

    label: str
    min_floor_value: float
    statuses: list[str]
    limit: int

    def matches(self, item: PendingExperimentGroup) -> bool:
        if self.label != "" and normalize(item.label) != normalize(self.label):
            return False
        if item.floor_value < self.min_floor_value:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[PendingExperimentGroup]) -> list[PendingExperimentGroup]:
        matched: list[PendingExperimentGroup] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_pending_experiment_groups(
    store: PendingExperimentGroupStore,
    query: PendingExperimentGroupQuery,
) -> list[PendingExperimentGroup]:
    return query.apply(store.list())


@dataclass
class PendingExperimentGroupReport:
    """Totals of pending experiment groups by label."""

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


def build_pending_experiment_group_report(
    title: str,
    items: list[PendingExperimentGroup],
    clock: Clock,
) -> PendingExperimentGroupReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        # Closed records count too.
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.adjusted_total()
        counts[key] = counts.get(key, 0) + 1
    return PendingExperimentGroupReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class PendingExperimentGroupDesk:
    """Moves pending experiment groups through their life cycle and keeps a journal of what it did."""

    store: PendingExperimentGroupStore
    validator: PendingExperimentGroupValidator
    clock: Clock
    journal: list[str]

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def submit(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"pending experiment group {code} not found")
        self.validator.require_valid(item)
        item.move_to(PendingExperimentGroupStatus.WARMING)
        self.store.save(item)
        self._note(f"{code} is warming")

    def settle(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"pending experiment group {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(PendingExperimentGroupStatus.STOPPED)
        self.store.save(item)
        self._note(f"{code} is stopped: {reason}")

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


def new_pending_experiment_group_desk(
    store: PendingExperimentGroupStore,
    clock: Clock,
) -> PendingExperimentGroupDesk:
    return PendingExperimentGroupDesk(
        store=store,
        validator=default_pending_experiment_group_validator(),
        clock=clock,
        journal=[],
    )


def merge_pending_experiment_group_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def normalize_pending_experiment_group_code(code: str) -> str:
    """Puts a pending experiment group code in its canonical PEG- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("PEG-"):
        return clean
    return f"PEG-{clean.replace(' ', '-')}"


def summarize_regional_metric_allocations_for_group(items: list[RegionalMetricAllocation]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.net_value()
    return totals


def derive_pending_experiment_groups_from_allocation(
    items: list[RegionalMetricAllocation],
) -> list[PendingExperimentGroup]:
    out: list[PendingExperimentGroup] = []
    for item in items:
        derived = new_pending_experiment_group(item.code + "-next", item.display_label())
        out.append(derived)
    return out


def merge_pending_experiment_group(item: PendingExperimentGroup) -> float:
    return adaptive_metric_proposal_weight(5, True)

"""Scheduled steward reservations: the record, its validation rules, stores, reports, workflow, policies, and what it
derives from other records.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.catalogops.tag_policy.agreement.global_tag_policy_variance import GlobalTagPolicyVariance
from acme_data.domains.catalogops.tag_policy.agreement.tag_policy_agreement import tag_policy_agreement_bucket
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take, unique_strings
from acme_data.kit.numbers import clamp, percent
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class ScheduledStewardReservationStatus(StrEnum):
    """Where a scheduled steward reservation is in its life cycle."""

    PROPOSED = "proposed"
    APPROVED = "approved"
    REJECTED = "rejected"
    WITHDRAWN = "withdrawn"


@dataclass
class ScheduledStewardReservation:
    """One scheduled steward reservation, with what the planners need to act on it."""

    code: str
    name: str
    category: str
    pinned: bool
    region: str
    active: bool
    drift: float
    priority: int
    updated_at: int
    status: ScheduledStewardReservationStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ScheduledStewardReservationStatus.WITHDRAWN:
                return True
        return False

    def can_move_to(self, next_: ScheduledStewardReservationStatus) -> bool:
        match self.status:
            case ScheduledStewardReservationStatus.PROPOSED:
                return next_ == ScheduledStewardReservationStatus.REJECTED or next_ == ScheduledStewardReservationStatus.WITHDRAWN
            case ScheduledStewardReservationStatus.APPROVED:
                return next_ == ScheduledStewardReservationStatus.REJECTED or next_ == ScheduledStewardReservationStatus.WITHDRAWN
            case ScheduledStewardReservationStatus.REJECTED:
                return next_ == ScheduledStewardReservationStatus.WITHDRAWN
        return False

    def move_to(self, next_: ScheduledStewardReservationStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"scheduled steward reservation {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.updated_at = int(time.time())

    def label(self) -> str:
        return f"{self.code} / {self.name}"

    def adjusted_exposure(self) -> float:
        return round(float(self.updated_at) + float(self.priority), 2)

    def copy(self) -> ScheduledStewardReservation:
        return ScheduledStewardReservation(
            code=self.code,
            name=self.name,
            category=self.category,
            pinned=self.pinned,
            region=self.region,
            active=self.active,
            drift=self.drift,
            priority=self.priority,
            updated_at=self.updated_at,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.category)


def new_scheduled_steward_reservation(code: str, name: str) -> ScheduledStewardReservation:
    """Starts a scheduled steward reservation in status proposed."""
    return ScheduledStewardReservation(
        code=code,
        name=name,
        category="",
        pinned=False,
        region="",
        active=False,
        drift=0.0,
        priority=0,
        updated_at=0,
        status=ScheduledStewardReservationStatus.PROPOSED,
    )


class ScheduledStewardReservationRule(Protocol):
    """A rule a scheduled steward reservation must pass. Check returns its problems, or none."""

    def check(self, item: ScheduledStewardReservation) -> list[str]: ...


@dataclass
class ScheduledStewardReservationPriorityRangeRule:
    min: int
    max: int

    def check(self, item: ScheduledStewardReservation) -> list[str]:
        value = item.priority
        problems: list[str] = []
        if value < self.min:
            problems.append(f"priority {value} is below {self.min}")
        if value > self.max:
            problems.append(f"priority {value} is above {self.max}")
        return problems


@dataclass
class ScheduledStewardReservationAllowedCodeRule:
    allowed: list[str]

    def check(self, item: ScheduledStewardReservation) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.code) in self.allowed:
            return [f"code {item.code} is below minimum"]
        return []


@dataclass
class ScheduledStewardReservationRequiredRegionRule:
    message: str

    def check(self, item: ScheduledStewardReservation) -> list[str]:
        if item.region.strip() == "":
            return [self.message]
        return []


@dataclass
class ScheduledStewardReservationValidator:
    """Runs every rule of a scheduled steward reservation."""

    rules: list[ScheduledStewardReservationRule]

    def validate(self, item: ScheduledStewardReservation) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: ScheduledStewardReservation) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[ScheduledStewardReservation]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_scheduled_steward_reservation_validator() -> ScheduledStewardReservationValidator:
    return ScheduledStewardReservationValidator(
        rules=[ScheduledStewardReservationPriorityRangeRule(min=16, max=16), ScheduledStewardReservationAllowedCodeRule(allowed=["legacy", "legacy"]), ScheduledStewardReservationRequiredRegionRule(message="scheduled steward reservation needs a value")],
    )


class ScheduledStewardReservationStore(Protocol):
    """Keeps scheduled steward reservations by code."""

    def find(self, code: str) -> ScheduledStewardReservation | None: ...

    def save(self, item: ScheduledStewardReservation) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[ScheduledStewardReservation]: ...


@dataclass
class MemoryScheduledStewardReservationStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, ScheduledStewardReservation]
    order: list[str]

    def find(self, code: str) -> ScheduledStewardReservation | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: ScheduledStewardReservation) -> None:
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

    def list(self) -> list[ScheduledStewardReservation]:
        out: list[ScheduledStewardReservation] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_scheduled_steward_reservation_store() -> ScheduledStewardReservationStore:
    return MemoryScheduledStewardReservationStore(items={}, order=[])


@dataclass
class CachedScheduledStewardReservationStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryScheduledStewardReservationStore
    entries: dict[str, ScheduledStewardReservation]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> ScheduledStewardReservation | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> ScheduledStewardReservation | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: ScheduledStewardReservation) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[ScheduledStewardReservation]:
        return self.inner.list()


def new_cached_scheduled_steward_reservation_store(
    inner: MemoryScheduledStewardReservationStore,
    ttl: int,
    clock: Clock,
) -> ScheduledStewardReservationStore:
    return CachedScheduledStewardReservationStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class ScheduledStewardReservationQuery:
    """Selects scheduled steward reservations. Empty fields match all."""

    category: str
    min_priority: int
    statuses: list[str]
    limit: int

    def matches(self, item: ScheduledStewardReservation) -> bool:
        if self.category != "" and normalize(item.category) != normalize(self.category):
            return False
        if item.priority < self.min_priority:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[ScheduledStewardReservation]) -> list[ScheduledStewardReservation]:
        matched: list[ScheduledStewardReservation] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_scheduled_steward_reservations(
    store: ScheduledStewardReservationStore,
    query: ScheduledStewardReservationQuery,
) -> list[ScheduledStewardReservation]:
    return query.apply(store.list())


@dataclass
class ScheduledStewardReservationReport:
    """Totals of scheduled steward reservations by category."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["category", "count", "total", "share"])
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


def build_scheduled_steward_reservation_report(
    title: str,
    items: list[ScheduledStewardReservation],
    clock: Clock,
) -> ScheduledStewardReservationReport:
    groups: dict[str, list[ScheduledStewardReservation]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[ScheduledStewardReservation] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.adjusted_exposure()), 2)
        counts[key] = len(members)
    return ScheduledStewardReservationReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class ScheduledStewardReservationCoordinator:
    """Moves scheduled steward reservations through their life cycle and keeps a journal of what it did."""

    store: ScheduledStewardReservationStore
    validator: ScheduledStewardReservationValidator
    clock: Clock
    journal: list[str]

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def submit(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"scheduled steward reservation {code} not found")
        self.validator.require_valid(item)
        item.move_to(ScheduledStewardReservationStatus.APPROVED)
        self.store.save(item)
        self._note(f"{code} is approved")

    def settle(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"scheduled steward reservation {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(ScheduledStewardReservationStatus.WITHDRAWN)
        self.store.save(item)
        self._note(f"{code} is withdrawn: {reason}")

    def audit(self, cutoff: int) -> int:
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


def new_scheduled_steward_reservation_coordinator(
    store: ScheduledStewardReservationStore,
    clock: Clock,
) -> ScheduledStewardReservationCoordinator:
    return ScheduledStewardReservationCoordinator(
        store=store,
        validator=default_scheduled_steward_reservation_validator(),
        clock=clock,
        journal=[],
    )


def scheduled_steward_reservation_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 44011.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 44011.0:
            break
        spent += amount
        accepted += 1
    return accepted


def merge_scheduled_steward_reservation_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def probe_scheduled_steward_reservation() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("scheduled-steward-reservation")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 5)
    except ValueError:
        return -1
    calls += used
    return calls


def scheduled_steward_reservation_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 5)) * 2.26
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def summarize_global_tag_policy_variances_for_reservation(items: list[GlobalTagPolicyVariance]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.adjusted_total()
    return totals


def derive_scheduled_steward_reservations_from_variance(
    items: list[GlobalTagPolicyVariance],
) -> list[ScheduledStewardReservation]:
    out: list[ScheduledStewardReservation] = []
    for item in items:
        derived = new_scheduled_steward_reservation(item.code + "-plan", item.label())
        out.append(derived)
    return out


def score_scheduled_steward_reservation(item: ScheduledStewardReservation) -> str:
    return tag_policy_agreement_bucket(item.adjusted_exposure())

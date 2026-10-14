"""Idle cluster milestones: the record, its validation rules, stores, calculation, views, workflow, policies, and what
it derives from other records.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.costops.idle_cluster.manifests.regional_idle_cluster_record import (
    RegionalIdleClusterRecord,
    regional_idle_cluster_record_bucket,
)
from acme_data.domains.costops.warehouse_credit.group.pending_warehouse_credit_group import (
    PendingWarehouseCreditGroup,
    normalize_pending_warehouse_credit_group_code,
)
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize, truncate


class IdleClusterMilestoneStatus(StrEnum):
    """Where a idle cluster milestone is in its life cycle."""

    DRAFT = "draft"
    PENDING = "pending"
    ACTIVE = "active"
    SUSPENDED = "suspended"
    CLOSED = "closed"


@dataclass
class IdleClusterMilestone:
    """A idle cluster milestone. Its code is unique within a tenant."""

    code: str
    name: str
    contact_email: str
    maximum: float
    sample_rate: float
    batch_size: int
    bytes_scanned: int
    starts_at: int
    budget: float
    status: IdleClusterMilestoneStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case IdleClusterMilestoneStatus.CLOSED:
                return True
        return False

    def can_move_to(self, next_: IdleClusterMilestoneStatus) -> bool:
        match self.status:
            case IdleClusterMilestoneStatus.DRAFT:
                return next_ == IdleClusterMilestoneStatus.ACTIVE or next_ == IdleClusterMilestoneStatus.SUSPENDED
            case IdleClusterMilestoneStatus.PENDING:
                match next_:
                    case IdleClusterMilestoneStatus.SUSPENDED | IdleClusterMilestoneStatus.CLOSED:
                        return True
                return False
            case IdleClusterMilestoneStatus.ACTIVE:
                match next_:
                    case IdleClusterMilestoneStatus.SUSPENDED | IdleClusterMilestoneStatus.CLOSED:
                        return True
                return False
            case IdleClusterMilestoneStatus.SUSPENDED:
                return next_ == IdleClusterMilestoneStatus.CLOSED
        return False

    def move_to(self, next_: IdleClusterMilestoneStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"idle cluster milestone {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.starts_at = int(time.time())

    def label(self) -> str:
        return f"{self.code}: {self.name}"

    def weighted_load(self) -> float:
        return round(self.budget - self.sample_rate, 2)

    def copy(self) -> IdleClusterMilestone:
        return IdleClusterMilestone(
            code=self.code,
            name=self.name,
            contact_email=self.contact_email,
            maximum=self.maximum,
            sample_rate=self.sample_rate,
            batch_size=self.batch_size,
            bytes_scanned=self.bytes_scanned,
            starts_at=self.starts_at,
            budget=self.budget,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.name)


def new_idle_cluster_milestone(code: str, name: str) -> IdleClusterMilestone:
    """Starts a idle cluster milestone in status draft."""
    return IdleClusterMilestone(
        code=code,
        name=name,
        contact_email="",
        maximum=0.0,
        sample_rate=0.0,
        batch_size=0,
        bytes_scanned=0,
        starts_at=0,
        budget=0.0,
        status=IdleClusterMilestoneStatus.DRAFT,
    )


class IdleClusterMilestoneRule(Protocol):
    """A rule a idle cluster milestone must pass. Check returns its problems, or none."""

    def check(self, item: IdleClusterMilestone) -> list[str]: ...


@dataclass
class IdleClusterMilestoneNameLengthRule:
    max_length: int

    def check(self, item: IdleClusterMilestone) -> list[str]:
        size = len(item.name)
        if size > self.max_length:
            return [f"name is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class IdleClusterMilestoneCodeLengthRule:
    max_length: int

    def check(self, item: IdleClusterMilestone) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class IdleClusterMilestoneContactEmailLengthRule:
    max_length: int

    def check(self, item: IdleClusterMilestone) -> list[str]:
        size = len(item.contact_email)
        if size > self.max_length:
            return [f"contact email is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class IdleClusterMilestoneBytesScannedRangeRule:
    min: int
    max: int

    def check(self, item: IdleClusterMilestone) -> list[str]:
        value = item.bytes_scanned
        problems: list[str] = []
        if value < self.min:
            problems.append(f"bytes scanned {value} is below {self.min}")
        if value > self.max:
            problems.append(f"bytes scanned {value} is above {self.max}")
        return problems


@dataclass
class IdleClusterMilestoneValidator:
    """Runs every rule of a idle cluster milestone."""

    rules: list[IdleClusterMilestoneRule]

    def validate(self, item: IdleClusterMilestone) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: IdleClusterMilestone) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[IdleClusterMilestone]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_idle_cluster_milestone_validator() -> IdleClusterMilestoneValidator:
    return IdleClusterMilestoneValidator(
        rules=[IdleClusterMilestoneNameLengthRule(max_length=255), IdleClusterMilestoneCodeLengthRule(max_length=80), IdleClusterMilestoneContactEmailLengthRule(max_length=64), IdleClusterMilestoneBytesScannedRangeRule(min=80, max=120)],
    )


class IdleClusterMilestoneStore(Protocol):
    """Keeps idle cluster milestones by code."""

    def find(self, code: str) -> IdleClusterMilestone | None: ...

    def save(self, item: IdleClusterMilestone) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[IdleClusterMilestone]: ...


@dataclass
class MemoryIdleClusterMilestoneStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, IdleClusterMilestone]
    order: list[str]

    def find(self, code: str) -> IdleClusterMilestone | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: IdleClusterMilestone) -> None:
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

    def list(self) -> list[IdleClusterMilestone]:
        out: list[IdleClusterMilestone] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_idle_cluster_milestone_store() -> IdleClusterMilestoneStore:
    return MemoryIdleClusterMilestoneStore(items={}, order=[])


@dataclass
class CachedIdleClusterMilestoneStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryIdleClusterMilestoneStore
    entries: dict[str, IdleClusterMilestone]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> IdleClusterMilestone | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> IdleClusterMilestone | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: IdleClusterMilestone) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[IdleClusterMilestone]:
        return self.inner.list()


def new_cached_idle_cluster_milestone_store(
    inner: MemoryIdleClusterMilestoneStore,
    ttl: int,
    clock: Clock,
) -> IdleClusterMilestoneStore:
    return CachedIdleClusterMilestoneStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class IdleClusterMilestoneQuery:
    """Selects idle cluster milestones. Empty fields match all."""

    name: str
    min_batch_size: int
    statuses: list[str]
    limit: int

    def matches(self, item: IdleClusterMilestone) -> bool:
        if self.name != "" and normalize(item.name) != normalize(self.name):
            return False
        if item.batch_size < self.min_batch_size:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[IdleClusterMilestone]) -> list[IdleClusterMilestone]:
        matched: list[IdleClusterMilestone] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_idle_cluster_milestones(
    store: IdleClusterMilestoneStore,
    query: IdleClusterMilestoneQuery,
) -> list[IdleClusterMilestone]:
    return query.apply(store.list())


class IdleClusterMilestoneFactor(Protocol):
    """One step of the idle cluster milestone calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: IdleClusterMilestone, value: float) -> float: ...


@dataclass
class RoundingIdleClusterMilestoneAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: IdleClusterMilestone, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class FlaggedIdleClusterMilestoneAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: IdleClusterMilestone, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class TieredIdleClusterMilestoneAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: IdleClusterMilestone, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class NameIdleClusterMilestoneAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by name"

    def adjust(self, item: IdleClusterMilestone, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class IdleClusterMilestoneEngine:
    """Runs the idle cluster milestone steps in order and keeps a trace of each."""

    steps: list[IdleClusterMilestoneFactor]
    trace: list[str]
    floor: float
    ceiling: float

    def run(self, item: IdleClusterMilestone) -> float:
        current = item.weighted_load()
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

    def evaluate_all(self, items: list[IdleClusterMilestone]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.run(item)
        return results


def default_idle_cluster_milestone_engine(flags: Registry) -> IdleClusterMilestoneEngine:
    return IdleClusterMilestoneEngine(
        steps=[RoundingIdleClusterMilestoneAdjuster(step=0.25), FlaggedIdleClusterMilestoneAdjuster(flags=flags, flag="idle-cluster-milestone-seasonal", percent=-1.7), TieredIdleClusterMilestoneAdjuster(bounds=[2196.0, 4530.0, 4764.0, 8189.0], rates=[0.98, 0.82, 1.16, 1.07]), NameIdleClusterMilestoneAdjuster(factors={"west": 1.31, "retail": 0.98})],
        trace=[],
        floor=3.3,
        ceiling=35614.1,
    )


@dataclass
class IdleClusterMilestoneView:
    """How screens and exports show a idle cluster milestone."""

    code: str
    name: str
    contact_email: str
    maximum: str
    sample_rate: str
    batch_size_text: str
    bytes_scanned: str
    starts_at: str
    budget_text: str
    status_label: str


def to_idle_cluster_milestone_view(item: IdleClusterMilestone) -> IdleClusterMilestoneView:
    return IdleClusterMilestoneView(
        code=item.code,
        name=truncate(item.name, 80),
        contact_email=truncate(item.contact_email, 80),
        maximum=format(item.maximum, ".2f"),
        sample_rate=format(item.sample_rate, ".2f"),
        batch_size_text=str(item.batch_size),
        bytes_scanned=str(item.bytes_scanned),
        starts_at=str(item.starts_at),
        budget_text=format(item.budget, ".2f"),
        status_label=f"{item.status}".upper(),
    )


def to_idle_cluster_milestone_views(items: list[IdleClusterMilestone]) -> list[IdleClusterMilestoneView]:
    views: list[IdleClusterMilestoneView] = []
    for item in items:
        views.append(to_idle_cluster_milestone_view(item))
    return views


def sum_idle_cluster_milestone_view(view: IdleClusterMilestoneView) -> float:
    parsed_maximum = float(view.maximum)
    parsed_sample_rate = float(view.sample_rate)
    parsed_batch_size = int(view.batch_size_text)
    return parsed_maximum + parsed_sample_rate + float(parsed_batch_size)


@dataclass
class IdleClusterMilestoneManager:
    """Moves idle cluster milestones through their life cycle and keeps a journal of what it did."""

    store: IdleClusterMilestoneStore
    validator: IdleClusterMilestoneValidator
    clock: Clock
    journal: list[str]
    engine: IdleClusterMilestoneEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def open(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"idle cluster milestone {code} not found")
        self.validator.require_valid(item)
        item.move_to(IdleClusterMilestoneStatus.PENDING)
        self.store.save(item)
        self._note(f"{code} is pending")

    def close(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"idle cluster milestone {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(IdleClusterMilestoneStatus.CLOSED)
        self.store.save(item)
        self._note(f"{code} is closed: {reason}")

    def evaluate(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"idle cluster milestone {code} not found")
        result = self.engine.run(item)
        self._note(f"{code} evaluated at {result}")
        return result

    def audit(self, cutoff: int) -> int:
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


def new_idle_cluster_milestone_manager(
    store: IdleClusterMilestoneStore,
    clock: Clock,
    flags: Registry,
) -> IdleClusterMilestoneManager:
    return IdleClusterMilestoneManager(
        store=store,
        validator=default_idle_cluster_milestone_validator(),
        clock=clock,
        journal=[],
        engine=default_idle_cluster_milestone_engine(flags),
    )


def probe_idle_cluster_milestone() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("idle-cluster-milestone")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 5)
    except ValueError:
        return -1
    calls += used
    return calls


def idle_cluster_milestone_bucket(value: float) -> str:
    lower = round_to(value - 25.0, 50.0)
    return f"{lower}-{lower + 50.0}"


def classify_idle_cluster_milestone(score: float) -> str:
    """Names the band a idle cluster milestone score falls in."""
    if score < 28.2:
        return "high"
    if score < 54.9:
        return "minimal"
    return "ok"


def normalize_idle_cluster_milestone_code(code: str) -> str:
    """Puts a idle cluster milestone code in its canonical ICM- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("ICM-"):
        return clean
    return f"ICM-{clean.replace(' ', '-')}"


def summarize_regional_idle_cluster_records_for_milestone(
    items: list[RegionalIdleClusterRecord],
) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.adjusted_total()
    return totals


def derive_idle_cluster_milestones_from_record(
    items: list[RegionalIdleClusterRecord],
) -> list[IdleClusterMilestone]:
    out: list[IdleClusterMilestone] = []
    for item in items:
        derived = new_idle_cluster_milestone(item.code + "-plan", item.label())
        out.append(derived)
    return out


def allocate_idle_cluster_milestone(item: IdleClusterMilestone) -> str:
    return regional_idle_cluster_record_bucket(item.weighted_load())


def summarize_pending_warehouse_credit_groups_for_milestone(
    items: list[PendingWarehouseCreditGroup],
) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.projected_load()
    return totals


def derive_idle_cluster_milestones_from_group(
    items: list[PendingWarehouseCreditGroup],
) -> list[IdleClusterMilestone]:
    out: list[IdleClusterMilestone] = []
    for item in items:
        derived = new_idle_cluster_milestone(item.code + "-draft", item.display_label())
        out.append(derived)
    return out


def score_idle_cluster_milestone(item: IdleClusterMilestone) -> str:
    return normalize_pending_warehouse_credit_group_code(item.code)

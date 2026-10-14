"""Idle cluster audits: the record, its validation rules, stores, calculation, views, reports, policies, and what it
derives from other records.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.costops.budget.checkpoint.budget_checkpoint import BudgetCheckpoint, budget_checkpoint_weight
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp_float, percent, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class IdleClusterAuditStatus(StrEnum):
    """Where a idle cluster audit is in its life cycle."""

    DRAFT = "draft"
    PENDING = "pending"
    ACTIVE = "active"
    SUSPENDED = "suspended"
    CLOSED = "closed"


@dataclass
class IdleClusterAudit:
    """The record of a idle cluster audit and its current status."""

    code: str
    label: str
    sequence: int
    notes: str
    owner_team: str
    drift: float
    bytes_scanned: int
    expires_at: int
    phone: str
    title: str
    status: IdleClusterAuditStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case IdleClusterAuditStatus.CLOSED:
                return True
        return False

    def can_move_to(self, next_: IdleClusterAuditStatus) -> bool:
        match self.status:
            case IdleClusterAuditStatus.DRAFT:
                match next_:
                    case IdleClusterAuditStatus.CLOSED:
                        return True
                return False
            case IdleClusterAuditStatus.PENDING:
                return next_ == IdleClusterAuditStatus.ACTIVE or next_ == IdleClusterAuditStatus.SUSPENDED
            case IdleClusterAuditStatus.ACTIVE:
                return next_ == IdleClusterAuditStatus.SUSPENDED or next_ == IdleClusterAuditStatus.CLOSED
            case IdleClusterAuditStatus.SUSPENDED:
                match next_:
                    case IdleClusterAuditStatus.CLOSED:
                        return True
                return False
        return False

    def move_to(self, next_: IdleClusterAuditStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"idle cluster audit {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.expires_at = int(time.time())

    def display_label(self) -> str:
        return f"{self.code} / {self.label}"

    def effective_exposure(self) -> float:
        return round(float(self.bytes_scanned) * self.drift, 2)

    def copy(self) -> IdleClusterAudit:
        return IdleClusterAudit(
            code=self.code,
            label=self.label,
            sequence=self.sequence,
            notes=self.notes,
            owner_team=self.owner_team,
            drift=self.drift,
            bytes_scanned=self.bytes_scanned,
            expires_at=self.expires_at,
            phone=self.phone,
            title=self.title,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.owner_team)


def new_idle_cluster_audit(code: str, label: str) -> IdleClusterAudit:
    """Starts a idle cluster audit in status draft."""
    return IdleClusterAudit(
        code=code,
        label=label,
        sequence=0,
        notes="",
        owner_team="",
        drift=0.0,
        bytes_scanned=0,
        expires_at=0,
        phone="",
        title="",
        status=IdleClusterAuditStatus.DRAFT,
    )


class IdleClusterAuditRule(Protocol):
    """A rule a idle cluster audit must pass. Check returns its problems, or none."""

    def check(self, item: IdleClusterAudit) -> list[str]: ...


@dataclass
class IdleClusterAuditDriftRangeRule:
    min: float
    max: float

    def check(self, item: IdleClusterAudit) -> list[str]:
        value = item.drift
        if value < self.min or value > self.max:
            return [f"drift {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class IdleClusterAuditSequenceRangeRule:
    min: int
    max: int

    def check(self, item: IdleClusterAudit) -> list[str]:
        value = item.sequence
        if value < self.min or value > self.max:
            return [f"sequence {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class IdleClusterAuditRequiredOwnerTeamRule:
    message: str

    def check(self, item: IdleClusterAudit) -> list[str]:
        if item.owner_team.strip() == "":
            return [self.message]
        return []


@dataclass
class IdleClusterAuditOwnerTeamLengthRule:
    max_length: int

    def check(self, item: IdleClusterAudit) -> list[str]:
        size = len(item.owner_team)
        if size > self.max_length:
            return [f"owner team is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class IdleClusterAuditRequiredCodeRule:
    message: str

    def check(self, item: IdleClusterAudit) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class IdleClusterAuditValidator:
    """Runs every rule of a idle cluster audit."""

    rules: list[IdleClusterAuditRule]

    def validate(self, item: IdleClusterAudit) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: IdleClusterAudit) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[IdleClusterAudit]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_idle_cluster_audit_validator() -> IdleClusterAuditValidator:
    return IdleClusterAuditValidator(
        rules=[IdleClusterAuditDriftRangeRule(min=6.2, max=1128.2), IdleClusterAuditSequenceRangeRule(min=32, max=1000), IdleClusterAuditRequiredOwnerTeamRule(message="idle cluster audit needs this field"), IdleClusterAuditOwnerTeamLengthRule(max_length=86400), IdleClusterAuditRequiredCodeRule(message="idle cluster audit needs this field")],
    )


class IdleClusterAuditStore(Protocol):
    """Keeps idle cluster audits by code."""

    def find(self, code: str) -> IdleClusterAudit | None: ...

    def save(self, item: IdleClusterAudit) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[IdleClusterAudit]: ...


@dataclass
class MemoryIdleClusterAuditStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, IdleClusterAudit]
    order: list[str]

    def find(self, code: str) -> IdleClusterAudit | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: IdleClusterAudit) -> None:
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

    def list(self) -> list[IdleClusterAudit]:
        out: list[IdleClusterAudit] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_idle_cluster_audit_store() -> IdleClusterAuditStore:
    return MemoryIdleClusterAuditStore(items={}, order=[])


@dataclass
class CachedIdleClusterAuditStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryIdleClusterAuditStore
    entries: dict[str, IdleClusterAudit]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> IdleClusterAudit | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> IdleClusterAudit | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: IdleClusterAudit) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[IdleClusterAudit]:
        return self.inner.list()


def new_cached_idle_cluster_audit_store(
    inner: MemoryIdleClusterAuditStore,
    ttl: int,
    clock: Clock,
) -> IdleClusterAuditStore:
    return CachedIdleClusterAuditStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class IdleClusterAuditQuery:
    """Selects idle cluster audits. Empty fields match all."""

    owner_team: str
    min_bytes_scanned: int
    statuses: list[str]
    limit: int

    def matches(self, item: IdleClusterAudit) -> bool:
        if self.owner_team != "" and normalize(item.owner_team) != normalize(self.owner_team):
            return False
        if item.bytes_scanned < self.min_bytes_scanned:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[IdleClusterAudit]) -> list[IdleClusterAudit]:
        matched: list[IdleClusterAudit] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_idle_cluster_audits(store: IdleClusterAuditStore, query: IdleClusterAuditQuery) -> list[IdleClusterAudit]:
    return query.apply(store.list())


class IdleClusterAuditStep(Protocol):
    """One step of the idle cluster audit calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: IdleClusterAudit, value: float) -> float: ...


@dataclass
class IdleClusterAuditBytesScannedOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus bytes scanned times {self.weight}"

    def adjust(self, item: IdleClusterAudit, value: float) -> float:
        return value + float(item.bytes_scanned) * self.weight


@dataclass
class CapIdleClusterAuditAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: IdleClusterAudit, value: float) -> float:
        return min(value, self.cap)


@dataclass
class RoundingIdleClusterAuditAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: IdleClusterAudit, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class TieredIdleClusterAuditAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: IdleClusterAudit, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class FlaggedIdleClusterAuditAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: IdleClusterAudit, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class IdleClusterAuditEngine:
    """Runs the idle cluster audit steps in order and keeps a trace of each."""

    steps: list[IdleClusterAuditStep]
    trace: list[str]
    floor: float
    ceiling: float

    def price(self, item: IdleClusterAudit) -> float:
        current = item.effective_exposure()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[IdleClusterAudit]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.price(item)
        return results


def default_idle_cluster_audit_engine(flags: Registry) -> IdleClusterAuditEngine:
    return IdleClusterAuditEngine(
        steps=[IdleClusterAuditBytesScannedOffsetAdjuster(weight=1.63), CapIdleClusterAuditAdjuster(cap=34497.0), RoundingIdleClusterAuditAdjuster(step=5.0), TieredIdleClusterAuditAdjuster(bounds=[1016.0, 1762.0, 6798.0], rates=[1.08, 1.11, 1.11]), FlaggedIdleClusterAuditAdjuster(flags=flags, flag="idle-cluster-audit-manual", percent=-8.1)],
        trace=[],
        floor=3.3,
        ceiling=65759.3,
    )


@dataclass
class IdleClusterAuditView:
    """How screens and exports show a idle cluster audit."""

    code: str
    label_text: str
    sequence: str
    notes: str
    owner_team_text: str
    drift: str
    bytes_scanned: str
    expires_at: str
    phone_text: str
    title: str
    status_label: str


def to_idle_cluster_audit_view(item: IdleClusterAudit) -> IdleClusterAuditView:
    return IdleClusterAuditView(
        code=item.code,
        label_text=truncate(item.label, 40),
        sequence=str(item.sequence),
        notes=item.notes,
        owner_team_text=item.owner_team,
        drift=format(item.drift, ".2f"),
        bytes_scanned=str(item.bytes_scanned),
        expires_at=str(item.expires_at),
        phone_text=truncate(item.phone, 120),
        title=item.title,
        status_label=f"{item.status}".upper(),
    )


def to_idle_cluster_audit_views(items: list[IdleClusterAudit]) -> list[IdleClusterAuditView]:
    views: list[IdleClusterAuditView] = []
    for item in items:
        views.append(to_idle_cluster_audit_view(item))
    return views


def sum_idle_cluster_audit_view(view: IdleClusterAuditView) -> float:
    parsed_sequence = int(view.sequence)
    parsed_drift = float(view.drift)
    parsed_bytes_scanned = int(view.bytes_scanned)
    return float(parsed_sequence) + parsed_drift + float(parsed_bytes_scanned)


@dataclass
class IdleClusterAuditReport:
    """Totals of idle cluster audits by owner team."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["owner team", "count", "total", "share"])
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


def build_idle_cluster_audit_report(
    title: str,
    items: list[IdleClusterAudit],
    clock: Clock,
) -> IdleClusterAuditReport:
    groups: dict[str, list[IdleClusterAudit]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[IdleClusterAudit] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.effective_exposure()), 2)
        counts[key] = len(members)
    return IdleClusterAuditReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def idle_cluster_audit_bucket(value: float) -> str:
    lower = round_to(value - 25.0, 50.0)
    return f"{lower}-{lower + 50.0}"


def idle_cluster_audit_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 26352.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 26352.0:
            break
        spent += amount
        accepted += 1
    return accepted


def probe_idle_cluster_audit() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("idle-cluster-audit")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 5)
    except ValueError:
        return -1
    calls += used
    return calls


def classify_idle_cluster_audit(score: float) -> str:
    """Names the band a idle cluster audit score falls in."""
    if score < 3.0:
        return "high"
    if score < 8.6:
        return "critical"
    return "low"


def summarize_budget_checkpoints_for_audit(items: list[BudgetCheckpoint]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.net_load()
    return totals


def derive_idle_cluster_audits_from_checkpoint(items: list[BudgetCheckpoint]) -> list[IdleClusterAudit]:
    out: list[IdleClusterAudit] = []
    for item in items:
        derived = new_idle_cluster_audit(item.code + "-next", item.label())
        out.append(derived)
    return out


def score_idle_cluster_audit(item: IdleClusterAudit) -> float:
    return budget_checkpoint_weight(1, True)

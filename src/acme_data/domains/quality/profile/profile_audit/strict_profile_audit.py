"""Strict profile audits: the record, its validation rules, stores, views, reports, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take
from acme_data.kit.numbers import clamp, percent, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class StrictProfileAuditStatus(StrEnum):
    """Where a strict profile audit is in its life cycle."""

    DRAFT = "draft"
    PENDING = "pending"
    ACTIVE = "active"
    SUSPENDED = "suspended"
    CLOSED = "closed"


@dataclass
class StrictProfileAudit:
    """The record of a strict profile audit and its current status."""

    code: str
    label: str
    pinned: bool
    phone: str
    cost: float
    priority: int
    job_id: str
    active: bool
    status: StrictProfileAuditStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case StrictProfileAuditStatus.CLOSED:
                return True
        return False

    def can_move_to(self, next_: StrictProfileAuditStatus) -> bool:
        match self.status:
            case StrictProfileAuditStatus.DRAFT:
                return next_ == StrictProfileAuditStatus.SUSPENDED or next_ == StrictProfileAuditStatus.CLOSED
            case StrictProfileAuditStatus.PENDING:
                match next_:
                    case StrictProfileAuditStatus.ACTIVE | StrictProfileAuditStatus.CLOSED:
                        return True
                return False
            case StrictProfileAuditStatus.ACTIVE:
                return next_ == StrictProfileAuditStatus.SUSPENDED or next_ == StrictProfileAuditStatus.CLOSED
            case StrictProfileAuditStatus.SUSPENDED:
                match next_:
                    case StrictProfileAuditStatus.CLOSED:
                        return True
                return False
        return False

    def move_to(self, next_: StrictProfileAuditStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"strict profile audit {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{self.code} [{self.label}]"

    def adjusted_value(self) -> float:
        return round(self.cost * float(self.priority), 2)

    def copy(self) -> StrictProfileAudit:
        return StrictProfileAudit(
            code=self.code,
            label=self.label,
            pinned=self.pinned,
            phone=self.phone,
            cost=self.cost,
            priority=self.priority,
            job_id=self.job_id,
            active=self.active,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.label)


def new_strict_profile_audit(code: str, label: str) -> StrictProfileAudit:
    """Starts a strict profile audit in status draft."""
    return StrictProfileAudit(
        code=code,
        label=label,
        pinned=False,
        phone="",
        cost=0.0,
        priority=0,
        job_id="",
        active=False,
        status=StrictProfileAuditStatus.DRAFT,
    )


class StrictProfileAuditRule(Protocol):
    """A rule a strict profile audit must pass. Check returns its problems, or none."""

    def check(self, item: StrictProfileAudit) -> list[str]: ...


@dataclass
class StrictProfileAuditPinnedGuardRule:
    limit: float

    def check(self, item: StrictProfileAudit) -> list[str]:
        if item.pinned and item.cost > self.limit:
            return [f"cost {item.cost} exceeds {self.limit} while pinned"]
        return []


@dataclass
class StrictProfileAuditRequiredPhoneRule:
    message: str

    def check(self, item: StrictProfileAudit) -> list[str]:
        if item.phone.strip() == "":
            return [self.message]
        return []


@dataclass
class StrictProfileAuditCodeLengthRule:
    max_length: int

    def check(self, item: StrictProfileAudit) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class StrictProfileAuditRequiredLabelRule:
    message: str

    def check(self, item: StrictProfileAudit) -> list[str]:
        if item.label.strip() == "":
            return [self.message]
        return []


@dataclass
class StrictProfileAuditPriorityRangeRule:
    min: int
    max: int

    def check(self, item: StrictProfileAudit) -> list[str]:
        value = item.priority
        if value < self.min or value > self.max:
            return [f"priority {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class StrictProfileAuditValidator:
    """Runs every rule of a strict profile audit."""

    rules: list[StrictProfileAuditRule]

    def validate(self, item: StrictProfileAudit) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: StrictProfileAudit) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[StrictProfileAudit]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_strict_profile_audit_validator() -> StrictProfileAuditValidator:
    return StrictProfileAuditValidator(
        rules=[StrictProfileAuditPinnedGuardRule(limit=3.7), StrictProfileAuditRequiredPhoneRule(message="strict profile audit needs an entry"), StrictProfileAuditCodeLengthRule(max_length=32), StrictProfileAuditRequiredLabelRule(message="strict profile audit needs this field"), StrictProfileAuditPriorityRangeRule(min=3600, max=86400)],
    )


class StrictProfileAuditStore(Protocol):
    """Keeps strict profile audits by code."""

    def find(self, code: str) -> StrictProfileAudit | None: ...

    def save(self, item: StrictProfileAudit) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[StrictProfileAudit]: ...


@dataclass
class MemoryStrictProfileAuditStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, StrictProfileAudit]
    order: list[str]

    def find(self, code: str) -> StrictProfileAudit | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: StrictProfileAudit) -> None:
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

    def list(self) -> list[StrictProfileAudit]:
        out: list[StrictProfileAudit] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_strict_profile_audit_store() -> StrictProfileAuditStore:
    return MemoryStrictProfileAuditStore(items={}, order=[])


@dataclass
class CachedStrictProfileAuditStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryStrictProfileAuditStore
    entries: dict[str, StrictProfileAudit]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> StrictProfileAudit | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> StrictProfileAudit | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: StrictProfileAudit) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[StrictProfileAudit]:
        return self.inner.list()


def new_cached_strict_profile_audit_store(
    inner: MemoryStrictProfileAuditStore,
    ttl: int,
    clock: Clock,
) -> StrictProfileAuditStore:
    return CachedStrictProfileAuditStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class StrictProfileAuditQuery:
    """Selects strict profile audits. Empty fields match all."""

    label: str
    min_priority: int
    statuses: list[str]
    limit: int

    def matches(self, item: StrictProfileAudit) -> bool:
        if self.label != "" and normalize(item.label) != normalize(self.label):
            return False
        if item.priority < self.min_priority:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[StrictProfileAudit]) -> list[StrictProfileAudit]:
        matched: list[StrictProfileAudit] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_strict_profile_audits(
    store: StrictProfileAuditStore,
    query: StrictProfileAuditQuery,
) -> list[StrictProfileAudit]:
    return query.apply(store.list())


@dataclass
class StrictProfileAuditView:
    """How screens and exports show a strict profile audit."""

    code: str
    label: str
    pinned_text: str
    phone_text: str
    cost: str
    priority_text: str
    job_id: str
    active_text: str
    status_label: str


def to_strict_profile_audit_view(item: StrictProfileAudit) -> StrictProfileAuditView:
    return StrictProfileAuditView(
        code=item.code,
        label=item.label,
        pinned_text=f"{item.pinned}",
        phone_text=item.phone,
        cost=format(item.cost, ".2f"),
        priority_text=str(item.priority),
        job_id=truncate(item.job_id, 80),
        active_text=f"{item.active}",
        status_label=f"{item.status}".upper(),
    )


def to_strict_profile_audit_views(items: list[StrictProfileAudit]) -> list[StrictProfileAuditView]:
    views: list[StrictProfileAuditView] = []
    for item in items:
        views.append(to_strict_profile_audit_view(item))
    return views


def sum_strict_profile_audit_view(view: StrictProfileAuditView) -> float:
    parsed_cost = float(view.cost)
    parsed_priority = int(view.priority_text)
    return parsed_cost + float(parsed_priority)


@dataclass
class StrictProfileAuditReport:
    """Totals of strict profile audits by label."""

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


def build_strict_profile_audit_report(
    title: str,
    items: list[StrictProfileAudit],
    clock: Clock,
) -> StrictProfileAuditReport:
    groups: dict[str, list[StrictProfileAudit]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[StrictProfileAudit] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.adjusted_value()), 2)
        counts[key] = len(members)
    return StrictProfileAuditReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def probe_strict_profile_audit() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("strict-profile-audit")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 1)
    except ValueError:
        return -1
    calls += used
    return calls


def strict_profile_audit_bucket(value: float) -> str:
    lower = round_to(value - 5.0, 10.0)
    return f"{lower}-{lower + 10.0}"


def strict_profile_audit_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 9)) * 0.98
    if not active:
        weight = weight / 2.0
    return round(weight, 2)

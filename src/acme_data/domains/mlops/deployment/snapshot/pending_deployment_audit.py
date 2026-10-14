"""Pending deployment audits: the record, its validation rules, stores, calculation, views, reports, workflow, and
policies.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take, unique_strings
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp_float, percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class PendingDeploymentAuditStatus(StrEnum):
    """Where a pending deployment audit is in its life cycle."""

    CREATED = "created"
    VALIDATED = "validated"
    PUBLISHED = "published"
    RETIRED = "retired"


@dataclass
class PendingDeploymentAudit:
    """A pending deployment audit. Its code is unique within a tenant."""

    code: str
    name: str
    description: str
    approved: bool
    timezone: str
    unit: str
    active: bool
    amount: float
    status: PendingDeploymentAuditStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case PendingDeploymentAuditStatus.RETIRED:
                return True
        return False

    def can_move_to(self, next_: PendingDeploymentAuditStatus) -> bool:
        match self.status:
            case PendingDeploymentAuditStatus.CREATED:
                match next_:
                    case PendingDeploymentAuditStatus.VALIDATED | PendingDeploymentAuditStatus.RETIRED:
                        return True
                return False
            case PendingDeploymentAuditStatus.VALIDATED:
                return next_ == PendingDeploymentAuditStatus.RETIRED
            case PendingDeploymentAuditStatus.PUBLISHED:
                match next_:
                    case PendingDeploymentAuditStatus.RETIRED:
                        return True
                return False
        return False

    def move_to(self, next_: PendingDeploymentAuditStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"pending deployment audit {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{'pending deployment audit'} {self.code}"

    def measured_value(self) -> float:
        return self.amount

    def copy(self) -> PendingDeploymentAudit:
        return PendingDeploymentAudit(
            code=self.code,
            name=self.name,
            description=self.description,
            approved=self.approved,
            timezone=self.timezone,
            unit=self.unit,
            active=self.active,
            amount=self.amount,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.unit)


def new_pending_deployment_audit(code: str, name: str) -> PendingDeploymentAudit:
    """Starts a pending deployment audit in status created."""
    return PendingDeploymentAudit(
        code=code,
        name=name,
        description="",
        approved=False,
        timezone="",
        unit="",
        active=False,
        amount=0.0,
        status=PendingDeploymentAuditStatus.CREATED,
    )


class PendingDeploymentAuditRule(Protocol):
    """A rule a pending deployment audit must pass. Check returns its problems, or none."""

    def check(self, item: PendingDeploymentAudit) -> list[str]: ...


@dataclass
class PendingDeploymentAuditNameLengthRule:
    max_length: int

    def check(self, item: PendingDeploymentAudit) -> list[str]:
        size = len(item.name)
        if size > self.max_length:
            return [f"name is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class PendingDeploymentAuditCodePrefixRule:
    prefix: str

    def check(self, item: PendingDeploymentAudit) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class PendingDeploymentAuditRequiredDescriptionRule:
    message: str

    def check(self, item: PendingDeploymentAudit) -> list[str]:
        if item.description.strip() == "":
            return [self.message]
        return []


@dataclass
class PendingDeploymentAuditRequiredCodeRule:
    message: str

    def check(self, item: PendingDeploymentAudit) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class PendingDeploymentAuditTimezoneLengthRule:
    max_length: int

    def check(self, item: PendingDeploymentAudit) -> list[str]:
        size = len(item.timezone)
        if size > self.max_length:
            return [f"timezone is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class PendingDeploymentAuditValidator:
    """Runs every rule of a pending deployment audit."""

    rules: list[PendingDeploymentAuditRule]

    def validate(self, item: PendingDeploymentAudit) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: PendingDeploymentAudit) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[PendingDeploymentAudit]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_pending_deployment_audit_validator() -> PendingDeploymentAuditValidator:
    return PendingDeploymentAuditValidator(
        rules=[PendingDeploymentAuditNameLengthRule(max_length=1000), PendingDeploymentAuditCodePrefixRule(prefix="Q"), PendingDeploymentAuditRequiredDescriptionRule(message="pending deployment audit needs an entry"), PendingDeploymentAuditRequiredCodeRule(message="pending deployment audit needs an entry"), PendingDeploymentAuditTimezoneLengthRule(max_length=80)],
    )


class PendingDeploymentAuditStore(Protocol):
    """Keeps pending deployment audits by code."""

    def find(self, code: str) -> PendingDeploymentAudit | None: ...

    def save(self, item: PendingDeploymentAudit) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[PendingDeploymentAudit]: ...


@dataclass
class MemoryPendingDeploymentAuditStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, PendingDeploymentAudit]
    order: list[str]

    def find(self, code: str) -> PendingDeploymentAudit | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: PendingDeploymentAudit) -> None:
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

    def list(self) -> list[PendingDeploymentAudit]:
        out: list[PendingDeploymentAudit] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_pending_deployment_audit_store() -> PendingDeploymentAuditStore:
    return MemoryPendingDeploymentAuditStore(items={}, order=[])


@dataclass
class CachedPendingDeploymentAuditStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryPendingDeploymentAuditStore
    entries: dict[str, PendingDeploymentAudit]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> PendingDeploymentAudit | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> PendingDeploymentAudit | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: PendingDeploymentAudit) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[PendingDeploymentAudit]:
        return self.inner.list()


def new_cached_pending_deployment_audit_store(
    inner: MemoryPendingDeploymentAuditStore,
    ttl: int,
    clock: Clock,
) -> PendingDeploymentAuditStore:
    return CachedPendingDeploymentAuditStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class PendingDeploymentAuditQuery:
    """Selects pending deployment audits. Empty fields match all."""

    unit: str
    min_amount: float
    statuses: list[str]
    limit: int

    def matches(self, item: PendingDeploymentAudit) -> bool:
        if self.unit != "" and normalize(item.unit) != normalize(self.unit):
            return False
        if item.amount < self.min_amount:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[PendingDeploymentAudit]) -> list[PendingDeploymentAudit]:
        matched: list[PendingDeploymentAudit] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_pending_deployment_audits(
    store: PendingDeploymentAuditStore,
    query: PendingDeploymentAuditQuery,
) -> list[PendingDeploymentAudit]:
    return query.apply(store.list())


class PendingDeploymentAuditFactor(Protocol):
    """One step of the pending deployment audit calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: PendingDeploymentAudit, value: float) -> float: ...


@dataclass
class MinimumPendingDeploymentAuditAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: PendingDeploymentAudit, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class PercentPendingDeploymentAuditAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: PendingDeploymentAudit, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class CapPendingDeploymentAuditAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: PendingDeploymentAudit, value: float) -> float:
        return min(value, self.cap)


@dataclass
class FlaggedPendingDeploymentAuditAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: PendingDeploymentAudit, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class UnitPendingDeploymentAuditAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by unit"

    def adjust(self, item: PendingDeploymentAudit, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class RoundingPendingDeploymentAuditAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: PendingDeploymentAudit, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class PendingDeploymentAuditEngine:
    """Runs the pending deployment audit steps in order and keeps a trace of each."""

    steps: list[PendingDeploymentAuditFactor]
    trace: list[str]
    floor: float
    ceiling: float

    def run(self, item: PendingDeploymentAudit) -> float:
        current = item.measured_value()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[PendingDeploymentAudit]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.run(item)
        return results


def default_pending_deployment_audit_engine(flags: Registry) -> PendingDeploymentAuditEngine:
    return PendingDeploymentAuditEngine(
        steps=[MinimumPendingDeploymentAuditAdjuster(minimum=1.9), PercentPendingDeploymentAuditAdjuster(percent=-0.6), CapPendingDeploymentAuditAdjuster(cap=11274.0), FlaggedPendingDeploymentAuditAdjuster(flags=flags, flag="pending-deployment-audit-strict", percent=9.9), UnitPendingDeploymentAuditAdjuster(factors={"west": 0.81, "central": 0.91, "north": 1.32}), RoundingPendingDeploymentAuditAdjuster(step=5.0)],
        trace=[],
        floor=3.5,
        ceiling=31217.0,
    )


@dataclass
class PendingDeploymentAuditView:
    """How screens and exports show a pending deployment audit."""

    code: str
    name: str
    description: str
    approved: str
    timezone_text: str
    unit_text: str
    active: str
    amount: str
    status_label: str


def to_pending_deployment_audit_view(item: PendingDeploymentAudit) -> PendingDeploymentAuditView:
    return PendingDeploymentAuditView(
        code=item.code,
        name=truncate(item.name, 120),
        description=item.description,
        approved=f"{item.approved}",
        timezone_text=item.timezone,
        unit_text=item.unit,
        active=f"{item.active}",
        amount=format(item.amount, ".2f"),
        status_label=f"{item.status}".upper(),
    )


def to_pending_deployment_audit_views(items: list[PendingDeploymentAudit]) -> list[PendingDeploymentAuditView]:
    views: list[PendingDeploymentAuditView] = []
    for item in items:
        views.append(to_pending_deployment_audit_view(item))
    return views


def sum_pending_deployment_audit_view(view: PendingDeploymentAuditView) -> float:
    parsed_amount = float(view.amount)
    return parsed_amount


@dataclass
class PendingDeploymentAuditReport:
    """Totals of pending deployment audits by unit."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["unit", "count", "total", "share"])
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


def build_pending_deployment_audit_report(
    title: str,
    items: list[PendingDeploymentAudit],
    clock: Clock,
) -> PendingDeploymentAuditReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        # Closed records count too.
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.measured_value()
        counts[key] = counts.get(key, 0) + 1
    return PendingDeploymentAuditReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class PendingDeploymentAuditDesk:
    """Moves pending deployment audits through their life cycle and keeps a journal of what it did."""

    store: PendingDeploymentAuditStore
    validator: PendingDeploymentAuditValidator
    clock: Clock
    journal: list[str]
    engine: PendingDeploymentAuditEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def start(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"pending deployment audit {code} not found")
        self.validator.require_valid(item)
        item.move_to(PendingDeploymentAuditStatus.VALIDATED)
        self.store.save(item)
        self._note(f"{code} is validated")

    def retire(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"pending deployment audit {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(PendingDeploymentAuditStatus.RETIRED)
        self.store.save(item)
        self._note(f"{code} is retired: {reason}")

    def evaluate(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"pending deployment audit {code} not found")
        result = self.engine.run(item)
        self._note(f"{code} evaluated at {result}")
        return result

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


def new_pending_deployment_audit_desk(
    store: PendingDeploymentAuditStore,
    clock: Clock,
    flags: Registry,
) -> PendingDeploymentAuditDesk:
    return PendingDeploymentAuditDesk(
        store=store,
        validator=default_pending_deployment_audit_validator(),
        clock=clock,
        journal=[],
        engine=default_pending_deployment_audit_engine(flags),
    )


def pending_deployment_audit_bucket(value: float) -> str:
    lower = round_to(value - 12.5, 25.0)
    return f"{lower}-{lower + 25.0}"


def pending_deployment_audit_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 900:
        return 0
    return span // 3600


def merge_pending_deployment_audit_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)

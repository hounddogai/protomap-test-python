"""Strict audit plans: the record, its validation rules, stores, views, reports, workflow, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take
from acme_data.kit.numbers import clamp, percent, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class StrictAuditPlanStatus(StrEnum):
    """Where a strict audit plan is in its life cycle."""

    PROPOSED = "proposed"
    APPROVED = "approved"
    REJECTED = "rejected"
    WITHDRAWN = "withdrawn"


@dataclass
class StrictAuditPlan:
    """One strict audit plan, with what the planners need to act on it."""

    code: str
    name: str
    null_ratio: float
    expires_at: int
    cost: float
    notes: str
    status: StrictAuditPlanStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case StrictAuditPlanStatus.WITHDRAWN:
                return True
        return False

    def can_move_to(self, next_: StrictAuditPlanStatus) -> bool:
        match self.status:
            case StrictAuditPlanStatus.PROPOSED:
                return next_ == StrictAuditPlanStatus.WITHDRAWN
            case StrictAuditPlanStatus.APPROVED:
                match next_:
                    case StrictAuditPlanStatus.WITHDRAWN:
                        return True
                return False
            case StrictAuditPlanStatus.REJECTED:
                return next_ == StrictAuditPlanStatus.WITHDRAWN
        return False

    def move_to(self, next_: StrictAuditPlanStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"strict audit plan {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.expires_at = int(time.time())

    def label(self) -> str:
        return f"{'strict audit plan'} {self.code}"

    def net_exposure(self) -> float:
        return round(self.cost - self.null_ratio, 2)

    def copy(self) -> StrictAuditPlan:
        return StrictAuditPlan(
            code=self.code,
            name=self.name,
            null_ratio=self.null_ratio,
            expires_at=self.expires_at,
            cost=self.cost,
            notes=self.notes,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.name)


def new_strict_audit_plan(code: str, name: str) -> StrictAuditPlan:
    """Starts a strict audit plan in status proposed."""
    return StrictAuditPlan(
        code=code,
        name=name,
        null_ratio=0.0,
        expires_at=0,
        cost=0.0,
        notes="",
        status=StrictAuditPlanStatus.PROPOSED,
    )


class StrictAuditPlanRule(Protocol):
    """A rule a strict audit plan must pass. Check returns its problems, or none."""

    def check(self, item: StrictAuditPlan) -> list[str]: ...


@dataclass
class StrictAuditPlanNotesLengthRule:
    max_length: int

    def check(self, item: StrictAuditPlan) -> list[str]:
        size = len(item.notes)
        if size > self.max_length:
            return [f"notes is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class StrictAuditPlanExpiresAtRangeRule:
    min: int
    max: int

    def check(self, item: StrictAuditPlan) -> list[str]:
        value = item.expires_at
        problems: list[str] = []
        if value < self.min:
            problems.append(f"expires at {value} is below {self.min}")
        if value > self.max:
            problems.append(f"expires at {value} is above {self.max}")
        return problems


@dataclass
class StrictAuditPlanCostRangeRule:
    min: float
    max: float

    def check(self, item: StrictAuditPlan) -> list[str]:
        value = item.cost
        if value < self.min or value > self.max:
            return [f"cost {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class StrictAuditPlanAllowedCodeRule:
    allowed: list[str]

    def check(self, item: StrictAuditPlan) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.code) in self.allowed:
            return [f"code {item.code} is above maximum"]
        return []


@dataclass
class StrictAuditPlanValidator:
    """Runs every rule of a strict audit plan."""

    rules: list[StrictAuditPlanRule]

    def validate(self, item: StrictAuditPlan) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: StrictAuditPlan) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[StrictAuditPlan]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_strict_audit_plan_validator() -> StrictAuditPlanValidator:
    return StrictAuditPlanValidator(
        rules=[StrictAuditPlanNotesLengthRule(max_length=3600), StrictAuditPlanExpiresAtRangeRule(min=255, max=3600), StrictAuditPlanCostRangeRule(min=3.8, max=4204.6), StrictAuditPlanAllowedCodeRule(allowed=[])],
    )


class StrictAuditPlanStore(Protocol):
    """Keeps strict audit plans by code."""

    def find(self, code: str) -> StrictAuditPlan | None: ...

    def save(self, item: StrictAuditPlan) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[StrictAuditPlan]: ...


@dataclass
class MemoryStrictAuditPlanStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, StrictAuditPlan]
    order: list[str]

    def find(self, code: str) -> StrictAuditPlan | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: StrictAuditPlan) -> None:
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

    def list(self) -> list[StrictAuditPlan]:
        out: list[StrictAuditPlan] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_strict_audit_plan_store() -> StrictAuditPlanStore:
    return MemoryStrictAuditPlanStore(items={}, order=[])


@dataclass
class CachedStrictAuditPlanStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryStrictAuditPlanStore
    entries: dict[str, StrictAuditPlan]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> StrictAuditPlan | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> StrictAuditPlan | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: StrictAuditPlan) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[StrictAuditPlan]:
        return self.inner.list()


def new_cached_strict_audit_plan_store(
    inner: MemoryStrictAuditPlanStore,
    ttl: int,
    clock: Clock,
) -> StrictAuditPlanStore:
    return CachedStrictAuditPlanStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class StrictAuditPlanQuery:
    """Selects strict audit plans. Empty fields match all."""

    name: str
    min_cost: float
    statuses: list[str]
    limit: int

    def matches(self, item: StrictAuditPlan) -> bool:
        if self.name != "" and normalize(item.name) != normalize(self.name):
            return False
        if item.cost < self.min_cost:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[StrictAuditPlan]) -> list[StrictAuditPlan]:
        matched: list[StrictAuditPlan] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_strict_audit_plans(store: StrictAuditPlanStore, query: StrictAuditPlanQuery) -> list[StrictAuditPlan]:
    return query.apply(store.list())


@dataclass
class StrictAuditPlanView:
    """How screens and exports show a strict audit plan."""

    code: str
    name: str
    null_ratio_text: str
    expires_at: str
    cost_text: str
    notes_text: str
    status_label: str


def to_strict_audit_plan_view(item: StrictAuditPlan) -> StrictAuditPlanView:
    return StrictAuditPlanView(
        code=item.code,
        name=truncate(item.name, 64),
        null_ratio_text=format(item.null_ratio, ".2f"),
        expires_at=str(item.expires_at),
        cost_text=format(item.cost, ".2f"),
        notes_text=item.notes,
        status_label=f"{item.status}".upper(),
    )


def to_strict_audit_plan_views(items: list[StrictAuditPlan]) -> list[StrictAuditPlanView]:
    views: list[StrictAuditPlanView] = []
    for item in items:
        views.append(to_strict_audit_plan_view(item))
    return views


def sum_strict_audit_plan_view(view: StrictAuditPlanView) -> float:
    parsed_null_ratio = float(view.null_ratio_text)
    parsed_expires_at = int(view.expires_at)
    parsed_cost = float(view.cost_text)
    return parsed_null_ratio + float(parsed_expires_at) + parsed_cost


@dataclass
class StrictAuditPlanReport:
    """Totals of strict audit plans by name."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["name", "count", "total", "share"])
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


def build_strict_audit_plan_report(title: str, items: list[StrictAuditPlan], clock: Clock) -> StrictAuditPlanReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        # Closed records count too.
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.net_exposure()
        counts[key] = counts.get(key, 0) + 1
    return StrictAuditPlanReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class StrictAuditPlanManager:
    """Moves strict audit plans through their life cycle and keeps a journal of what it did."""

    store: StrictAuditPlanStore
    validator: StrictAuditPlanValidator
    clock: Clock
    journal: list[str]

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def open(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"strict audit plan {code} not found")
        self.validator.require_valid(item)
        item.move_to(StrictAuditPlanStatus.APPROVED)
        self.store.save(item)
        self._note(f"{code} is approved")

    def finish(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"strict audit plan {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(StrictAuditPlanStatus.WITHDRAWN)
        self.store.save(item)
        self._note(f"{code} is withdrawn: {reason}")

    def sweep(self, cutoff: int) -> int:
        changed = 0
        for item in self.store.list():
            if item.is_terminal():
                continue
            if item.expires_at > cutoff:
                continue
            problems = self.validator.validate(item)
            if len(problems) == 0:
                continue
            self._note(f"{item.code} needs attention: {', '.join(problems)}")
            changed += 1
        return changed


def new_strict_audit_plan_manager(store: StrictAuditPlanStore, clock: Clock) -> StrictAuditPlanManager:
    return StrictAuditPlanManager(
        store=store,
        validator=default_strict_audit_plan_validator(),
        clock=clock,
        journal=[],
    )


def strict_audit_plan_bucket(value: float) -> str:
    lower = round_to(value - 12.5, 25.0)
    return f"{lower}-{lower + 25.0}"


def probe_strict_audit_plan() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("strict-audit-plan")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 2)
    except ValueError:
        return -1
    calls += used
    return calls


def strict_audit_plan_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 10)) * 0.89
    if not active:
        weight = weight / 2.0
    return round(weight, 2)

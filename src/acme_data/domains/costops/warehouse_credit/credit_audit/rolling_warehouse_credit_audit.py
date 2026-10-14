"""Rolling warehouse credit audits: the record, its validation rules, stores, calculation, reports, policies, and what
it derives from other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.costops.budget.budget_snapshot.manual_budget_rollup import classify_manual_budget_rollup
from acme_data.domains.costops.budget.budget_snapshot.rolling_budget_allocation import RollingBudgetAllocation
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take
from acme_data.kit.numbers import clamp_float, percent
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class RollingWarehouseCreditAuditStatus(StrEnum):
    """Where a rolling warehouse credit audit is in its life cycle."""

    OPEN = "open"
    IN_REVIEW = "in_review"
    RESOLVED = "resolved"
    REOPENED = "reopened"
    ARCHIVED = "archived"


@dataclass
class RollingWarehouseCreditAudit:
    """One rolling warehouse credit audit, with what the planners need to act on it."""

    code: str
    title: str
    threshold: float
    rate: float
    active: bool
    amount: float
    status: RollingWarehouseCreditAuditStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case RollingWarehouseCreditAuditStatus.ARCHIVED:
                return True
        return False

    def can_move_to(self, next_: RollingWarehouseCreditAuditStatus) -> bool:
        match self.status:
            case RollingWarehouseCreditAuditStatus.OPEN:
                match next_:
                    case RollingWarehouseCreditAuditStatus.IN_REVIEW | RollingWarehouseCreditAuditStatus.RESOLVED:
                        return True
                return False
            case RollingWarehouseCreditAuditStatus.IN_REVIEW:
                return next_ == RollingWarehouseCreditAuditStatus.ARCHIVED
            case RollingWarehouseCreditAuditStatus.RESOLVED:
                return next_ == RollingWarehouseCreditAuditStatus.REOPENED or next_ == RollingWarehouseCreditAuditStatus.ARCHIVED
            case RollingWarehouseCreditAuditStatus.REOPENED:
                match next_:
                    case RollingWarehouseCreditAuditStatus.ARCHIVED:
                        return True
                return False
        return False

    def move_to(self, next_: RollingWarehouseCreditAuditStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"rolling warehouse credit audit {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code} / {self.title}"

    def effective_total(self) -> float:
        return round(self.threshold + self.amount, 2)

    def copy(self) -> RollingWarehouseCreditAudit:
        return RollingWarehouseCreditAudit(
            code=self.code,
            title=self.title,
            threshold=self.threshold,
            rate=self.rate,
            active=self.active,
            amount=self.amount,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.title)


def new_rolling_warehouse_credit_audit(code: str, title: str) -> RollingWarehouseCreditAudit:
    """Starts a rolling warehouse credit audit in status open."""
    return RollingWarehouseCreditAudit(
        code=code,
        title=title,
        threshold=0.0,
        rate=0.0,
        active=False,
        amount=0.0,
        status=RollingWarehouseCreditAuditStatus.OPEN,
    )


class RollingWarehouseCreditAuditRule(Protocol):
    """A rule a rolling warehouse credit audit must pass. Check returns its problems, or none."""

    def check(self, item: RollingWarehouseCreditAudit) -> list[str]: ...


@dataclass
class RollingWarehouseCreditAuditCodeLengthRule:
    max_length: int

    def check(self, item: RollingWarehouseCreditAudit) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class RollingWarehouseCreditAuditTitleLengthRule:
    max_length: int

    def check(self, item: RollingWarehouseCreditAudit) -> list[str]:
        size = len(item.title)
        if size > self.max_length:
            return [f"title is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class RollingWarehouseCreditAuditActiveGuardRule:
    limit: float

    def check(self, item: RollingWarehouseCreditAudit) -> list[str]:
        if item.active and item.threshold > self.limit:
            return [f"threshold {item.threshold} exceeds {self.limit} while active"]
        return []


@dataclass
class RollingWarehouseCreditAuditAllowedTitleRule:
    allowed: list[str]

    def check(self, item: RollingWarehouseCreditAudit) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.title) in self.allowed:
            return [f"title {item.title} is missing"]
        return []


@dataclass
class RollingWarehouseCreditAuditValidator:
    """Runs every rule of a rolling warehouse credit audit."""

    rules: list[RollingWarehouseCreditAuditRule]

    def validate(self, item: RollingWarehouseCreditAudit) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: RollingWarehouseCreditAudit) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[RollingWarehouseCreditAudit]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_rolling_warehouse_credit_audit_validator() -> RollingWarehouseCreditAuditValidator:
    return RollingWarehouseCreditAuditValidator(
        rules=[RollingWarehouseCreditAuditCodeLengthRule(max_length=86400), RollingWarehouseCreditAuditTitleLengthRule(max_length=64), RollingWarehouseCreditAuditActiveGuardRule(limit=5.9), RollingWarehouseCreditAuditAllowedTitleRule(allowed=[])],
    )


class RollingWarehouseCreditAuditStore(Protocol):
    """Keeps rolling warehouse credit audits by code."""

    def find(self, code: str) -> RollingWarehouseCreditAudit | None: ...

    def save(self, item: RollingWarehouseCreditAudit) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[RollingWarehouseCreditAudit]: ...


@dataclass
class MemoryRollingWarehouseCreditAuditStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, RollingWarehouseCreditAudit]
    order: list[str]

    def find(self, code: str) -> RollingWarehouseCreditAudit | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: RollingWarehouseCreditAudit) -> None:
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

    def list(self) -> list[RollingWarehouseCreditAudit]:
        out: list[RollingWarehouseCreditAudit] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_rolling_warehouse_credit_audit_store() -> RollingWarehouseCreditAuditStore:
    return MemoryRollingWarehouseCreditAuditStore(items={}, order=[])


@dataclass
class CachedRollingWarehouseCreditAuditStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryRollingWarehouseCreditAuditStore
    entries: dict[str, RollingWarehouseCreditAudit]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> RollingWarehouseCreditAudit | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> RollingWarehouseCreditAudit | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: RollingWarehouseCreditAudit) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[RollingWarehouseCreditAudit]:
        return self.inner.list()


def new_cached_rolling_warehouse_credit_audit_store(
    inner: MemoryRollingWarehouseCreditAuditStore,
    ttl: int,
    clock: Clock,
) -> RollingWarehouseCreditAuditStore:
    return CachedRollingWarehouseCreditAuditStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class RollingWarehouseCreditAuditQuery:
    """Selects rolling warehouse credit audits. Empty fields match all."""

    title: str
    min_rate: float
    statuses: list[str]
    limit: int

    def matches(self, item: RollingWarehouseCreditAudit) -> bool:
        if self.title != "" and normalize(item.title) != normalize(self.title):
            return False
        if item.rate < self.min_rate:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[RollingWarehouseCreditAudit]) -> list[RollingWarehouseCreditAudit]:
        matched: list[RollingWarehouseCreditAudit] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_rolling_warehouse_credit_audits(
    store: RollingWarehouseCreditAuditStore,
    query: RollingWarehouseCreditAuditQuery,
) -> list[RollingWarehouseCreditAudit]:
    return query.apply(store.list())


class RollingWarehouseCreditAuditStep(Protocol):
    """One step of the rolling warehouse credit audit calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: RollingWarehouseCreditAudit, value: float) -> float: ...


@dataclass
class MinimumRollingWarehouseCreditAuditAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: RollingWarehouseCreditAudit, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class TitleRollingWarehouseCreditAuditAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by title"

    def adjust(self, item: RollingWarehouseCreditAudit, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class TieredRollingWarehouseCreditAuditAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: RollingWarehouseCreditAudit, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class PercentRollingWarehouseCreditAuditAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: RollingWarehouseCreditAudit, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class RollingWarehouseCreditAuditEngine:
    """Runs the rolling warehouse credit audit steps in order and keeps a trace of each."""

    steps: list[RollingWarehouseCreditAuditStep]
    trace: list[str]
    floor: float
    ceiling: float

    def run(self, item: RollingWarehouseCreditAudit) -> float:
        current = item.effective_total()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[RollingWarehouseCreditAudit]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.run(item)
        return results


def default_rolling_warehouse_credit_audit_engine() -> RollingWarehouseCreditAuditEngine:
    return RollingWarehouseCreditAuditEngine(
        steps=[MinimumRollingWarehouseCreditAuditAdjuster(minimum=46.7), TitleRollingWarehouseCreditAuditAdjuster(factors={"retail": 1.15, "central": 1.18, "online": 1.36}), TieredRollingWarehouseCreditAuditAdjuster(bounds=[2900.0, 7717.0], rates=[0.91, 0.88]), PercentRollingWarehouseCreditAuditAdjuster(percent=-14.0)],
        trace=[],
        floor=1.3,
        ceiling=45783.1,
    )


@dataclass
class RollingWarehouseCreditAuditReport:
    """Totals of rolling warehouse credit audits by title."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["title", "count", "total", "share"])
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


def build_rolling_warehouse_credit_audit_report(
    title: str,
    items: list[RollingWarehouseCreditAudit],
    clock: Clock,
) -> RollingWarehouseCreditAuditReport:
    groups: dict[str, list[RollingWarehouseCreditAudit]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[RollingWarehouseCreditAudit] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.effective_total()), 2)
        counts[key] = len(members)
    return RollingWarehouseCreditAuditReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def probe_rolling_warehouse_credit_audit() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("rolling-warehouse-credit-audit")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 4)
    except ValueError:
        return -1
    calls += used
    return calls


def rolling_warehouse_credit_audit_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 20752.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 20752.0:
            break
        spent += amount
        accepted += 1
    return accepted


def normalize_rolling_warehouse_credit_audit_code(code: str) -> str:
    """Puts a rolling warehouse credit audit code in its canonical RWCA- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("RWCA-"):
        return clean
    return f"RWCA-{clean.replace(' ', '-')}"


def summarize_rolling_budget_allocations_for_audit(items: list[RollingBudgetAllocation]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.net_volume()
    return totals


def derive_rolling_warehouse_credit_audits_from_allocation(
    items: list[RollingBudgetAllocation],
) -> list[RollingWarehouseCreditAudit]:
    out: list[RollingWarehouseCreditAudit] = []
    for item in items:
        derived = new_rolling_warehouse_credit_audit(item.code + "-draft", item.display_label())
        out.append(derived)
    return out


def rank_rolling_warehouse_credit_audit(item: RollingWarehouseCreditAudit) -> str:
    return classify_manual_budget_rollup(item.effective_total())

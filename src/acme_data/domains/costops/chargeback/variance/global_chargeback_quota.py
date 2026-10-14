"""Global chargeback quotas: the record, its validation rules, stores, calculation, reports, policies, and what it
derives from other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.costops.budget.summary.lenient_budget_rule import (
    LenientBudgetRule,
    lenient_budget_rule_weight,
)
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import percent, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class GlobalChargebackQuotaStatus(StrEnum):
    """Where a global chargeback quota is in its life cycle."""

    NEW = "new"
    QUEUED = "queued"
    RUNNING = "running"
    DONE = "done"
    FAILED = "failed"


@dataclass
class GlobalChargebackQuota:
    """The record of a global chargeback quota and its current status."""

    code: str
    title: str
    region: str
    ceiling: float
    tags: list[str]
    floor_value: float
    status: GlobalChargebackQuotaStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case GlobalChargebackQuotaStatus.FAILED:
                return True
        return False

    def can_move_to(self, next_: GlobalChargebackQuotaStatus) -> bool:
        match self.status:
            case GlobalChargebackQuotaStatus.NEW:
                return next_ == GlobalChargebackQuotaStatus.RUNNING or next_ == GlobalChargebackQuotaStatus.DONE
            case GlobalChargebackQuotaStatus.QUEUED:
                return next_ == GlobalChargebackQuotaStatus.RUNNING
            case GlobalChargebackQuotaStatus.RUNNING:
                match next_:
                    case GlobalChargebackQuotaStatus.DONE:
                        return True
                return False
            case GlobalChargebackQuotaStatus.DONE:
                return next_ == GlobalChargebackQuotaStatus.FAILED
        return False

    def move_to(self, next_: GlobalChargebackQuotaStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"global chargeback quota {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code} [{self.title}]"

    def has_tag(self, tag: str) -> bool:
        for candidate in self.tags:
            if normalize(candidate) == normalize(tag):
                return True
        return False

    def weighted_total(self) -> float:
        return round(self.floor_value - self.ceiling, 2)

    def copy(self) -> GlobalChargebackQuota:
        return GlobalChargebackQuota(
            code=self.code,
            title=self.title,
            region=self.region,
            ceiling=self.ceiling,
            tags=self.tags,
            floor_value=self.floor_value,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.region)


def new_global_chargeback_quota(code: str, title: str) -> GlobalChargebackQuota:
    """Starts a global chargeback quota in status new."""
    return GlobalChargebackQuota(
        code=code,
        title=title,
        region="",
        ceiling=0.0,
        tags=[],
        floor_value=0.0,
        status=GlobalChargebackQuotaStatus.NEW,
    )


class GlobalChargebackQuotaRule(Protocol):
    """A rule a global chargeback quota must pass. Check returns its problems, or none."""

    def check(self, item: GlobalChargebackQuota) -> list[str]: ...


@dataclass
class GlobalChargebackQuotaRequiredCodeRule:
    message: str

    def check(self, item: GlobalChargebackQuota) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class GlobalChargebackQuotaFloorValueRangeRule:
    min: float
    max: float

    def check(self, item: GlobalChargebackQuota) -> list[str]:
        value = item.floor_value
        if value < self.min or value > self.max:
            return [f"floor value {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class GlobalChargebackQuotaCodeLengthRule:
    max_length: int

    def check(self, item: GlobalChargebackQuota) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class GlobalChargebackQuotaTitleLengthRule:
    max_length: int

    def check(self, item: GlobalChargebackQuota) -> list[str]:
        size = len(item.title)
        if size > self.max_length:
            return [f"title is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class GlobalChargebackQuotaCeilingRangeRule:
    min: float
    max: float

    def check(self, item: GlobalChargebackQuota) -> list[str]:
        value = item.ceiling
        problems: list[str] = []
        if value < self.min:
            problems.append(f"ceiling {value} is below {self.min}")
        if value > self.max:
            problems.append(f"ceiling {value} is above {self.max}")
        return problems


@dataclass
class GlobalChargebackQuotaValidator:
    """Runs every rule of a global chargeback quota."""

    rules: list[GlobalChargebackQuotaRule]

    def validate(self, item: GlobalChargebackQuota) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: GlobalChargebackQuota) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[GlobalChargebackQuota]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_global_chargeback_quota_validator() -> GlobalChargebackQuotaValidator:
    return GlobalChargebackQuotaValidator(
        rules=[GlobalChargebackQuotaRequiredCodeRule(message="global chargeback quota needs a value"), GlobalChargebackQuotaFloorValueRangeRule(min=7.3, max=369.7), GlobalChargebackQuotaCodeLengthRule(max_length=16), GlobalChargebackQuotaTitleLengthRule(max_length=80), GlobalChargebackQuotaCeilingRangeRule(min=0.5, max=2721.3)],
    )


class GlobalChargebackQuotaStore(Protocol):
    """Keeps global chargeback quotas by code."""

    def find(self, code: str) -> GlobalChargebackQuota | None: ...

    def save(self, item: GlobalChargebackQuota) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[GlobalChargebackQuota]: ...


@dataclass
class MemoryGlobalChargebackQuotaStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, GlobalChargebackQuota]
    order: list[str]

    def find(self, code: str) -> GlobalChargebackQuota | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: GlobalChargebackQuota) -> None:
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

    def list(self) -> list[GlobalChargebackQuota]:
        out: list[GlobalChargebackQuota] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_global_chargeback_quota_store() -> GlobalChargebackQuotaStore:
    return MemoryGlobalChargebackQuotaStore(items={}, order=[])


@dataclass
class CachedGlobalChargebackQuotaStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryGlobalChargebackQuotaStore
    entries: dict[str, GlobalChargebackQuota]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> GlobalChargebackQuota | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> GlobalChargebackQuota | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: GlobalChargebackQuota) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[GlobalChargebackQuota]:
        return self.inner.list()


def new_cached_global_chargeback_quota_store(
    inner: MemoryGlobalChargebackQuotaStore,
    ttl: int,
    clock: Clock,
) -> GlobalChargebackQuotaStore:
    return CachedGlobalChargebackQuotaStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class GlobalChargebackQuotaQuery:
    """Selects global chargeback quotas. Empty fields match all."""

    region: str
    min_floor_value: float
    statuses: list[str]
    limit: int

    def matches(self, item: GlobalChargebackQuota) -> bool:
        if self.region != "" and normalize(item.region) != normalize(self.region):
            return False
        if item.floor_value < self.min_floor_value:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[GlobalChargebackQuota]) -> list[GlobalChargebackQuota]:
        matched: list[GlobalChargebackQuota] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_global_chargeback_quotas(
    store: GlobalChargebackQuotaStore,
    query: GlobalChargebackQuotaQuery,
) -> list[GlobalChargebackQuota]:
    return query.apply(store.list())


class GlobalChargebackQuotaModifier(Protocol):
    """One step of the global chargeback quota calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: GlobalChargebackQuota, value: float) -> float: ...


@dataclass
class RegionGlobalChargebackQuotaAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by region"

    def adjust(self, item: GlobalChargebackQuota, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class FlaggedGlobalChargebackQuotaAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: GlobalChargebackQuota, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class GlobalChargebackQuotaCeilingOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus ceiling times {self.weight}"

    def adjust(self, item: GlobalChargebackQuota, value: float) -> float:
        return value + item.ceiling * self.weight


@dataclass
class GlobalChargebackQuotaEngine:
    """Runs the global chargeback quota steps in order and keeps a trace of each."""

    steps: list[GlobalChargebackQuotaModifier]
    trace: list[str]
    floor: float
    ceiling: float

    def compute(self, item: GlobalChargebackQuota) -> float:
        current = item.weighted_total()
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

    def evaluate_all(self, items: list[GlobalChargebackQuota]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.compute(item)
        return results


def default_global_chargeback_quota_engine(flags: Registry) -> GlobalChargebackQuotaEngine:
    return GlobalChargebackQuotaEngine(
        steps=[RegionGlobalChargebackQuotaAdjuster(factors={"north": 0.73, "retail": 0.85}), FlaggedGlobalChargebackQuotaAdjuster(flags=flags, flag="global-chargeback-quota-default", percent=3.8), GlobalChargebackQuotaCeilingOffsetAdjuster(weight=1.37)],
        trace=[],
        floor=3.4,
        ceiling=5350.5,
    )


@dataclass
class GlobalChargebackQuotaReport:
    """Totals of global chargeback quotas by region."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["region", "count", "total", "share"])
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


def build_global_chargeback_quota_report(
    title: str,
    items: list[GlobalChargebackQuota],
    clock: Clock,
) -> GlobalChargebackQuotaReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        if item.is_terminal():
            continue
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.weighted_total()
        counts[key] = counts.get(key, 0) + 1
    return GlobalChargebackQuotaReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def probe_global_chargeback_quota() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("global-chargeback-quota")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 1)
    except ValueError:
        return -1
    calls += used
    return calls


def global_chargeback_quota_bucket(value: float) -> str:
    lower = round_to(value - 25.0, 50.0)
    return f"{lower}-{lower + 50.0}"


def summarize_lenient_budget_rules_for_quota(items: list[LenientBudgetRule]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.measured_value()
    return totals


def derive_global_chargeback_quotas_from_rule(items: list[LenientBudgetRule]) -> list[GlobalChargebackQuota]:
    out: list[GlobalChargebackQuota] = []
    for item in items:
        derived = new_global_chargeback_quota(item.code + "-draft", item.display_label())
        out.append(derived)
    return out


def resolve_global_chargeback_quota(item: GlobalChargebackQuota) -> float:
    return lenient_budget_rule_weight(7, True)

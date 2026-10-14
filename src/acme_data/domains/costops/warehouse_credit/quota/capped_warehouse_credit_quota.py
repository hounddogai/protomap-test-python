"""Capped warehouse credit quotas: the record, its validation rules, stores, calculation, workflow, policies, and what
it derives from other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.costops.budget.notice.legacy_budget_notice import legacy_budget_notice_bucket
from acme_data.domains.costops.budget.notice.primary_budget_override import PrimaryBudgetOverride
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.flags import Registry
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize


class CappedWarehouseCreditQuotaStatus(StrEnum):
    """Where a capped warehouse credit quota is in its life cycle."""

    NEW = "new"
    QUEUED = "queued"
    RUNNING = "running"
    DONE = "done"
    FAILED = "failed"


@dataclass
class CappedWarehouseCreditQuota:
    """A capped warehouse credit quota as the warehouse credit team keeps it."""

    code: str
    label: str
    amount: float
    job_id: str
    limit: int
    sequence: int
    status: CappedWarehouseCreditQuotaStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case CappedWarehouseCreditQuotaStatus.FAILED:
                return True
        return False

    def can_move_to(self, next_: CappedWarehouseCreditQuotaStatus) -> bool:
        match self.status:
            case CappedWarehouseCreditQuotaStatus.NEW:
                match next_:
                    case CappedWarehouseCreditQuotaStatus.RUNNING | CappedWarehouseCreditQuotaStatus.DONE:
                        return True
                return False
            case CappedWarehouseCreditQuotaStatus.QUEUED:
                match next_:
                    case CappedWarehouseCreditQuotaStatus.FAILED:
                        return True
                return False
            case CappedWarehouseCreditQuotaStatus.RUNNING:
                match next_:
                    case CappedWarehouseCreditQuotaStatus.FAILED:
                        return True
                return False
            case CappedWarehouseCreditQuotaStatus.DONE:
                match next_:
                    case CappedWarehouseCreditQuotaStatus.FAILED:
                        return True
                return False
        return False

    def move_to(self, next_: CappedWarehouseCreditQuotaStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"capped warehouse credit quota {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{self.code}: {self.label}"

    def weighted_load(self) -> float:
        return round(float(self.sequence) - float(self.limit), 2)

    def copy(self) -> CappedWarehouseCreditQuota:
        return CappedWarehouseCreditQuota(
            code=self.code,
            label=self.label,
            amount=self.amount,
            job_id=self.job_id,
            limit=self.limit,
            sequence=self.sequence,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.label)


def new_capped_warehouse_credit_quota(code: str, label: str) -> CappedWarehouseCreditQuota:
    """Starts a capped warehouse credit quota in status new."""
    return CappedWarehouseCreditQuota(
        code=code,
        label=label,
        amount=0.0,
        job_id="",
        limit=0,
        sequence=0,
        status=CappedWarehouseCreditQuotaStatus.NEW,
    )


class CappedWarehouseCreditQuotaRule(Protocol):
    """A rule a capped warehouse credit quota must pass. Check returns its problems, or none."""

    def check(self, item: CappedWarehouseCreditQuota) -> list[str]: ...


@dataclass
class CappedWarehouseCreditQuotaJobIdLengthRule:
    max_length: int

    def check(self, item: CappedWarehouseCreditQuota) -> list[str]:
        size = len(item.job_id)
        if size > self.max_length:
            return [f"job id is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class CappedWarehouseCreditQuotaLimitRangeRule:
    min: int
    max: int

    def check(self, item: CappedWarehouseCreditQuota) -> list[str]:
        value = item.limit
        if value < self.min or value > self.max:
            return [f"limit {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class CappedWarehouseCreditQuotaSequenceRangeRule:
    min: int
    max: int

    def check(self, item: CappedWarehouseCreditQuota) -> list[str]:
        value = item.sequence
        problems: list[str] = []
        if value < self.min:
            problems.append(f"sequence {value} is below {self.min}")
        if value > self.max:
            problems.append(f"sequence {value} is above {self.max}")
        return problems


@dataclass
class CappedWarehouseCreditQuotaValidator:
    """Runs every rule of a capped warehouse credit quota."""

    rules: list[CappedWarehouseCreditQuotaRule]

    def validate(self, item: CappedWarehouseCreditQuota) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: CappedWarehouseCreditQuota) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[CappedWarehouseCreditQuota]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_capped_warehouse_credit_quota_validator() -> CappedWarehouseCreditQuotaValidator:
    return CappedWarehouseCreditQuotaValidator(
        rules=[CappedWarehouseCreditQuotaJobIdLengthRule(max_length=32), CappedWarehouseCreditQuotaLimitRangeRule(min=16, max=86400), CappedWarehouseCreditQuotaSequenceRangeRule(min=255, max=255)],
    )


class CappedWarehouseCreditQuotaStore(Protocol):
    """Keeps capped warehouse credit quotas by code."""

    def find(self, code: str) -> CappedWarehouseCreditQuota | None: ...

    def save(self, item: CappedWarehouseCreditQuota) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[CappedWarehouseCreditQuota]: ...


@dataclass
class MemoryCappedWarehouseCreditQuotaStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, CappedWarehouseCreditQuota]
    order: list[str]

    def find(self, code: str) -> CappedWarehouseCreditQuota | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: CappedWarehouseCreditQuota) -> None:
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

    def list(self) -> list[CappedWarehouseCreditQuota]:
        out: list[CappedWarehouseCreditQuota] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_capped_warehouse_credit_quota_store() -> CappedWarehouseCreditQuotaStore:
    return MemoryCappedWarehouseCreditQuotaStore(items={}, order=[])


@dataclass
class CachedCappedWarehouseCreditQuotaStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryCappedWarehouseCreditQuotaStore
    entries: dict[str, CappedWarehouseCreditQuota]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> CappedWarehouseCreditQuota | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> CappedWarehouseCreditQuota | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: CappedWarehouseCreditQuota) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[CappedWarehouseCreditQuota]:
        return self.inner.list()


def new_cached_capped_warehouse_credit_quota_store(
    inner: MemoryCappedWarehouseCreditQuotaStore,
    ttl: int,
    clock: Clock,
) -> CappedWarehouseCreditQuotaStore:
    return CachedCappedWarehouseCreditQuotaStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class CappedWarehouseCreditQuotaQuery:
    """Selects capped warehouse credit quotas. Empty fields match all."""

    label: str
    min_sequence: int
    statuses: list[str]
    limit: int

    def matches(self, item: CappedWarehouseCreditQuota) -> bool:
        if self.label != "" and normalize(item.label) != normalize(self.label):
            return False
        if item.sequence < self.min_sequence:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[CappedWarehouseCreditQuota]) -> list[CappedWarehouseCreditQuota]:
        matched: list[CappedWarehouseCreditQuota] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_capped_warehouse_credit_quotas(
    store: CappedWarehouseCreditQuotaStore,
    query: CappedWarehouseCreditQuotaQuery,
) -> list[CappedWarehouseCreditQuota]:
    return query.apply(store.list())


class CappedWarehouseCreditQuotaStep(Protocol):
    """One step of the capped warehouse credit quota calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: CappedWarehouseCreditQuota, value: float) -> float: ...


@dataclass
class CappedWarehouseCreditQuotaSequenceOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus sequence times {self.weight}"

    def adjust(self, item: CappedWarehouseCreditQuota, value: float) -> float:
        return value + float(item.sequence) * self.weight


@dataclass
class CapCappedWarehouseCreditQuotaAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: CappedWarehouseCreditQuota, value: float) -> float:
        return min(value, self.cap)


@dataclass
class LabelCappedWarehouseCreditQuotaAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by label"

    def adjust(self, item: CappedWarehouseCreditQuota, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class PercentCappedWarehouseCreditQuotaAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: CappedWarehouseCreditQuota, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class TieredCappedWarehouseCreditQuotaAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: CappedWarehouseCreditQuota, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class FlaggedCappedWarehouseCreditQuotaAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: CappedWarehouseCreditQuota, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class CappedWarehouseCreditQuotaEngine:
    """Runs the capped warehouse credit quota steps in order and keeps a trace of each."""

    steps: list[CappedWarehouseCreditQuotaStep]
    trace: list[str]
    floor: float
    ceiling: float

    def run(self, item: CappedWarehouseCreditQuota) -> float:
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

    def evaluate_all(self, items: list[CappedWarehouseCreditQuota]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.run(item)
        return results


def default_capped_warehouse_credit_quota_engine(flags: Registry) -> CappedWarehouseCreditQuotaEngine:
    return CappedWarehouseCreditQuotaEngine(
        steps=[CappedWarehouseCreditQuotaSequenceOffsetAdjuster(weight=1.8), CapCappedWarehouseCreditQuotaAdjuster(cap=48095.0), LabelCappedWarehouseCreditQuotaAdjuster(factors={"west": 1.01, "north": 1.37, "east": 1.33}), PercentCappedWarehouseCreditQuotaAdjuster(percent=-10.8), TieredCappedWarehouseCreditQuotaAdjuster(bounds=[2374.0, 5357.0, 9084.0, 9624.0], rates=[1.1, 1.11, 0.91, 0.83]), FlaggedCappedWarehouseCreditQuotaAdjuster(flags=flags, flag="capped-warehouse-credit-quota-rolling", percent=7.6)],
        trace=[],
        floor=0.1,
        ceiling=11049.6,
    )


@dataclass
class CappedWarehouseCreditQuotaDesk:
    """Moves capped warehouse credit quotas through their life cycle and keeps a journal of what it did."""

    store: CappedWarehouseCreditQuotaStore
    validator: CappedWarehouseCreditQuotaValidator
    clock: Clock
    journal: list[str]
    engine: CappedWarehouseCreditQuotaEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def submit(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"capped warehouse credit quota {code} not found")
        self.validator.require_valid(item)
        item.move_to(CappedWarehouseCreditQuotaStatus.QUEUED)
        self.store.save(item)
        self._note(f"{code} is queued")

    def settle(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"capped warehouse credit quota {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(CappedWarehouseCreditQuotaStatus.FAILED)
        self.store.save(item)
        self._note(f"{code} is failed: {reason}")

    def estimate(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"capped warehouse credit quota {code} not found")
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


def new_capped_warehouse_credit_quota_desk(
    store: CappedWarehouseCreditQuotaStore,
    clock: Clock,
    flags: Registry,
) -> CappedWarehouseCreditQuotaDesk:
    return CappedWarehouseCreditQuotaDesk(
        store=store,
        validator=default_capped_warehouse_credit_quota_validator(),
        clock=clock,
        journal=[],
        engine=default_capped_warehouse_credit_quota_engine(flags),
    )


def capped_warehouse_credit_quota_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    # No grace period.
    return span // 3600


def probe_capped_warehouse_credit_quota() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("capped-warehouse-credit-quota")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 3)
    except ValueError:
        return -1
    calls += used
    return calls


def summarize_primary_budget_overrides_for_quota(items: list[PrimaryBudgetOverride]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.measured_value()
    return totals


def derive_capped_warehouse_credit_quotas_from_override(
    items: list[PrimaryBudgetOverride],
) -> list[CappedWarehouseCreditQuota]:
    out: list[CappedWarehouseCreditQuota] = []
    for item in items:
        derived = new_capped_warehouse_credit_quota(item.code + "-next", item.display_label())
        out.append(derived)
    return out


def classify_capped_warehouse_credit_quota(item: CappedWarehouseCreditQuota) -> str:
    return legacy_budget_notice_bucket(item.weighted_load())

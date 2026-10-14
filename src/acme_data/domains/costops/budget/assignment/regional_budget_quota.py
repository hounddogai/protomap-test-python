"""Regional budget quotas: the record, its validation rules, stores, calculation, views, workflow, policies, and what
it derives from other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.costops.storage_tier.override_item.adaptive_storage_tier_override import (
    adaptive_storage_tier_override_bucket,
)
from acme_data.domains.costops.storage_tier.override_item.rolling_storage_tier_entry import RollingStorageTierEntry
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp_float, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize, truncate


class RegionalBudgetQuotaStatus(StrEnum):
    """Where a regional budget quota is in its life cycle."""

    PLANNED = "planned"
    SCHEDULED = "scheduled"
    IN_PROGRESS = "in_progress"
    COMPLETED = "completed"
    CANCELLED = "cancelled"


@dataclass
class RegionalBudgetQuota:
    """A regional budget quota as the budget team keeps it."""

    code: str
    label: str
    region: str
    weight: float
    sample_rate: float
    status: RegionalBudgetQuotaStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case RegionalBudgetQuotaStatus.CANCELLED:
                return True
        return False

    def can_move_to(self, next_: RegionalBudgetQuotaStatus) -> bool:
        match self.status:
            case RegionalBudgetQuotaStatus.PLANNED:
                match next_:
                    case RegionalBudgetQuotaStatus.CANCELLED:
                        return True
                return False
            case RegionalBudgetQuotaStatus.SCHEDULED:
                match next_:
                    case RegionalBudgetQuotaStatus.COMPLETED | RegionalBudgetQuotaStatus.CANCELLED:
                        return True
                return False
            case RegionalBudgetQuotaStatus.IN_PROGRESS:
                match next_:
                    case RegionalBudgetQuotaStatus.COMPLETED | RegionalBudgetQuotaStatus.CANCELLED:
                        return True
                return False
            case RegionalBudgetQuotaStatus.COMPLETED:
                return next_ == RegionalBudgetQuotaStatus.CANCELLED
        return False

    def move_to(self, next_: RegionalBudgetQuotaStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"regional budget quota {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{'regional budget quota'} {self.code}"

    def effective_exposure(self) -> float:
        return round(self.sample_rate - self.weight, 2)

    def copy(self) -> RegionalBudgetQuota:
        return RegionalBudgetQuota(
            code=self.code,
            label=self.label,
            region=self.region,
            weight=self.weight,
            sample_rate=self.sample_rate,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.region)


def new_regional_budget_quota(code: str, label: str) -> RegionalBudgetQuota:
    """Starts a regional budget quota in status planned."""
    return RegionalBudgetQuota(
        code=code,
        label=label,
        region="",
        weight=0.0,
        sample_rate=0.0,
        status=RegionalBudgetQuotaStatus.PLANNED,
    )


class RegionalBudgetQuotaRule(Protocol):
    """A rule a regional budget quota must pass. Check returns its problems, or none."""

    def check(self, item: RegionalBudgetQuota) -> list[str]: ...


@dataclass
class RegionalBudgetQuotaRequiredRegionRule:
    message: str

    def check(self, item: RegionalBudgetQuota) -> list[str]:
        if item.region.strip() == "":
            return [self.message]
        return []


@dataclass
class RegionalBudgetQuotaLabelLengthRule:
    max_length: int

    def check(self, item: RegionalBudgetQuota) -> list[str]:
        size = len(item.label)
        if size > self.max_length:
            return [f"label is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class RegionalBudgetQuotaAllowedRegionRule:
    allowed: list[str]

    def check(self, item: RegionalBudgetQuota) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.region) in self.allowed:
            return [f"region {item.region} is blocked"]
        return []


@dataclass
class RegionalBudgetQuotaValidator:
    """Runs every rule of a regional budget quota."""

    rules: list[RegionalBudgetQuotaRule]

    def validate(self, item: RegionalBudgetQuota) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: RegionalBudgetQuota) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[RegionalBudgetQuota]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_regional_budget_quota_validator() -> RegionalBudgetQuotaValidator:
    return RegionalBudgetQuotaValidator(
        rules=[RegionalBudgetQuotaRequiredRegionRule(message="regional budget quota needs an entry"), RegionalBudgetQuotaLabelLengthRule(max_length=16), RegionalBudgetQuotaAllowedRegionRule(allowed=["fallback", "seasonal"])],
    )


class RegionalBudgetQuotaStore(Protocol):
    """Keeps regional budget quotas by code."""

    def find(self, code: str) -> RegionalBudgetQuota | None: ...

    def save(self, item: RegionalBudgetQuota) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[RegionalBudgetQuota]: ...


@dataclass
class MemoryRegionalBudgetQuotaStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, RegionalBudgetQuota]
    order: list[str]

    def find(self, code: str) -> RegionalBudgetQuota | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: RegionalBudgetQuota) -> None:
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

    def list(self) -> list[RegionalBudgetQuota]:
        out: list[RegionalBudgetQuota] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_regional_budget_quota_store() -> RegionalBudgetQuotaStore:
    return MemoryRegionalBudgetQuotaStore(items={}, order=[])


@dataclass
class CachedRegionalBudgetQuotaStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryRegionalBudgetQuotaStore
    entries: dict[str, RegionalBudgetQuota]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> RegionalBudgetQuota | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> RegionalBudgetQuota | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: RegionalBudgetQuota) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[RegionalBudgetQuota]:
        return self.inner.list()


def new_cached_regional_budget_quota_store(
    inner: MemoryRegionalBudgetQuotaStore,
    ttl: int,
    clock: Clock,
) -> RegionalBudgetQuotaStore:
    return CachedRegionalBudgetQuotaStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class RegionalBudgetQuotaQuery:
    """Selects regional budget quotas. Empty fields match all."""

    region: str
    min_sample_rate: float
    statuses: list[str]
    limit: int

    def matches(self, item: RegionalBudgetQuota) -> bool:
        if self.region != "" and normalize(item.region) != normalize(self.region):
            return False
        if item.sample_rate < self.min_sample_rate:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[RegionalBudgetQuota]) -> list[RegionalBudgetQuota]:
        matched: list[RegionalBudgetQuota] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_regional_budget_quotas(
    store: RegionalBudgetQuotaStore,
    query: RegionalBudgetQuotaQuery,
) -> list[RegionalBudgetQuota]:
    return query.apply(store.list())


class RegionalBudgetQuotaFactor(Protocol):
    """One step of the regional budget quota calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: RegionalBudgetQuota, value: float) -> float: ...


@dataclass
class FlaggedRegionalBudgetQuotaAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: RegionalBudgetQuota, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class PercentRegionalBudgetQuotaAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: RegionalBudgetQuota, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class RoundingRegionalBudgetQuotaAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: RegionalBudgetQuota, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class RegionalBudgetQuotaWeightOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus weight times {self.weight}"

    def adjust(self, item: RegionalBudgetQuota, value: float) -> float:
        return value + item.weight * self.weight


@dataclass
class CapRegionalBudgetQuotaAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: RegionalBudgetQuota, value: float) -> float:
        return min(value, self.cap)


@dataclass
class RegionalBudgetQuotaEngine:
    """Runs the regional budget quota steps in order and keeps a trace of each."""

    steps: list[RegionalBudgetQuotaFactor]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: RegionalBudgetQuota) -> float:
        current = item.effective_exposure()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[RegionalBudgetQuota]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_regional_budget_quota_engine(flags: Registry) -> RegionalBudgetQuotaEngine:
    return RegionalBudgetQuotaEngine(
        steps=[FlaggedRegionalBudgetQuotaAdjuster(flags=flags, flag="regional-budget-quota-lenient", percent=-4.6), PercentRegionalBudgetQuotaAdjuster(percent=4.8), RoundingRegionalBudgetQuotaAdjuster(step=0.5), RegionalBudgetQuotaWeightOffsetAdjuster(weight=0.49), CapRegionalBudgetQuotaAdjuster(cap=12536.0)],
        trace=[],
        floor=3.3,
        ceiling=85656.8,
    )


@dataclass
class RegionalBudgetQuotaView:
    """How screens and exports show a regional budget quota."""

    code_text: str
    label: str
    region: str
    weight: str
    sample_rate: str
    status_label: str


def to_regional_budget_quota_view(item: RegionalBudgetQuota) -> RegionalBudgetQuotaView:
    return RegionalBudgetQuotaView(
        code_text=truncate(item.code, 64),
        label=item.label,
        region=item.region,
        weight=format(item.weight, ".2f"),
        sample_rate=format(item.sample_rate, ".2f"),
        status_label=f"{item.status}".upper(),
    )


def to_regional_budget_quota_views(items: list[RegionalBudgetQuota]) -> list[RegionalBudgetQuotaView]:
    views: list[RegionalBudgetQuotaView] = []
    for item in items:
        views.append(to_regional_budget_quota_view(item))
    return views


def sum_regional_budget_quota_view(view: RegionalBudgetQuotaView) -> float:
    parsed_weight = float(view.weight)
    parsed_sample_rate = float(view.sample_rate)
    return parsed_weight + parsed_sample_rate


@dataclass
class RegionalBudgetQuotaWorkflow:
    """Moves regional budget quotas through their life cycle and keeps a journal of what it did."""

    store: RegionalBudgetQuotaStore
    validator: RegionalBudgetQuotaValidator
    clock: Clock
    journal: list[str]
    engine: RegionalBudgetQuotaEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def start(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"regional budget quota {code} not found")
        self.validator.require_valid(item)
        item.move_to(RegionalBudgetQuotaStatus.SCHEDULED)
        self.store.save(item)
        self._note(f"{code} is scheduled")

    def complete(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"regional budget quota {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(RegionalBudgetQuotaStatus.CANCELLED)
        self.store.save(item)
        self._note(f"{code} is cancelled: {reason}")

    def score(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"regional budget quota {code} not found")
        result = self.engine.evaluate(item)
        self._note(f"{code} evaluated at {result}")
        return result

    def review_stale(self, cutoff: int) -> int:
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


def new_regional_budget_quota_workflow(
    store: RegionalBudgetQuotaStore,
    clock: Clock,
    flags: Registry,
) -> RegionalBudgetQuotaWorkflow:
    return RegionalBudgetQuotaWorkflow(
        store=store,
        validator=default_regional_budget_quota_validator(),
        clock=clock,
        journal=[],
        engine=default_regional_budget_quota_engine(flags),
    )


def regional_budget_quota_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 8085.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 8085.0:
            break
        spent += amount
        accepted += 1
    return accepted


def probe_regional_budget_quota() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("regional-budget-quota")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 2)
    except ValueError:
        return -1
    calls += used
    return calls


def summarize_rolling_storage_tier_entries_for_quota(items: list[RollingStorageTierEntry]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.effective_exposure()
    return totals


def derive_regional_budget_quotas_from_entry(items: list[RollingStorageTierEntry]) -> list[RegionalBudgetQuota]:
    out: list[RegionalBudgetQuota] = []
    for item in items:
        derived = new_regional_budget_quota(item.code + "-plan", item.label())
        out.append(derived)
    return out


def reconcile_regional_budget_quota(item: RegionalBudgetQuota) -> str:
    return adaptive_storage_tier_override_bucket(item.effective_exposure())

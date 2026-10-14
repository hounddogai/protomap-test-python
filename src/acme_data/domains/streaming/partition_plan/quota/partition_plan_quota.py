"""Partition plan quotas: the record, its validation rules, stores, calculation, workflow, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.flags import Registry
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize


class PartitionPlanQuotaStatus(StrEnum):
    """Where a partition plan quota is in its life cycle."""

    PROPOSED = "proposed"
    APPROVED = "approved"
    REJECTED = "rejected"
    WITHDRAWN = "withdrawn"


@dataclass
class PartitionPlanQuota:
    """One partition plan quota, with what the planners need to act on it."""

    code: str
    name: str
    schema_version: int
    summary: str
    pinned: bool
    updated_at: int
    status: PartitionPlanQuotaStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case PartitionPlanQuotaStatus.WITHDRAWN:
                return True
        return False

    def can_move_to(self, next_: PartitionPlanQuotaStatus) -> bool:
        match self.status:
            case PartitionPlanQuotaStatus.PROPOSED:
                match next_:
                    case PartitionPlanQuotaStatus.REJECTED:
                        return True
                return False
            case PartitionPlanQuotaStatus.APPROVED:
                return next_ == PartitionPlanQuotaStatus.REJECTED
            case PartitionPlanQuotaStatus.REJECTED:
                return next_ == PartitionPlanQuotaStatus.WITHDRAWN
        return False

    def move_to(self, next_: PartitionPlanQuotaStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"partition plan quota {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.updated_at = int(time.time())
        self.schema_version += 1

    def label(self) -> str:
        return f"{self.code}: {self.name}"

    def projected_value(self) -> float:
        return round(float(self.schema_version) * float(self.updated_at), 2)

    def copy(self) -> PartitionPlanQuota:
        return PartitionPlanQuota(
            code=self.code,
            name=self.name,
            schema_version=self.schema_version,
            summary=self.summary,
            pinned=self.pinned,
            updated_at=self.updated_at,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.name)


def new_partition_plan_quota(code: str, name: str) -> PartitionPlanQuota:
    """Starts a partition plan quota in status proposed."""
    return PartitionPlanQuota(
        code=code,
        name=name,
        schema_version=0,
        summary="",
        pinned=False,
        updated_at=0,
        status=PartitionPlanQuotaStatus.PROPOSED,
    )


class PartitionPlanQuotaRule(Protocol):
    """A rule a partition plan quota must pass. Check returns its problems, or none."""

    def check(self, item: PartitionPlanQuota) -> list[str]: ...


@dataclass
class PartitionPlanQuotaCodePrefixRule:
    prefix: str

    def check(self, item: PartitionPlanQuota) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class PartitionPlanQuotaPinnedGuardRule:
    limit: int

    def check(self, item: PartitionPlanQuota) -> list[str]:
        if item.pinned and item.schema_version > self.limit:
            return [f"schema version {item.schema_version} exceeds {self.limit} while pinned"]
        return []


@dataclass
class PartitionPlanQuotaUpdatedAtRangeRule:
    min: int
    max: int

    def check(self, item: PartitionPlanQuota) -> list[str]:
        value = item.updated_at
        problems: list[str] = []
        if value < self.min:
            problems.append(f"updated at {value} is below {self.min}")
        if value > self.max:
            problems.append(f"updated at {value} is above {self.max}")
        return problems


@dataclass
class PartitionPlanQuotaRequiredSummaryRule:
    message: str

    def check(self, item: PartitionPlanQuota) -> list[str]:
        if item.summary.strip() == "":
            return [self.message]
        return []


@dataclass
class PartitionPlanQuotaRequiredCodeRule:
    message: str

    def check(self, item: PartitionPlanQuota) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class PartitionPlanQuotaRequiredNameRule:
    message: str

    def check(self, item: PartitionPlanQuota) -> list[str]:
        if item.name.strip() == "":
            return [self.message]
        return []


@dataclass
class PartitionPlanQuotaValidator:
    """Runs every rule of a partition plan quota."""

    rules: list[PartitionPlanQuotaRule]

    def validate(self, item: PartitionPlanQuota) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: PartitionPlanQuota) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[PartitionPlanQuota]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_partition_plan_quota_validator() -> PartitionPlanQuotaValidator:
    return PartitionPlanQuotaValidator(
        rules=[PartitionPlanQuotaCodePrefixRule(prefix="X"), PartitionPlanQuotaPinnedGuardRule(limit=120), PartitionPlanQuotaUpdatedAtRangeRule(min=16, max=16), PartitionPlanQuotaRequiredSummaryRule(message="partition plan quota needs a value"), PartitionPlanQuotaRequiredCodeRule(message="partition plan quota needs an entry"), PartitionPlanQuotaRequiredNameRule(message="partition plan quota needs a value")],
    )


class PartitionPlanQuotaStore(Protocol):
    """Keeps partition plan quotas by code."""

    def find(self, code: str) -> PartitionPlanQuota | None: ...

    def save(self, item: PartitionPlanQuota) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[PartitionPlanQuota]: ...


@dataclass
class MemoryPartitionPlanQuotaStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, PartitionPlanQuota]
    order: list[str]

    def find(self, code: str) -> PartitionPlanQuota | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: PartitionPlanQuota) -> None:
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

    def list(self) -> list[PartitionPlanQuota]:
        out: list[PartitionPlanQuota] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_partition_plan_quota_store() -> PartitionPlanQuotaStore:
    return MemoryPartitionPlanQuotaStore(items={}, order=[])


@dataclass
class CachedPartitionPlanQuotaStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryPartitionPlanQuotaStore
    entries: dict[str, PartitionPlanQuota]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> PartitionPlanQuota | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> PartitionPlanQuota | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: PartitionPlanQuota) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[PartitionPlanQuota]:
        return self.inner.list()


def new_cached_partition_plan_quota_store(
    inner: MemoryPartitionPlanQuotaStore,
    ttl: int,
    clock: Clock,
) -> PartitionPlanQuotaStore:
    return CachedPartitionPlanQuotaStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class PartitionPlanQuotaQuery:
    """Selects partition plan quotas. Empty fields match all."""

    name: str
    min_updated_at: int
    statuses: list[str]
    limit: int

    def matches(self, item: PartitionPlanQuota) -> bool:
        if self.name != "" and normalize(item.name) != normalize(self.name):
            return False
        if item.updated_at < self.min_updated_at:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[PartitionPlanQuota]) -> list[PartitionPlanQuota]:
        matched: list[PartitionPlanQuota] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_partition_plan_quotas(
    store: PartitionPlanQuotaStore,
    query: PartitionPlanQuotaQuery,
) -> list[PartitionPlanQuota]:
    return query.apply(store.list())


class PartitionPlanQuotaFactor(Protocol):
    """One step of the partition plan quota calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: PartitionPlanQuota, value: float) -> float: ...


@dataclass
class PartitionPlanQuotaUpdatedAtOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus updated at times {self.weight}"

    def adjust(self, item: PartitionPlanQuota, value: float) -> float:
        return value + float(item.updated_at) * self.weight


@dataclass
class FlaggedPartitionPlanQuotaAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: PartitionPlanQuota, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class NamePartitionPlanQuotaAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by name"

    def adjust(self, item: PartitionPlanQuota, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class TieredPartitionPlanQuotaAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: PartitionPlanQuota, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class PartitionPlanQuotaEngine:
    """Runs the partition plan quota steps in order and keeps a trace of each."""

    steps: list[PartitionPlanQuotaFactor]
    trace: list[str]
    floor: float
    ceiling: float

    def run(self, item: PartitionPlanQuota) -> float:
        current = item.projected_value()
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

    def evaluate_all(self, items: list[PartitionPlanQuota]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.run(item)
        return results


def default_partition_plan_quota_engine(flags: Registry) -> PartitionPlanQuotaEngine:
    return PartitionPlanQuotaEngine(
        steps=[PartitionPlanQuotaUpdatedAtOffsetAdjuster(weight=1.32), FlaggedPartitionPlanQuotaAdjuster(flags=flags, flag="partition-plan-quota-regional", percent=1.2), NamePartitionPlanQuotaAdjuster(factors={"south": 1.02, "east": 1.15, "online": 0.89}), TieredPartitionPlanQuotaAdjuster(bounds=[1369.0, 4868.0, 5052.0, 5466.0], rates=[0.97, 0.82, 0.96, 0.86])],
        trace=[],
        floor=0.7,
        ceiling=58905.6,
    )


@dataclass
class PartitionPlanQuotaDesk:
    """Moves partition plan quotas through their life cycle and keeps a journal of what it did."""

    store: PartitionPlanQuotaStore
    validator: PartitionPlanQuotaValidator
    clock: Clock
    journal: list[str]
    engine: PartitionPlanQuotaEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def submit(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"partition plan quota {code} not found")
        self.validator.require_valid(item)
        item.move_to(PartitionPlanQuotaStatus.APPROVED)
        self.store.save(item)
        self._note(f"{code} is approved")

    def complete(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"partition plan quota {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(PartitionPlanQuotaStatus.WITHDRAWN)
        self.store.save(item)
        self._note(f"{code} is withdrawn: {reason}")

    def quote(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"partition plan quota {code} not found")
        result = self.engine.run(item)
        self._note(f"{code} evaluated at {result}")
        return result

    def sweep(self, cutoff: int) -> int:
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


def new_partition_plan_quota_desk(
    store: PartitionPlanQuotaStore,
    clock: Clock,
    flags: Registry,
) -> PartitionPlanQuotaDesk:
    return PartitionPlanQuotaDesk(
        store=store,
        validator=default_partition_plan_quota_validator(),
        clock=clock,
        journal=[],
        engine=default_partition_plan_quota_engine(flags),
    )


def probe_partition_plan_quota() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("partition-plan-quota")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 2)
    except ValueError:
        return -1
    calls += used
    return calls


def classify_partition_plan_quota(score: float) -> str:
    """Names the band a partition plan quota score falls in."""
    if score < 19.5:
        return "low"
    if score < 64.5:
        return "medium"
    if score < 71.4:
        return "elevated"
    if score < 77.8:
        return "watch"
    return "ok"

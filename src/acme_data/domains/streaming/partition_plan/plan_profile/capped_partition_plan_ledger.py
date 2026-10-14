"""Capped partition plan ledgers: the record, its validation rules, stores, calculation, views, policies, and what it
derives from other records.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.streaming.replay.estimate.pending_replay_plan import PendingReplayPlan
from acme_data.domains.streaming.replay.estimate.strict_replay_cycle import strict_replay_cycle_weight
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take, unique_strings
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize, truncate


class CappedPartitionPlanLedgerStatus(StrEnum):
    """Where a capped partition plan ledger is in its life cycle."""

    REQUESTED = "requested"
    GRANTED = "granted"
    REVOKED = "revoked"
    EXPIRED = "expired"


@dataclass
class CappedPartitionPlanLedger:
    """One capped partition plan ledger, with what the planners need to act on it."""

    code: str
    label: str
    maximum: float
    expires_at: int
    row_count: int
    budget: float
    drift: float
    status: CappedPartitionPlanLedgerStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case CappedPartitionPlanLedgerStatus.EXPIRED:
                return True
        return False

    def can_move_to(self, next_: CappedPartitionPlanLedgerStatus) -> bool:
        match self.status:
            case CappedPartitionPlanLedgerStatus.REQUESTED:
                match next_:
                    case CappedPartitionPlanLedgerStatus.REVOKED:
                        return True
                return False
            case CappedPartitionPlanLedgerStatus.GRANTED:
                match next_:
                    case CappedPartitionPlanLedgerStatus.REVOKED | CappedPartitionPlanLedgerStatus.EXPIRED:
                        return True
                return False
            case CappedPartitionPlanLedgerStatus.REVOKED:
                return next_ == CappedPartitionPlanLedgerStatus.EXPIRED
        return False

    def move_to(self, next_: CappedPartitionPlanLedgerStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"capped partition plan ledger {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.expires_at = int(time.time())

    def display_label(self) -> str:
        return f"{self.code} [{self.label}]"

    def effective_volume(self) -> float:
        return round(self.drift + float(self.row_count), 2)

    def copy(self) -> CappedPartitionPlanLedger:
        return CappedPartitionPlanLedger(
            code=self.code,
            label=self.label,
            maximum=self.maximum,
            expires_at=self.expires_at,
            row_count=self.row_count,
            budget=self.budget,
            drift=self.drift,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.label)


def new_capped_partition_plan_ledger(code: str, label: str) -> CappedPartitionPlanLedger:
    """Starts a capped partition plan ledger in status requested."""
    return CappedPartitionPlanLedger(
        code=code,
        label=label,
        maximum=0.0,
        expires_at=0,
        row_count=0,
        budget=0.0,
        drift=0.0,
        status=CappedPartitionPlanLedgerStatus.REQUESTED,
    )


class CappedPartitionPlanLedgerRule(Protocol):
    """A rule a capped partition plan ledger must pass. Check returns its problems, or none."""

    def check(self, item: CappedPartitionPlanLedger) -> list[str]: ...


@dataclass
class CappedPartitionPlanLedgerRequiredCodeRule:
    message: str

    def check(self, item: CappedPartitionPlanLedger) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class CappedPartitionPlanLedgerRequiredLabelRule:
    message: str

    def check(self, item: CappedPartitionPlanLedger) -> list[str]:
        if item.label.strip() == "":
            return [self.message]
        return []


@dataclass
class CappedPartitionPlanLedgerExpiresAtRangeRule:
    min: int
    max: int

    def check(self, item: CappedPartitionPlanLedger) -> list[str]:
        value = item.expires_at
        problems: list[str] = []
        if value < self.min:
            problems.append(f"expires at {value} is below {self.min}")
        if value > self.max:
            problems.append(f"expires at {value} is above {self.max}")
        return problems


@dataclass
class CappedPartitionPlanLedgerCodePrefixRule:
    prefix: str

    def check(self, item: CappedPartitionPlanLedger) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class CappedPartitionPlanLedgerRowCountRangeRule:
    min: int
    max: int

    def check(self, item: CappedPartitionPlanLedger) -> list[str]:
        value = item.row_count
        if value < self.min or value > self.max:
            return [f"row count {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class CappedPartitionPlanLedgerAllowedCodeRule:
    allowed: list[str]

    def check(self, item: CappedPartitionPlanLedger) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.code) in self.allowed:
            return [f"code {item.code} is below minimum"]
        return []


@dataclass
class CappedPartitionPlanLedgerValidator:
    """Runs every rule of a capped partition plan ledger."""

    rules: list[CappedPartitionPlanLedgerRule]

    def validate(self, item: CappedPartitionPlanLedger) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: CappedPartitionPlanLedger) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[CappedPartitionPlanLedger]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_capped_partition_plan_ledger_validator() -> CappedPartitionPlanLedgerValidator:
    return CappedPartitionPlanLedgerValidator(
        rules=[CappedPartitionPlanLedgerRequiredCodeRule(message="capped partition plan ledger needs this field"), CappedPartitionPlanLedgerRequiredLabelRule(message="capped partition plan ledger needs this field"), CappedPartitionPlanLedgerExpiresAtRangeRule(min=32, max=120), CappedPartitionPlanLedgerCodePrefixRule(prefix="X"), CappedPartitionPlanLedgerRowCountRangeRule(min=120, max=86400), CappedPartitionPlanLedgerAllowedCodeRule(allowed=["pending", "regional", "manual"])],
    )


class CappedPartitionPlanLedgerStore(Protocol):
    """Keeps capped partition plan ledgers by code."""

    def find(self, code: str) -> CappedPartitionPlanLedger | None: ...

    def save(self, item: CappedPartitionPlanLedger) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[CappedPartitionPlanLedger]: ...


@dataclass
class MemoryCappedPartitionPlanLedgerStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, CappedPartitionPlanLedger]
    order: list[str]

    def find(self, code: str) -> CappedPartitionPlanLedger | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: CappedPartitionPlanLedger) -> None:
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

    def list(self) -> list[CappedPartitionPlanLedger]:
        out: list[CappedPartitionPlanLedger] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_capped_partition_plan_ledger_store() -> CappedPartitionPlanLedgerStore:
    return MemoryCappedPartitionPlanLedgerStore(items={}, order=[])


@dataclass
class CachedCappedPartitionPlanLedgerStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryCappedPartitionPlanLedgerStore
    entries: dict[str, CappedPartitionPlanLedger]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> CappedPartitionPlanLedger | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> CappedPartitionPlanLedger | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: CappedPartitionPlanLedger) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[CappedPartitionPlanLedger]:
        return self.inner.list()


def new_cached_capped_partition_plan_ledger_store(
    inner: MemoryCappedPartitionPlanLedgerStore,
    ttl: int,
    clock: Clock,
) -> CappedPartitionPlanLedgerStore:
    return CachedCappedPartitionPlanLedgerStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class CappedPartitionPlanLedgerQuery:
    """Selects capped partition plan ledgers. Empty fields match all."""

    label: str
    min_row_count: int
    statuses: list[str]
    limit: int

    def matches(self, item: CappedPartitionPlanLedger) -> bool:
        if self.label != "" and normalize(item.label) != normalize(self.label):
            return False
        if item.row_count < self.min_row_count:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[CappedPartitionPlanLedger]) -> list[CappedPartitionPlanLedger]:
        matched: list[CappedPartitionPlanLedger] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_capped_partition_plan_ledgers(
    store: CappedPartitionPlanLedgerStore,
    query: CappedPartitionPlanLedgerQuery,
) -> list[CappedPartitionPlanLedger]:
    return query.apply(store.list())


class CappedPartitionPlanLedgerFactor(Protocol):
    """One step of the capped partition plan ledger calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: CappedPartitionPlanLedger, value: float) -> float: ...


@dataclass
class RoundingCappedPartitionPlanLedgerAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: CappedPartitionPlanLedger, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class FlaggedCappedPartitionPlanLedgerAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: CappedPartitionPlanLedger, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class CappedPartitionPlanLedgerDriftOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus drift times {self.weight}"

    def adjust(self, item: CappedPartitionPlanLedger, value: float) -> float:
        return value + item.drift * self.weight


@dataclass
class MinimumCappedPartitionPlanLedgerAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: CappedPartitionPlanLedger, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class TieredCappedPartitionPlanLedgerAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: CappedPartitionPlanLedger, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class LabelCappedPartitionPlanLedgerAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by label"

    def adjust(self, item: CappedPartitionPlanLedger, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class CappedPartitionPlanLedgerEngine:
    """Runs the capped partition plan ledger steps in order and keeps a trace of each."""

    steps: list[CappedPartitionPlanLedgerFactor]
    trace: list[str]
    floor: float
    ceiling: float

    def compute(self, item: CappedPartitionPlanLedger) -> float:
        current = item.effective_volume()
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

    def evaluate_all(self, items: list[CappedPartitionPlanLedger]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.compute(item)
        return results


def default_capped_partition_plan_ledger_engine(flags: Registry) -> CappedPartitionPlanLedgerEngine:
    return CappedPartitionPlanLedgerEngine(
        steps=[RoundingCappedPartitionPlanLedgerAdjuster(step=0.05), FlaggedCappedPartitionPlanLedgerAdjuster(flags=flags, flag="capped-partition-plan-ledger-regional", percent=-6.9), CappedPartitionPlanLedgerDriftOffsetAdjuster(weight=0.14), MinimumCappedPartitionPlanLedgerAdjuster(minimum=2.5), TieredCappedPartitionPlanLedgerAdjuster(bounds=[4011.0, 5685.0, 9986.0], rates=[0.81, 0.86, 0.82]), LabelCappedPartitionPlanLedgerAdjuster(factors={"retail": 0.82, "central": 1.22, "north": 1.19})],
        trace=[],
        floor=3.1,
        ceiling=88740.0,
    )


@dataclass
class CappedPartitionPlanLedgerView:
    """How screens and exports show a capped partition plan ledger."""

    code: str
    label_text: str
    maximum_text: str
    expires_at: str
    row_count: str
    budget: str
    drift_text: str
    status_label: str


def to_capped_partition_plan_ledger_view(item: CappedPartitionPlanLedger) -> CappedPartitionPlanLedgerView:
    return CappedPartitionPlanLedgerView(
        code=truncate(item.code, 80),
        label_text=truncate(item.label, 64),
        maximum_text=format(item.maximum, ".2f"),
        expires_at=str(item.expires_at),
        row_count=str(item.row_count),
        budget=format(item.budget, ".2f"),
        drift_text=format(item.drift, ".2f"),
        status_label=f"{item.status}".upper(),
    )


def to_capped_partition_plan_ledger_views(
    items: list[CappedPartitionPlanLedger],
) -> list[CappedPartitionPlanLedgerView]:
    views: list[CappedPartitionPlanLedgerView] = []
    for item in items:
        views.append(to_capped_partition_plan_ledger_view(item))
    return views


def sum_capped_partition_plan_ledger_view(view: CappedPartitionPlanLedgerView) -> float:
    parsed_maximum = float(view.maximum_text)
    parsed_expires_at = int(view.expires_at)
    parsed_row_count = int(view.row_count)
    return parsed_maximum + float(parsed_expires_at) + float(parsed_row_count)


def probe_capped_partition_plan_ledger() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("capped-partition-plan-ledger")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 2)
    except ValueError:
        return -1
    calls += used
    return calls


def merge_capped_partition_plan_ledger_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def summarize_pending_replay_plans_for_ledger(items: list[PendingReplayPlan]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.adjusted_load()
    return totals


def derive_capped_partition_plan_ledgers_from_plan(
    items: list[PendingReplayPlan],
) -> list[CappedPartitionPlanLedger]:
    out: list[CappedPartitionPlanLedger] = []
    for item in items:
        derived = new_capped_partition_plan_ledger(item.code + "-plan", item.display_label())
        out.append(derived)
    return out


def match_capped_partition_plan_ledger(item: CappedPartitionPlanLedger) -> float:
    return strict_replay_cycle_weight(2, True)

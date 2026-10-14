"""Masking rule policies: the record, its stores, calculation, reports, policies, and what it derives from other
records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.governance.purpose.summary.pending_purpose_policy import PendingPurposePolicy
from acme_data.domains.governance.purpose.summary.purpose_policy import classify_purpose_policy
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take
from acme_data.kit.numbers import clamp, percent, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class MaskingRulePolicyStatus(StrEnum):
    """Where a masking rule policy is in its life cycle."""

    DRAFT = "draft"
    PENDING = "pending"
    ACTIVE = "active"
    SUSPENDED = "suspended"
    CLOSED = "closed"


@dataclass
class MaskingRulePolicy:
    """A masking rule policy. Its code is unique within a tenant."""

    code: str
    name: str
    revision: int
    version: int
    window_days: int
    status: MaskingRulePolicyStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case MaskingRulePolicyStatus.CLOSED:
                return True
        return False

    def can_move_to(self, next_: MaskingRulePolicyStatus) -> bool:
        match self.status:
            case MaskingRulePolicyStatus.DRAFT:
                return next_ == MaskingRulePolicyStatus.PENDING or next_ == MaskingRulePolicyStatus.CLOSED
            case MaskingRulePolicyStatus.PENDING:
                return next_ == MaskingRulePolicyStatus.CLOSED
            case MaskingRulePolicyStatus.ACTIVE:
                return next_ == MaskingRulePolicyStatus.CLOSED
            case MaskingRulePolicyStatus.SUSPENDED:
                return next_ == MaskingRulePolicyStatus.CLOSED
        return False

    def move_to(self, next_: MaskingRulePolicyStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"masking rule policy {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.revision += 1

    def label(self) -> str:
        return f"{self.code} ({self.name})"

    def projected_volume(self) -> float:
        return round(float(self.version) - float(self.window_days), 2)

    def copy(self) -> MaskingRulePolicy:
        return MaskingRulePolicy(
            code=self.code,
            name=self.name,
            revision=self.revision,
            version=self.version,
            window_days=self.window_days,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.name)


def new_masking_rule_policy(code: str, name: str) -> MaskingRulePolicy:
    """Starts a masking rule policy in status draft."""
    return MaskingRulePolicy(
        code=code,
        name=name,
        revision=0,
        version=0,
        window_days=0,
        status=MaskingRulePolicyStatus.DRAFT,
    )


class MaskingRulePolicyStore(Protocol):
    """Keeps masking rule policies by code."""

    def find(self, code: str) -> MaskingRulePolicy | None: ...

    def save(self, item: MaskingRulePolicy) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[MaskingRulePolicy]: ...


@dataclass
class MemoryMaskingRulePolicyStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, MaskingRulePolicy]
    order: list[str]

    def find(self, code: str) -> MaskingRulePolicy | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: MaskingRulePolicy) -> None:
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

    def list(self) -> list[MaskingRulePolicy]:
        out: list[MaskingRulePolicy] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_masking_rule_policy_store() -> MaskingRulePolicyStore:
    return MemoryMaskingRulePolicyStore(items={}, order=[])


@dataclass
class CachedMaskingRulePolicyStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryMaskingRulePolicyStore
    entries: dict[str, MaskingRulePolicy]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> MaskingRulePolicy | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> MaskingRulePolicy | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: MaskingRulePolicy) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[MaskingRulePolicy]:
        return self.inner.list()


def new_cached_masking_rule_policy_store(
    inner: MemoryMaskingRulePolicyStore,
    ttl: int,
    clock: Clock,
) -> MaskingRulePolicyStore:
    return CachedMaskingRulePolicyStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class MaskingRulePolicyQuery:
    """Selects masking rule policies. Empty fields match all."""

    name: str
    min_version: int
    statuses: list[str]
    limit: int

    def matches(self, item: MaskingRulePolicy) -> bool:
        if self.name != "" and normalize(item.name) != normalize(self.name):
            return False
        if item.version < self.min_version:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[MaskingRulePolicy]) -> list[MaskingRulePolicy]:
        matched: list[MaskingRulePolicy] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_masking_rule_policies(
    store: MaskingRulePolicyStore,
    query: MaskingRulePolicyQuery,
) -> list[MaskingRulePolicy]:
    return query.apply(store.list())


class MaskingRulePolicyStep(Protocol):
    """One step of the masking rule policy calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: MaskingRulePolicy, value: float) -> float: ...


@dataclass
class NameMaskingRulePolicyAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by name"

    def adjust(self, item: MaskingRulePolicy, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class CapMaskingRulePolicyAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: MaskingRulePolicy, value: float) -> float:
        return min(value, self.cap)


@dataclass
class TieredMaskingRulePolicyAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: MaskingRulePolicy, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class RoundingMaskingRulePolicyAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: MaskingRulePolicy, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class MaskingRulePolicyVersionOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus version times {self.weight}"

    def adjust(self, item: MaskingRulePolicy, value: float) -> float:
        return value + float(item.version) * self.weight


@dataclass
class MinimumMaskingRulePolicyAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: MaskingRulePolicy, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class MaskingRulePolicyEngine:
    """Runs the masking rule policy steps in order and keeps a trace of each."""

    steps: list[MaskingRulePolicyStep]
    trace: list[str]
    floor: float
    ceiling: float

    def run(self, item: MaskingRulePolicy) -> float:
        current = item.projected_volume()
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

    def evaluate_all(self, items: list[MaskingRulePolicy]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.run(item)
        return results


def default_masking_rule_policy_engine() -> MaskingRulePolicyEngine:
    return MaskingRulePolicyEngine(
        steps=[NameMaskingRulePolicyAdjuster(factors={"west": 0.93, "online": 1.14, "east": 0.81}), CapMaskingRulePolicyAdjuster(cap=2528.0), TieredMaskingRulePolicyAdjuster(bounds=[512.0, 6262.0], rates=[0.92, 0.87]), RoundingMaskingRulePolicyAdjuster(step=1.0), MaskingRulePolicyVersionOffsetAdjuster(weight=0.21), MinimumMaskingRulePolicyAdjuster(minimum=1.8)],
        trace=[],
        floor=0.0,
        ceiling=78497.4,
    )


@dataclass
class MaskingRulePolicyReport:
    """Totals of masking rule policies by name."""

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


def build_masking_rule_policy_report(
    title: str,
    items: list[MaskingRulePolicy],
    clock: Clock,
) -> MaskingRulePolicyReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        # Closed records count too.
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.projected_volume()
        counts[key] = counts.get(key, 0) + 1
    return MaskingRulePolicyReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def masking_rule_policy_bucket(value: float) -> str:
    lower = round_to(value - 50.0, 100.0)
    return f"{lower}-{lower + 100.0}"


def probe_masking_rule_policy() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("masking-rule-policy")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 4)
    except ValueError:
        return -1
    calls += used
    return calls


def masking_rule_policy_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 5)) * 2.49
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def masking_rule_policy_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 45530.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 45530.0:
            break
        spent += amount
        accepted += 1
    return accepted


def summarize_pending_purpose_policies_for_policy(items: list[PendingPurposePolicy]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.projected_total()
    return totals


def derive_masking_rule_policies_from_policy(items: list[PendingPurposePolicy]) -> list[MaskingRulePolicy]:
    out: list[MaskingRulePolicy] = []
    for item in items:
        derived = new_masking_rule_policy(item.code + "-copy", item.label())
        out.append(derived)
    return out


def settle_masking_rule_policy(item: MaskingRulePolicy) -> str:
    return classify_purpose_policy(item.projected_volume())

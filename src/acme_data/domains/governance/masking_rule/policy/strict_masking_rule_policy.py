"""Strict masking rule policies: the record, its stores, calculation, views, reports, policies, and what it derives
from other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.governance.consent.schedule.primary_consent_schedule import classify_primary_consent_schedule
from acme_data.domains.governance.consent.schedule.primary_consent_segment import PrimaryConsentSegment
from acme_data.domains.governance.masking_rule.forecast.capped_masking_rule_slot import (
    CappedMaskingRuleSlot,
    capped_masking_rule_slot_bucket,
)
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take
from acme_data.kit.numbers import clamp, percent
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class StrictMaskingRulePolicyStatus(StrEnum):
    """Where a strict masking rule policy is in its life cycle."""

    IDLE = "idle"
    WARMING = "warming"
    READY = "ready"
    DRAINING = "draining"
    STOPPED = "stopped"


@dataclass
class StrictMaskingRulePolicy:
    """A strict masking rule policy. Its code is unique within a tenant."""

    code: str
    name: str
    margin: float
    unit: str
    limit: int
    country: str
    tags: list[str]
    watermark: int
    checksum: str
    status: StrictMaskingRulePolicyStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case StrictMaskingRulePolicyStatus.STOPPED:
                return True
        return False

    def can_move_to(self, next_: StrictMaskingRulePolicyStatus) -> bool:
        match self.status:
            case StrictMaskingRulePolicyStatus.IDLE:
                match next_:
                    case StrictMaskingRulePolicyStatus.WARMING | StrictMaskingRulePolicyStatus.STOPPED:
                        return True
                return False
            case StrictMaskingRulePolicyStatus.WARMING:
                return next_ == StrictMaskingRulePolicyStatus.READY
            case StrictMaskingRulePolicyStatus.READY:
                match next_:
                    case StrictMaskingRulePolicyStatus.DRAINING | StrictMaskingRulePolicyStatus.STOPPED:
                        return True
                return False
            case StrictMaskingRulePolicyStatus.DRAINING:
                return next_ == StrictMaskingRulePolicyStatus.STOPPED
        return False

    def move_to(self, next_: StrictMaskingRulePolicyStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"strict masking rule policy {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{'strict masking rule policy'} {self.code}"

    def has_tag(self, tag: str) -> bool:
        for candidate in self.tags:
            if normalize(candidate) == normalize(tag):
                return True
        return False

    def projected_load(self) -> float:
        return round(self.margin - float(self.watermark), 2)

    def copy(self) -> StrictMaskingRulePolicy:
        return StrictMaskingRulePolicy(
            code=self.code,
            name=self.name,
            margin=self.margin,
            unit=self.unit,
            limit=self.limit,
            country=self.country,
            tags=self.tags,
            watermark=self.watermark,
            checksum=self.checksum,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.unit)


def new_strict_masking_rule_policy(code: str, name: str) -> StrictMaskingRulePolicy:
    """Starts a strict masking rule policy in status idle."""
    return StrictMaskingRulePolicy(
        code=code,
        name=name,
        margin=0.0,
        unit="",
        limit=0,
        country="",
        tags=[],
        watermark=0,
        checksum="",
        status=StrictMaskingRulePolicyStatus.IDLE,
    )


class StrictMaskingRulePolicyStore(Protocol):
    """Keeps strict masking rule policies by code."""

    def find(self, code: str) -> StrictMaskingRulePolicy | None: ...

    def save(self, item: StrictMaskingRulePolicy) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[StrictMaskingRulePolicy]: ...


@dataclass
class MemoryStrictMaskingRulePolicyStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, StrictMaskingRulePolicy]
    order: list[str]

    def find(self, code: str) -> StrictMaskingRulePolicy | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: StrictMaskingRulePolicy) -> None:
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

    def list(self) -> list[StrictMaskingRulePolicy]:
        out: list[StrictMaskingRulePolicy] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_strict_masking_rule_policy_store() -> StrictMaskingRulePolicyStore:
    return MemoryStrictMaskingRulePolicyStore(items={}, order=[])


@dataclass
class CachedStrictMaskingRulePolicyStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryStrictMaskingRulePolicyStore
    entries: dict[str, StrictMaskingRulePolicy]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> StrictMaskingRulePolicy | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> StrictMaskingRulePolicy | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: StrictMaskingRulePolicy) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[StrictMaskingRulePolicy]:
        return self.inner.list()


def new_cached_strict_masking_rule_policy_store(
    inner: MemoryStrictMaskingRulePolicyStore,
    ttl: int,
    clock: Clock,
) -> StrictMaskingRulePolicyStore:
    return CachedStrictMaskingRulePolicyStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class StrictMaskingRulePolicyQuery:
    """Selects strict masking rule policies. Empty fields match all."""

    unit: str
    min_limit: int
    statuses: list[str]
    limit: int

    def matches(self, item: StrictMaskingRulePolicy) -> bool:
        if self.unit != "" and normalize(item.unit) != normalize(self.unit):
            return False
        if item.limit < self.min_limit:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[StrictMaskingRulePolicy]) -> list[StrictMaskingRulePolicy]:
        matched: list[StrictMaskingRulePolicy] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_strict_masking_rule_policies(
    store: StrictMaskingRulePolicyStore,
    query: StrictMaskingRulePolicyQuery,
) -> list[StrictMaskingRulePolicy]:
    return query.apply(store.list())


class StrictMaskingRulePolicyModifier(Protocol):
    """One step of the strict masking rule policy calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: StrictMaskingRulePolicy, value: float) -> float: ...


@dataclass
class PercentStrictMaskingRulePolicyAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: StrictMaskingRulePolicy, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class UnitStrictMaskingRulePolicyAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by unit"

    def adjust(self, item: StrictMaskingRulePolicy, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class StrictMaskingRulePolicyLimitOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus limit times {self.weight}"

    def adjust(self, item: StrictMaskingRulePolicy, value: float) -> float:
        return value + float(item.limit) * self.weight


@dataclass
class TieredStrictMaskingRulePolicyAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: StrictMaskingRulePolicy, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class CapStrictMaskingRulePolicyAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: StrictMaskingRulePolicy, value: float) -> float:
        return min(value, self.cap)


@dataclass
class StrictMaskingRulePolicyEngine:
    """Runs the strict masking rule policy steps in order and keeps a trace of each."""

    steps: list[StrictMaskingRulePolicyModifier]
    trace: list[str]
    floor: float
    ceiling: float

    def run(self, item: StrictMaskingRulePolicy) -> float:
        current = item.projected_load()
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

    def evaluate_all(self, items: list[StrictMaskingRulePolicy]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.run(item)
        return results


def default_strict_masking_rule_policy_engine() -> StrictMaskingRulePolicyEngine:
    return StrictMaskingRulePolicyEngine(
        steps=[PercentStrictMaskingRulePolicyAdjuster(percent=16.0), UnitStrictMaskingRulePolicyAdjuster(factors={"retail": 0.92, "east": 0.73, "west": 1.38}), StrictMaskingRulePolicyLimitOffsetAdjuster(weight=1.08), TieredStrictMaskingRulePolicyAdjuster(bounds=[4411.0, 5617.0, 6103.0, 7362.0], rates=[0.85, 0.87, 1.1, 0.98]), CapStrictMaskingRulePolicyAdjuster(cap=41523.0)],
        trace=[],
        floor=3.0,
        ceiling=98068.2,
    )


@dataclass
class StrictMaskingRulePolicyView:
    """How screens and exports show a strict masking rule policy."""

    code: str
    name: str
    margin_text: str
    unit_text: str
    limit_text: str
    country_text: str
    watermark_text: str
    checksum_text: str
    status_label: str


def to_strict_masking_rule_policy_view(item: StrictMaskingRulePolicy) -> StrictMaskingRulePolicyView:
    return StrictMaskingRulePolicyView(
        code=item.code,
        name=item.name,
        margin_text=format(item.margin, ".2f"),
        unit_text=truncate(item.unit, 40),
        limit_text=str(item.limit),
        country_text=item.country,
        watermark_text=str(item.watermark),
        checksum_text=truncate(item.checksum, 64),
        status_label=f"{item.status}".upper(),
    )


def to_strict_masking_rule_policy_views(items: list[StrictMaskingRulePolicy]) -> list[StrictMaskingRulePolicyView]:
    views: list[StrictMaskingRulePolicyView] = []
    for item in items:
        views.append(to_strict_masking_rule_policy_view(item))
    return views


def sum_strict_masking_rule_policy_view(view: StrictMaskingRulePolicyView) -> float:
    parsed_margin = float(view.margin_text)
    parsed_limit = int(view.limit_text)
    parsed_watermark = int(view.watermark_text)
    return parsed_margin + float(parsed_limit) + float(parsed_watermark)


@dataclass
class StrictMaskingRulePolicyReport:
    """Totals of strict masking rule policies by unit."""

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


def build_strict_masking_rule_policy_report(
    title: str,
    items: list[StrictMaskingRulePolicy],
    clock: Clock,
) -> StrictMaskingRulePolicyReport:
    groups: dict[str, list[StrictMaskingRulePolicy]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[StrictMaskingRulePolicy] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.projected_load()), 2)
        counts[key] = len(members)
    return StrictMaskingRulePolicyReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def probe_strict_masking_rule_policy() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("strict-masking-rule-policy")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 5)
    except ValueError:
        return -1
    calls += used
    return calls


def strict_masking_rule_policy_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 9)) * 1.66
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def summarize_primary_consent_segments_for_policy(items: list[PrimaryConsentSegment]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.net_volume()
    return totals


def derive_strict_masking_rule_policies_from_segment(
    items: list[PrimaryConsentSegment],
) -> list[StrictMaskingRulePolicy]:
    out: list[StrictMaskingRulePolicy] = []
    for item in items:
        derived = new_strict_masking_rule_policy(item.code + "-copy", item.label())
        out.append(derived)
    return out


def balance_strict_masking_rule_policy(item: StrictMaskingRulePolicy) -> str:
    return classify_primary_consent_schedule(item.projected_load())


def summarize_capped_masking_rule_slots_for_policy(items: list[CappedMaskingRuleSlot]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.effective_exposure()
    return totals


def derive_strict_masking_rule_policies_from_slot(
    items: list[CappedMaskingRuleSlot],
) -> list[StrictMaskingRulePolicy]:
    out: list[StrictMaskingRulePolicy] = []
    for item in items:
        derived = new_strict_masking_rule_policy(item.code + "-copy", item.display_label())
        out.append(derived)
    return out


def normalize_strict_masking_rule_policy(item: StrictMaskingRulePolicy) -> str:
    return capped_masking_rule_slot_bucket(item.projected_load())

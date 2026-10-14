"""Legacy feature view tiers: the record, its validation rules, stores, calculation, reports, policies, and what it
derives from other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.mlops.evaluation.evaluation_score.capped_evaluation_rule import (
    classify_capped_evaluation_rule,
)
from acme_data.domains.mlops.evaluation.evaluation_score.fallback_evaluation_score import FallbackEvaluationScore
from acme_data.domains.mlops.rollback.review.weighted_rollback_digest import (
    WeightedRollbackDigest,
    classify_weighted_rollback_digest,
)
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take
from acme_data.kit.numbers import clamp, percent
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class LegacyFeatureViewTierStatus(StrEnum):
    """Where a legacy feature view tier is in its life cycle."""

    IDLE = "idle"
    WARMING = "warming"
    READY = "ready"
    DRAINING = "draining"
    STOPPED = "stopped"


@dataclass
class LegacyFeatureViewTier:
    """A legacy feature view tier. Its code is unique within a tenant."""

    code: str
    name: str
    approved: bool
    attributes: dict[str, str]
    batch_size: int
    label: str
    status: LegacyFeatureViewTierStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case LegacyFeatureViewTierStatus.STOPPED:
                return True
        return False

    def can_move_to(self, next_: LegacyFeatureViewTierStatus) -> bool:
        match self.status:
            case LegacyFeatureViewTierStatus.IDLE:
                match next_:
                    case LegacyFeatureViewTierStatus.STOPPED:
                        return True
                return False
            case LegacyFeatureViewTierStatus.WARMING:
                return next_ == LegacyFeatureViewTierStatus.DRAINING
            case LegacyFeatureViewTierStatus.READY:
                return next_ == LegacyFeatureViewTierStatus.DRAINING or next_ == LegacyFeatureViewTierStatus.STOPPED
            case LegacyFeatureViewTierStatus.DRAINING:
                return next_ == LegacyFeatureViewTierStatus.STOPPED
        return False

    def move_to(self, next_: LegacyFeatureViewTierStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"legacy feature view tier {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{self.code}: {self.name}"

    def attribute(self, key: str, fallback: str) -> str:
        found = self.attributes.get(key)
        if found is None:
            return fallback
        if found.strip() == "":
            return fallback
        return found

    def measured_value(self) -> float:
        return float(self.batch_size)

    def copy(self) -> LegacyFeatureViewTier:
        return LegacyFeatureViewTier(
            code=self.code,
            name=self.name,
            approved=self.approved,
            attributes=self.attributes,
            batch_size=self.batch_size,
            label=self.label,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.name)


def new_legacy_feature_view_tier(code: str, name: str) -> LegacyFeatureViewTier:
    """Starts a legacy feature view tier in status idle."""
    return LegacyFeatureViewTier(
        code=code,
        name=name,
        approved=False,
        attributes={},
        batch_size=0,
        label="",
        status=LegacyFeatureViewTierStatus.IDLE,
    )


class LegacyFeatureViewTierRule(Protocol):
    """A rule a legacy feature view tier must pass. Check returns its problems, or none."""

    def check(self, item: LegacyFeatureViewTier) -> list[str]: ...


@dataclass
class LegacyFeatureViewTierNameLengthRule:
    max_length: int

    def check(self, item: LegacyFeatureViewTier) -> list[str]:
        size = len(item.name)
        if size > self.max_length:
            return [f"name is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class LegacyFeatureViewTierRequiredCodeRule:
    message: str

    def check(self, item: LegacyFeatureViewTier) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class LegacyFeatureViewTierCodePrefixRule:
    prefix: str

    def check(self, item: LegacyFeatureViewTier) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class LegacyFeatureViewTierCodeLengthRule:
    max_length: int

    def check(self, item: LegacyFeatureViewTier) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class LegacyFeatureViewTierValidator:
    """Runs every rule of a legacy feature view tier."""

    rules: list[LegacyFeatureViewTierRule]

    def validate(self, item: LegacyFeatureViewTier) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: LegacyFeatureViewTier) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[LegacyFeatureViewTier]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_legacy_feature_view_tier_validator() -> LegacyFeatureViewTierValidator:
    return LegacyFeatureViewTierValidator(
        rules=[LegacyFeatureViewTierNameLengthRule(max_length=3600), LegacyFeatureViewTierRequiredCodeRule(message="legacy feature view tier needs an entry"), LegacyFeatureViewTierCodePrefixRule(prefix="X"), LegacyFeatureViewTierCodeLengthRule(max_length=120)],
    )


class LegacyFeatureViewTierStore(Protocol):
    """Keeps legacy feature view tiers by code."""

    def find(self, code: str) -> LegacyFeatureViewTier | None: ...

    def save(self, item: LegacyFeatureViewTier) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[LegacyFeatureViewTier]: ...


@dataclass
class MemoryLegacyFeatureViewTierStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, LegacyFeatureViewTier]
    order: list[str]

    def find(self, code: str) -> LegacyFeatureViewTier | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: LegacyFeatureViewTier) -> None:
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

    def list(self) -> list[LegacyFeatureViewTier]:
        out: list[LegacyFeatureViewTier] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_legacy_feature_view_tier_store() -> LegacyFeatureViewTierStore:
    return MemoryLegacyFeatureViewTierStore(items={}, order=[])


@dataclass
class CachedLegacyFeatureViewTierStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryLegacyFeatureViewTierStore
    entries: dict[str, LegacyFeatureViewTier]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> LegacyFeatureViewTier | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> LegacyFeatureViewTier | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: LegacyFeatureViewTier) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[LegacyFeatureViewTier]:
        return self.inner.list()


def new_cached_legacy_feature_view_tier_store(
    inner: MemoryLegacyFeatureViewTierStore,
    ttl: int,
    clock: Clock,
) -> LegacyFeatureViewTierStore:
    return CachedLegacyFeatureViewTierStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class LegacyFeatureViewTierQuery:
    """Selects legacy feature view tiers. Empty fields match all."""

    name: str
    min_batch_size: int
    statuses: list[str]
    limit: int

    def matches(self, item: LegacyFeatureViewTier) -> bool:
        if self.name != "" and normalize(item.name) != normalize(self.name):
            return False
        if item.batch_size < self.min_batch_size:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[LegacyFeatureViewTier]) -> list[LegacyFeatureViewTier]:
        matched: list[LegacyFeatureViewTier] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_legacy_feature_view_tiers(
    store: LegacyFeatureViewTierStore,
    query: LegacyFeatureViewTierQuery,
) -> list[LegacyFeatureViewTier]:
    return query.apply(store.list())


class LegacyFeatureViewTierModifier(Protocol):
    """One step of the legacy feature view tier calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: LegacyFeatureViewTier, value: float) -> float: ...


@dataclass
class PercentLegacyFeatureViewTierAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: LegacyFeatureViewTier, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class LegacyFeatureViewTierBatchSizeOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus batch size times {self.weight}"

    def adjust(self, item: LegacyFeatureViewTier, value: float) -> float:
        return value + float(item.batch_size) * self.weight


@dataclass
class TieredLegacyFeatureViewTierAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: LegacyFeatureViewTier, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class CapLegacyFeatureViewTierAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: LegacyFeatureViewTier, value: float) -> float:
        return min(value, self.cap)


@dataclass
class LegacyFeatureViewTierEngine:
    """Runs the legacy feature view tier steps in order and keeps a trace of each."""

    steps: list[LegacyFeatureViewTierModifier]
    trace: list[str]
    floor: float
    ceiling: float

    def run(self, item: LegacyFeatureViewTier) -> float:
        current = item.measured_value()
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

    def evaluate_all(self, items: list[LegacyFeatureViewTier]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.run(item)
        return results


def default_legacy_feature_view_tier_engine() -> LegacyFeatureViewTierEngine:
    return LegacyFeatureViewTierEngine(
        steps=[PercentLegacyFeatureViewTierAdjuster(percent=-7.8), LegacyFeatureViewTierBatchSizeOffsetAdjuster(weight=0.57), TieredLegacyFeatureViewTierAdjuster(bounds=[1340.0, 7245.0, 7493.0], rates=[1.02, 1.14, 1.14]), CapLegacyFeatureViewTierAdjuster(cap=38572.0)],
        trace=[],
        floor=2.1,
        ceiling=27040.8,
    )


@dataclass
class LegacyFeatureViewTierReport:
    """Totals of legacy feature view tiers by name."""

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


def build_legacy_feature_view_tier_report(
    title: str,
    items: list[LegacyFeatureViewTier],
    clock: Clock,
) -> LegacyFeatureViewTierReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        # Closed records count too.
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.measured_value()
        counts[key] = counts.get(key, 0) + 1
    return LegacyFeatureViewTierReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def probe_legacy_feature_view_tier() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("legacy-feature-view-tier")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 3)
    except ValueError:
        return -1
    calls += used
    return calls


def legacy_feature_view_tier_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 10)) * 2.06
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def classify_legacy_feature_view_tier(score: float) -> str:
    """Names the band a legacy feature view tier score falls in."""
    if score < 7.8:
        return "minimal"
    if score < 39.4:
        return "high"
    return "critical"


def normalize_legacy_feature_view_tier_code(code: str) -> str:
    """Puts a legacy feature view tier code in its canonical LFVT- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("LFVT-"):
        return clean
    return f"LFVT-{clean.replace(' ', '-')}"


def summarize_weighted_rollback_digests_for_tier(items: list[WeightedRollbackDigest]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.effective_volume()
    return totals


def derive_legacy_feature_view_tiers_from_digest(
    items: list[WeightedRollbackDigest],
) -> list[LegacyFeatureViewTier]:
    out: list[LegacyFeatureViewTier] = []
    for item in items:
        derived = new_legacy_feature_view_tier(item.code + "-copy", item.display_label())
        out.append(derived)
    return out


def normalize_legacy_feature_view_tier(item: LegacyFeatureViewTier) -> str:
    return classify_weighted_rollback_digest(item.measured_value())


def summarize_fallback_evaluation_scores_for_tier(items: list[FallbackEvaluationScore]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.effective_load()
    return totals


def derive_legacy_feature_view_tiers_from_score(
    items: list[FallbackEvaluationScore],
) -> list[LegacyFeatureViewTier]:
    out: list[LegacyFeatureViewTier] = []
    for item in items:
        derived = new_legacy_feature_view_tier(item.code + "-next", item.label())
        out.append(derived)
    return out


def estimate_legacy_feature_view_tier(item: LegacyFeatureViewTier) -> str:
    return classify_capped_evaluation_rule(item.measured_value())

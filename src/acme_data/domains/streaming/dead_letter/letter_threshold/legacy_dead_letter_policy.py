"""Legacy dead letter policies: the record, its validation rules, stores, calculation, views, reports, workflow,
policies, and what it derives from other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.streaming.partition_plan.seasonal_plan_notice.manual_partition_plan_tier import (
    ManualPartitionPlanTier,
    normalize_manual_partition_plan_tier_code,
)
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp, percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class LegacyDeadLetterPolicyStatus(StrEnum):
    """Where a legacy dead letter policy is in its life cycle."""

    DRAFT = "draft"
    PENDING = "pending"
    ACTIVE = "active"
    SUSPENDED = "suspended"
    CLOSED = "closed"


@dataclass
class LegacyDeadLetterPolicy:
    """A legacy dead letter policy as the dead letter team keeps it."""

    code: str
    name: str
    active: bool
    feature_name: str
    quantity: int
    cost: float
    limit: int
    locale: str
    status: LegacyDeadLetterPolicyStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case LegacyDeadLetterPolicyStatus.CLOSED:
                return True
        return False

    def can_move_to(self, next_: LegacyDeadLetterPolicyStatus) -> bool:
        match self.status:
            case LegacyDeadLetterPolicyStatus.DRAFT:
                return next_ == LegacyDeadLetterPolicyStatus.ACTIVE or next_ == LegacyDeadLetterPolicyStatus.CLOSED
            case LegacyDeadLetterPolicyStatus.PENDING:
                return next_ == LegacyDeadLetterPolicyStatus.SUSPENDED
            case LegacyDeadLetterPolicyStatus.ACTIVE:
                match next_:
                    case LegacyDeadLetterPolicyStatus.CLOSED:
                        return True
                return False
            case LegacyDeadLetterPolicyStatus.SUSPENDED:
                return next_ == LegacyDeadLetterPolicyStatus.CLOSED
        return False

    def move_to(self, next_: LegacyDeadLetterPolicyStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"legacy dead letter policy {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code}: {self.name}"

    def projected_exposure(self) -> float:
        return round(float(self.quantity) - self.cost, 2)

    def copy(self) -> LegacyDeadLetterPolicy:
        return LegacyDeadLetterPolicy(
            code=self.code,
            name=self.name,
            active=self.active,
            feature_name=self.feature_name,
            quantity=self.quantity,
            cost=self.cost,
            limit=self.limit,
            locale=self.locale,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.locale)


def new_legacy_dead_letter_policy(code: str, name: str) -> LegacyDeadLetterPolicy:
    """Starts a legacy dead letter policy in status draft."""
    return LegacyDeadLetterPolicy(
        code=code,
        name=name,
        active=False,
        feature_name="",
        quantity=0,
        cost=0.0,
        limit=0,
        locale="",
        status=LegacyDeadLetterPolicyStatus.DRAFT,
    )


class LegacyDeadLetterPolicyRule(Protocol):
    """A rule a legacy dead letter policy must pass. Check returns its problems, or none."""

    def check(self, item: LegacyDeadLetterPolicy) -> list[str]: ...


@dataclass
class LegacyDeadLetterPolicyAllowedLocaleRule:
    allowed: list[str]

    def check(self, item: LegacyDeadLetterPolicy) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.locale) in self.allowed:
            return [f"locale {item.locale} is stale"]
        return []


@dataclass
class LegacyDeadLetterPolicyCodeLengthRule:
    max_length: int

    def check(self, item: LegacyDeadLetterPolicy) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class LegacyDeadLetterPolicyLimitRangeRule:
    min: int
    max: int

    def check(self, item: LegacyDeadLetterPolicy) -> list[str]:
        value = item.limit
        if value < self.min or value > self.max:
            return [f"limit {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class LegacyDeadLetterPolicyValidator:
    """Runs every rule of a legacy dead letter policy."""

    rules: list[LegacyDeadLetterPolicyRule]

    def validate(self, item: LegacyDeadLetterPolicy) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: LegacyDeadLetterPolicy) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[LegacyDeadLetterPolicy]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_legacy_dead_letter_policy_validator() -> LegacyDeadLetterPolicyValidator:
    return LegacyDeadLetterPolicyValidator(
        rules=[LegacyDeadLetterPolicyAllowedLocaleRule(allowed=["pending", "legacy"]), LegacyDeadLetterPolicyCodeLengthRule(max_length=86400), LegacyDeadLetterPolicyLimitRangeRule(min=64, max=64)],
    )


class LegacyDeadLetterPolicyStore(Protocol):
    """Keeps legacy dead letter policies by code."""

    def find(self, code: str) -> LegacyDeadLetterPolicy | None: ...

    def save(self, item: LegacyDeadLetterPolicy) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[LegacyDeadLetterPolicy]: ...


@dataclass
class MemoryLegacyDeadLetterPolicyStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, LegacyDeadLetterPolicy]
    order: list[str]

    def find(self, code: str) -> LegacyDeadLetterPolicy | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: LegacyDeadLetterPolicy) -> None:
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

    def list(self) -> list[LegacyDeadLetterPolicy]:
        out: list[LegacyDeadLetterPolicy] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_legacy_dead_letter_policy_store() -> LegacyDeadLetterPolicyStore:
    return MemoryLegacyDeadLetterPolicyStore(items={}, order=[])


@dataclass
class CachedLegacyDeadLetterPolicyStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryLegacyDeadLetterPolicyStore
    entries: dict[str, LegacyDeadLetterPolicy]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> LegacyDeadLetterPolicy | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> LegacyDeadLetterPolicy | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: LegacyDeadLetterPolicy) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[LegacyDeadLetterPolicy]:
        return self.inner.list()


def new_cached_legacy_dead_letter_policy_store(
    inner: MemoryLegacyDeadLetterPolicyStore,
    ttl: int,
    clock: Clock,
) -> LegacyDeadLetterPolicyStore:
    return CachedLegacyDeadLetterPolicyStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class LegacyDeadLetterPolicyQuery:
    """Selects legacy dead letter policies. Empty fields match all."""

    locale: str
    min_cost: float
    statuses: list[str]
    limit: int

    def matches(self, item: LegacyDeadLetterPolicy) -> bool:
        if self.locale != "" and normalize(item.locale) != normalize(self.locale):
            return False
        if item.cost < self.min_cost:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[LegacyDeadLetterPolicy]) -> list[LegacyDeadLetterPolicy]:
        matched: list[LegacyDeadLetterPolicy] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_legacy_dead_letter_policies(
    store: LegacyDeadLetterPolicyStore,
    query: LegacyDeadLetterPolicyQuery,
) -> list[LegacyDeadLetterPolicy]:
    return query.apply(store.list())


class LegacyDeadLetterPolicyStep(Protocol):
    """One step of the legacy dead letter policy calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: LegacyDeadLetterPolicy, value: float) -> float: ...


@dataclass
class FlaggedLegacyDeadLetterPolicyAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: LegacyDeadLetterPolicy, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class CapLegacyDeadLetterPolicyAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: LegacyDeadLetterPolicy, value: float) -> float:
        return min(value, self.cap)


@dataclass
class LocaleLegacyDeadLetterPolicyAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by locale"

    def adjust(self, item: LegacyDeadLetterPolicy, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class LegacyDeadLetterPolicyQuantityOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus quantity times {self.weight}"

    def adjust(self, item: LegacyDeadLetterPolicy, value: float) -> float:
        return value + float(item.quantity) * self.weight


@dataclass
class TieredLegacyDeadLetterPolicyAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: LegacyDeadLetterPolicy, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class RoundingLegacyDeadLetterPolicyAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: LegacyDeadLetterPolicy, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class LegacyDeadLetterPolicyEngine:
    """Runs the legacy dead letter policy steps in order and keeps a trace of each."""

    steps: list[LegacyDeadLetterPolicyStep]
    trace: list[str]
    floor: float
    ceiling: float

    def compute(self, item: LegacyDeadLetterPolicy) -> float:
        current = item.projected_exposure()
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

    def evaluate_all(self, items: list[LegacyDeadLetterPolicy]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.compute(item)
        return results


def default_legacy_dead_letter_policy_engine(flags: Registry) -> LegacyDeadLetterPolicyEngine:
    return LegacyDeadLetterPolicyEngine(
        steps=[FlaggedLegacyDeadLetterPolicyAdjuster(flags=flags, flag="legacy-dead-letter-policy-tiered", percent=-9.0), CapLegacyDeadLetterPolicyAdjuster(cap=13693.0), LocaleLegacyDeadLetterPolicyAdjuster(factors={"retail": 0.96}), LegacyDeadLetterPolicyQuantityOffsetAdjuster(weight=1.6), TieredLegacyDeadLetterPolicyAdjuster(bounds=[789.0, 2460.0, 5425.0, 5459.0], rates=[0.86, 0.83, 1.14, 1.03]), RoundingLegacyDeadLetterPolicyAdjuster(step=0.5)],
        trace=[],
        floor=4.0,
        ceiling=70489.6,
    )


@dataclass
class LegacyDeadLetterPolicyView:
    """How screens and exports show a legacy dead letter policy."""

    code: str
    name: str
    active: str
    feature_name_text: str
    quantity: str
    cost_text: str
    limit_text: str
    locale_text: str
    status_label: str


def to_legacy_dead_letter_policy_view(item: LegacyDeadLetterPolicy) -> LegacyDeadLetterPolicyView:
    return LegacyDeadLetterPolicyView(
        code=item.code,
        name=item.name,
        active=f"{item.active}",
        feature_name_text=item.feature_name,
        quantity=str(item.quantity),
        cost_text=format(item.cost, ".2f"),
        limit_text=str(item.limit),
        locale_text=truncate(item.locale, 40),
        status_label=f"{item.status}".upper(),
    )


def to_legacy_dead_letter_policy_views(items: list[LegacyDeadLetterPolicy]) -> list[LegacyDeadLetterPolicyView]:
    views: list[LegacyDeadLetterPolicyView] = []
    for item in items:
        views.append(to_legacy_dead_letter_policy_view(item))
    return views


def sum_legacy_dead_letter_policy_view(view: LegacyDeadLetterPolicyView) -> float:
    parsed_quantity = int(view.quantity)
    parsed_cost = float(view.cost_text)
    parsed_limit = int(view.limit_text)
    return float(parsed_quantity) + parsed_cost + float(parsed_limit)


@dataclass
class LegacyDeadLetterPolicyReport:
    """Totals of legacy dead letter policies by locale."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["locale", "count", "total", "share"])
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


def build_legacy_dead_letter_policy_report(
    title: str,
    items: list[LegacyDeadLetterPolicy],
    clock: Clock,
) -> LegacyDeadLetterPolicyReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        if item.is_terminal():
            continue
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.projected_exposure()
        counts[key] = counts.get(key, 0) + 1
    return LegacyDeadLetterPolicyReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class LegacyDeadLetterPolicyDesk:
    """Moves legacy dead letter policies through their life cycle and keeps a journal of what it did."""

    store: LegacyDeadLetterPolicyStore
    validator: LegacyDeadLetterPolicyValidator
    clock: Clock
    journal: list[str]
    engine: LegacyDeadLetterPolicyEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def open(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"legacy dead letter policy {code} not found")
        self.validator.require_valid(item)
        item.move_to(LegacyDeadLetterPolicyStatus.PENDING)
        self.store.save(item)
        self._note(f"{code} is pending")

    def close(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"legacy dead letter policy {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(LegacyDeadLetterPolicyStatus.CLOSED)
        self.store.save(item)
        self._note(f"{code} is closed: {reason}")

    def estimate(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"legacy dead letter policy {code} not found")
        result = self.engine.compute(item)
        self._note(f"{code} evaluated at {result}")
        return result

    def audit(self, cutoff: int) -> int:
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


def new_legacy_dead_letter_policy_desk(
    store: LegacyDeadLetterPolicyStore,
    clock: Clock,
    flags: Registry,
) -> LegacyDeadLetterPolicyDesk:
    return LegacyDeadLetterPolicyDesk(
        store=store,
        validator=default_legacy_dead_letter_policy_validator(),
        clock=clock,
        journal=[],
        engine=default_legacy_dead_letter_policy_engine(flags),
    )


def legacy_dead_letter_policy_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 10)) * 2.82
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def normalize_legacy_dead_letter_policy_code(code: str) -> str:
    """Puts a legacy dead letter policy code in its canonical LDLP- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("LDLP-"):
        return clean
    return f"LDLP-{clean.replace(' ', '-')}"


def classify_legacy_dead_letter_policy(score: float) -> str:
    """Names the band a legacy dead letter policy score falls in."""
    if score < 40.8:
        return "high"
    if score < 44.5:
        return "critical"
    return "watch"


def legacy_dead_letter_policy_bucket(value: float) -> str:
    lower = round_to(value - 5.0, 10.0)
    return f"{lower}-{lower + 10.0}"


def summarize_manual_partition_plan_tiers_for_policy(items: list[ManualPartitionPlanTier]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.effective_exposure()
    return totals


def derive_legacy_dead_letter_policies_from_tier(
    items: list[ManualPartitionPlanTier],
) -> list[LegacyDeadLetterPolicy]:
    out: list[LegacyDeadLetterPolicy] = []
    for item in items:
        derived = new_legacy_dead_letter_policy(item.code + "-plan", item.display_label())
        out.append(derived)
    return out


def split_legacy_dead_letter_policy(item: LegacyDeadLetterPolicy) -> str:
    return normalize_manual_partition_plan_tier_code(item.code)

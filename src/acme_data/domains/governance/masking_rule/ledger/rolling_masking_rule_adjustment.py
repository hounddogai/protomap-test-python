"""Rolling masking rule adjustments: the record, its validation rules, stores, calculation, views, workflow, policies,
and what it derives from other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.governance.audit.rule.capped_audit_digest import CappedAuditDigest
from acme_data.domains.governance.audit.rule.primary_audit_plan import normalize_primary_audit_plan_code
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take, unique_strings
from acme_data.kit.numbers import clamp
from acme_data.kit.text import normalize, truncate


class RollingMaskingRuleAdjustmentStatus(StrEnum):
    """Where a rolling masking rule adjustment is in its life cycle."""

    PLANNED = "planned"
    SCHEDULED = "scheduled"
    IN_PROGRESS = "in_progress"
    COMPLETED = "completed"
    CANCELLED = "cancelled"


@dataclass
class RollingMaskingRuleAdjustment:
    """One rolling masking rule adjustment, with what the planners need to act on it."""

    code: str
    title: str
    label: str
    archived: bool
    limit: int
    channel: str
    minimum: float
    status: RollingMaskingRuleAdjustmentStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case RollingMaskingRuleAdjustmentStatus.CANCELLED:
                return True
        return False

    def can_move_to(self, next_: RollingMaskingRuleAdjustmentStatus) -> bool:
        match self.status:
            case RollingMaskingRuleAdjustmentStatus.PLANNED:
                match next_:
                    case RollingMaskingRuleAdjustmentStatus.COMPLETED:
                        return True
                return False
            case RollingMaskingRuleAdjustmentStatus.SCHEDULED:
                match next_:
                    case RollingMaskingRuleAdjustmentStatus.IN_PROGRESS | RollingMaskingRuleAdjustmentStatus.CANCELLED:
                        return True
                return False
            case RollingMaskingRuleAdjustmentStatus.IN_PROGRESS:
                return next_ == RollingMaskingRuleAdjustmentStatus.COMPLETED
            case RollingMaskingRuleAdjustmentStatus.COMPLETED:
                return next_ == RollingMaskingRuleAdjustmentStatus.CANCELLED
        return False

    def move_to(self, next_: RollingMaskingRuleAdjustmentStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"rolling masking rule adjustment {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{'rolling masking rule adjustment'} {self.code}"

    def projected_volume(self) -> float:
        return round(float(self.limit) + self.minimum, 2)

    def copy(self) -> RollingMaskingRuleAdjustment:
        return RollingMaskingRuleAdjustment(
            code=self.code,
            title=self.title,
            label=self.label,
            archived=self.archived,
            limit=self.limit,
            channel=self.channel,
            minimum=self.minimum,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.channel)


def new_rolling_masking_rule_adjustment(code: str, title: str) -> RollingMaskingRuleAdjustment:
    """Starts a rolling masking rule adjustment in status planned."""
    return RollingMaskingRuleAdjustment(
        code=code,
        title=title,
        label="",
        archived=False,
        limit=0,
        channel="",
        minimum=0.0,
        status=RollingMaskingRuleAdjustmentStatus.PLANNED,
    )


class RollingMaskingRuleAdjustmentRule(Protocol):
    """A rule a rolling masking rule adjustment must pass. Check returns its problems, or none."""

    def check(self, item: RollingMaskingRuleAdjustment) -> list[str]: ...


@dataclass
class RollingMaskingRuleAdjustmentLabelLengthRule:
    max_length: int

    def check(self, item: RollingMaskingRuleAdjustment) -> list[str]:
        size = len(item.label)
        if size > self.max_length:
            return [f"label is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class RollingMaskingRuleAdjustmentLimitRangeRule:
    min: int
    max: int

    def check(self, item: RollingMaskingRuleAdjustment) -> list[str]:
        value = item.limit
        if value < self.min or value > self.max:
            return [f"limit {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class RollingMaskingRuleAdjustmentCodePrefixRule:
    prefix: str

    def check(self, item: RollingMaskingRuleAdjustment) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class RollingMaskingRuleAdjustmentValidator:
    """Runs every rule of a rolling masking rule adjustment."""

    rules: list[RollingMaskingRuleAdjustmentRule]

    def validate(self, item: RollingMaskingRuleAdjustment) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: RollingMaskingRuleAdjustment) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[RollingMaskingRuleAdjustment]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_rolling_masking_rule_adjustment_validator() -> RollingMaskingRuleAdjustmentValidator:
    return RollingMaskingRuleAdjustmentValidator(
        rules=[RollingMaskingRuleAdjustmentLabelLengthRule(max_length=32), RollingMaskingRuleAdjustmentLimitRangeRule(min=32, max=120), RollingMaskingRuleAdjustmentCodePrefixRule(prefix="ACM")],
    )


class RollingMaskingRuleAdjustmentStore(Protocol):
    """Keeps rolling masking rule adjustments by code."""

    def find(self, code: str) -> RollingMaskingRuleAdjustment | None: ...

    def save(self, item: RollingMaskingRuleAdjustment) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[RollingMaskingRuleAdjustment]: ...


@dataclass
class MemoryRollingMaskingRuleAdjustmentStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, RollingMaskingRuleAdjustment]
    order: list[str]

    def find(self, code: str) -> RollingMaskingRuleAdjustment | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: RollingMaskingRuleAdjustment) -> None:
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

    def list(self) -> list[RollingMaskingRuleAdjustment]:
        out: list[RollingMaskingRuleAdjustment] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_rolling_masking_rule_adjustment_store() -> RollingMaskingRuleAdjustmentStore:
    return MemoryRollingMaskingRuleAdjustmentStore(items={}, order=[])


@dataclass
class CachedRollingMaskingRuleAdjustmentStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryRollingMaskingRuleAdjustmentStore
    entries: dict[str, RollingMaskingRuleAdjustment]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> RollingMaskingRuleAdjustment | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> RollingMaskingRuleAdjustment | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: RollingMaskingRuleAdjustment) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[RollingMaskingRuleAdjustment]:
        return self.inner.list()


def new_cached_rolling_masking_rule_adjustment_store(
    inner: MemoryRollingMaskingRuleAdjustmentStore,
    ttl: int,
    clock: Clock,
) -> RollingMaskingRuleAdjustmentStore:
    return CachedRollingMaskingRuleAdjustmentStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class RollingMaskingRuleAdjustmentQuery:
    """Selects rolling masking rule adjustments. Empty fields match all."""

    channel: str
    min_minimum: float
    statuses: list[str]
    limit: int

    def matches(self, item: RollingMaskingRuleAdjustment) -> bool:
        if self.channel != "" and normalize(item.channel) != normalize(self.channel):
            return False
        if item.minimum < self.min_minimum:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[RollingMaskingRuleAdjustment]) -> list[RollingMaskingRuleAdjustment]:
        matched: list[RollingMaskingRuleAdjustment] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_rolling_masking_rule_adjustments(
    store: RollingMaskingRuleAdjustmentStore,
    query: RollingMaskingRuleAdjustmentQuery,
) -> list[RollingMaskingRuleAdjustment]:
    return query.apply(store.list())


class RollingMaskingRuleAdjustmentStep(Protocol):
    """One step of the rolling masking rule adjustment calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: RollingMaskingRuleAdjustment, value: float) -> float: ...


@dataclass
class ChannelRollingMaskingRuleAdjustmentAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by channel"

    def adjust(self, item: RollingMaskingRuleAdjustment, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class TieredRollingMaskingRuleAdjustmentAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: RollingMaskingRuleAdjustment, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class RollingMaskingRuleAdjustmentMinimumOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus minimum times {self.weight}"

    def adjust(self, item: RollingMaskingRuleAdjustment, value: float) -> float:
        return value + item.minimum * self.weight


@dataclass
class MinimumRollingMaskingRuleAdjustmentAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: RollingMaskingRuleAdjustment, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class CapRollingMaskingRuleAdjustmentAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: RollingMaskingRuleAdjustment, value: float) -> float:
        return min(value, self.cap)


@dataclass
class PercentRollingMaskingRuleAdjustmentAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: RollingMaskingRuleAdjustment, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class RollingMaskingRuleAdjustmentEngine:
    """Runs the rolling masking rule adjustment steps in order and keeps a trace of each."""

    steps: list[RollingMaskingRuleAdjustmentStep]
    trace: list[str]
    floor: float
    ceiling: float

    def compute(self, item: RollingMaskingRuleAdjustment) -> float:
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

    def evaluate_all(self, items: list[RollingMaskingRuleAdjustment]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.compute(item)
        return results


def default_rolling_masking_rule_adjustment_engine() -> RollingMaskingRuleAdjustmentEngine:
    return RollingMaskingRuleAdjustmentEngine(
        steps=[ChannelRollingMaskingRuleAdjustmentAdjuster(factors={"online": 0.82, "retail": 1.1}), TieredRollingMaskingRuleAdjustmentAdjuster(bounds=[975.0, 1073.0, 1415.0, 2866.0], rates=[1.14, 0.89, 0.94, 0.96]), RollingMaskingRuleAdjustmentMinimumOffsetAdjuster(weight=0.7), MinimumRollingMaskingRuleAdjustmentAdjuster(minimum=33.6), CapRollingMaskingRuleAdjustmentAdjuster(cap=49814.0), PercentRollingMaskingRuleAdjustmentAdjuster(percent=4.1)],
        trace=[],
        floor=3.4,
        ceiling=32997.2,
    )


@dataclass
class RollingMaskingRuleAdjustmentView:
    """How screens and exports show a rolling masking rule adjustment."""

    code_text: str
    title: str
    label: str
    archived: str
    limit: str
    channel: str
    minimum: str
    status_label: str


def to_rolling_masking_rule_adjustment_view(item: RollingMaskingRuleAdjustment) -> RollingMaskingRuleAdjustmentView:
    return RollingMaskingRuleAdjustmentView(
        code_text=item.code,
        title=truncate(item.title, 80),
        label=item.label,
        archived=f"{item.archived}",
        limit=str(item.limit),
        channel=truncate(item.channel, 120),
        minimum=format(item.minimum, ".2f"),
        status_label=f"{item.status}".upper(),
    )


def to_rolling_masking_rule_adjustment_views(
    items: list[RollingMaskingRuleAdjustment],
) -> list[RollingMaskingRuleAdjustmentView]:
    views: list[RollingMaskingRuleAdjustmentView] = []
    for item in items:
        views.append(to_rolling_masking_rule_adjustment_view(item))
    return views


def sum_rolling_masking_rule_adjustment_view(view: RollingMaskingRuleAdjustmentView) -> float:
    parsed_limit = int(view.limit)
    parsed_minimum = float(view.minimum)
    return float(parsed_limit) + parsed_minimum


@dataclass
class RollingMaskingRuleAdjustmentService:
    """Moves rolling masking rule adjustments through their life cycle and keeps a journal of what it did."""

    store: RollingMaskingRuleAdjustmentStore
    validator: RollingMaskingRuleAdjustmentValidator
    clock: Clock
    journal: list[str]
    engine: RollingMaskingRuleAdjustmentEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def advance(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"rolling masking rule adjustment {code} not found")
        self.validator.require_valid(item)
        item.move_to(RollingMaskingRuleAdjustmentStatus.SCHEDULED)
        self.store.save(item)
        self._note(f"{code} is scheduled")

    def settle(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"rolling masking rule adjustment {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(RollingMaskingRuleAdjustmentStatus.CANCELLED)
        self.store.save(item)
        self._note(f"{code} is cancelled: {reason}")

    def quote(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"rolling masking rule adjustment {code} not found")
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


def new_rolling_masking_rule_adjustment_service(
    store: RollingMaskingRuleAdjustmentStore,
    clock: Clock,
) -> RollingMaskingRuleAdjustmentService:
    return RollingMaskingRuleAdjustmentService(
        store=store,
        validator=default_rolling_masking_rule_adjustment_validator(),
        clock=clock,
        journal=[],
        engine=default_rolling_masking_rule_adjustment_engine(),
    )


def merge_rolling_masking_rule_adjustment_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def rolling_masking_rule_adjustment_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 29462.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 29462.0:
            break
        spent += amount
        accepted += 1
    return accepted


def rolling_masking_rule_adjustment_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 5)) * 1.75
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def summarize_capped_audit_digests_for_adjustment(items: list[CappedAuditDigest]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.projected_volume()
    return totals


def derive_rolling_masking_rule_adjustments_from_digest(
    items: list[CappedAuditDigest],
) -> list[RollingMaskingRuleAdjustment]:
    out: list[RollingMaskingRuleAdjustment] = []
    for item in items:
        derived = new_rolling_masking_rule_adjustment(item.code + "-plan", item.label())
        out.append(derived)
    return out


def allocate_rolling_masking_rule_adjustment(item: RollingMaskingRuleAdjustment) -> str:
    return normalize_primary_audit_plan_code(item.code)

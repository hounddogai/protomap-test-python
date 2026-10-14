"""Masking rule adjustments: the record, its validation rules, stores, calculation, views, policies, and what it
derives from other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.governance.retention.preference.retention_policy import (
    RetentionPolicy,
    classify_retention_policy,
)
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take, unique_strings
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp_float
from acme_data.kit.text import normalize, truncate


class MaskingRuleAdjustmentStatus(StrEnum):
    """Where a masking rule adjustment is in its life cycle."""

    DRAFT = "draft"
    PENDING = "pending"
    ACTIVE = "active"
    SUSPENDED = "suspended"
    CLOSED = "closed"


@dataclass
class MaskingRuleAdjustment:
    """One masking rule adjustment, with what the planners need to act on it."""

    code: str
    name: str
    amount: float
    schema_version: int
    locale: str
    summary: str
    channel: str
    visible: bool
    attributes: dict[str, str]
    feature_name: str
    status: MaskingRuleAdjustmentStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case MaskingRuleAdjustmentStatus.CLOSED:
                return True
        return False

    def can_move_to(self, next_: MaskingRuleAdjustmentStatus) -> bool:
        match self.status:
            case MaskingRuleAdjustmentStatus.DRAFT:
                match next_:
                    case MaskingRuleAdjustmentStatus.ACTIVE | MaskingRuleAdjustmentStatus.SUSPENDED:
                        return True
                return False
            case MaskingRuleAdjustmentStatus.PENDING:
                return next_ == MaskingRuleAdjustmentStatus.CLOSED
            case MaskingRuleAdjustmentStatus.ACTIVE:
                return next_ == MaskingRuleAdjustmentStatus.SUSPENDED or next_ == MaskingRuleAdjustmentStatus.CLOSED
            case MaskingRuleAdjustmentStatus.SUSPENDED:
                return next_ == MaskingRuleAdjustmentStatus.CLOSED
        return False

    def move_to(self, next_: MaskingRuleAdjustmentStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"masking rule adjustment {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.schema_version += 1

    def label(self) -> str:
        return f"{self.code} [{self.name}]"

    def attribute(self, key: str, fallback: str) -> str:
        found = self.attributes.get(key)
        if found is None:
            return fallback
        if found.strip() == "":
            return fallback
        return found

    def projected_volume(self) -> float:
        return round(self.amount - float(self.schema_version), 2)

    def copy(self) -> MaskingRuleAdjustment:
        return MaskingRuleAdjustment(
            code=self.code,
            name=self.name,
            amount=self.amount,
            schema_version=self.schema_version,
            locale=self.locale,
            summary=self.summary,
            channel=self.channel,
            visible=self.visible,
            attributes=self.attributes,
            feature_name=self.feature_name,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.locale)


def new_masking_rule_adjustment(code: str, name: str) -> MaskingRuleAdjustment:
    """Starts a masking rule adjustment in status draft."""
    return MaskingRuleAdjustment(
        code=code,
        name=name,
        amount=0.0,
        schema_version=0,
        locale="",
        summary="",
        channel="",
        visible=False,
        attributes={},
        feature_name="",
        status=MaskingRuleAdjustmentStatus.DRAFT,
    )


class MaskingRuleAdjustmentRule(Protocol):
    """A rule a masking rule adjustment must pass. Check returns its problems, or none."""

    def check(self, item: MaskingRuleAdjustment) -> list[str]: ...


@dataclass
class MaskingRuleAdjustmentRequiredLocaleRule:
    message: str

    def check(self, item: MaskingRuleAdjustment) -> list[str]:
        if item.locale.strip() == "":
            return [self.message]
        return []


@dataclass
class MaskingRuleAdjustmentRequiredCodeRule:
    message: str

    def check(self, item: MaskingRuleAdjustment) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class MaskingRuleAdjustmentAmountRangeRule:
    min: float
    max: float

    def check(self, item: MaskingRuleAdjustment) -> list[str]:
        value = item.amount
        problems: list[str] = []
        if value < self.min:
            problems.append(f"amount {value} is below {self.min}")
        if value > self.max:
            problems.append(f"amount {value} is above {self.max}")
        return problems


@dataclass
class MaskingRuleAdjustmentValidator:
    """Runs every rule of a masking rule adjustment."""

    rules: list[MaskingRuleAdjustmentRule]

    def validate(self, item: MaskingRuleAdjustment) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: MaskingRuleAdjustment) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[MaskingRuleAdjustment]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_masking_rule_adjustment_validator() -> MaskingRuleAdjustmentValidator:
    return MaskingRuleAdjustmentValidator(
        rules=[MaskingRuleAdjustmentRequiredLocaleRule(message="masking rule adjustment needs a value"), MaskingRuleAdjustmentRequiredCodeRule(message="masking rule adjustment needs a value"), MaskingRuleAdjustmentAmountRangeRule(min=4.8, max=1538.1)],
    )


class MaskingRuleAdjustmentStore(Protocol):
    """Keeps masking rule adjustments by code."""

    def find(self, code: str) -> MaskingRuleAdjustment | None: ...

    def save(self, item: MaskingRuleAdjustment) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[MaskingRuleAdjustment]: ...


@dataclass
class MemoryMaskingRuleAdjustmentStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, MaskingRuleAdjustment]
    order: list[str]

    def find(self, code: str) -> MaskingRuleAdjustment | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: MaskingRuleAdjustment) -> None:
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

    def list(self) -> list[MaskingRuleAdjustment]:
        out: list[MaskingRuleAdjustment] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_masking_rule_adjustment_store() -> MaskingRuleAdjustmentStore:
    return MemoryMaskingRuleAdjustmentStore(items={}, order=[])


@dataclass
class CachedMaskingRuleAdjustmentStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryMaskingRuleAdjustmentStore
    entries: dict[str, MaskingRuleAdjustment]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> MaskingRuleAdjustment | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> MaskingRuleAdjustment | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: MaskingRuleAdjustment) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[MaskingRuleAdjustment]:
        return self.inner.list()


def new_cached_masking_rule_adjustment_store(
    inner: MemoryMaskingRuleAdjustmentStore,
    ttl: int,
    clock: Clock,
) -> MaskingRuleAdjustmentStore:
    return CachedMaskingRuleAdjustmentStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class MaskingRuleAdjustmentQuery:
    """Selects masking rule adjustments. Empty fields match all."""

    locale: str
    min_amount: float
    statuses: list[str]
    limit: int

    def matches(self, item: MaskingRuleAdjustment) -> bool:
        if self.locale != "" and normalize(item.locale) != normalize(self.locale):
            return False
        if item.amount < self.min_amount:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[MaskingRuleAdjustment]) -> list[MaskingRuleAdjustment]:
        matched: list[MaskingRuleAdjustment] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_masking_rule_adjustments(
    store: MaskingRuleAdjustmentStore,
    query: MaskingRuleAdjustmentQuery,
) -> list[MaskingRuleAdjustment]:
    return query.apply(store.list())


class MaskingRuleAdjustmentModifier(Protocol):
    """One step of the masking rule adjustment calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: MaskingRuleAdjustment, value: float) -> float: ...


@dataclass
class TieredMaskingRuleAdjustmentAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: MaskingRuleAdjustment, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class CapMaskingRuleAdjustmentAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: MaskingRuleAdjustment, value: float) -> float:
        return min(value, self.cap)


@dataclass
class MaskingRuleAdjustmentSchemaVersionOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus schema version times {self.weight}"

    def adjust(self, item: MaskingRuleAdjustment, value: float) -> float:
        return value + float(item.schema_version) * self.weight


@dataclass
class MinimumMaskingRuleAdjustmentAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: MaskingRuleAdjustment, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class FlaggedMaskingRuleAdjustmentAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: MaskingRuleAdjustment, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class PercentMaskingRuleAdjustmentAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: MaskingRuleAdjustment, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class MaskingRuleAdjustmentEngine:
    """Runs the masking rule adjustment steps in order and keeps a trace of each."""

    steps: list[MaskingRuleAdjustmentModifier]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: MaskingRuleAdjustment) -> float:
        current = item.projected_volume()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[MaskingRuleAdjustment]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_masking_rule_adjustment_engine(flags: Registry) -> MaskingRuleAdjustmentEngine:
    return MaskingRuleAdjustmentEngine(
        steps=[TieredMaskingRuleAdjustmentAdjuster(bounds=[1776.0, 7493.0, 7635.0, 7697.0], rates=[0.81, 0.97, 1.1, 0.82]), CapMaskingRuleAdjustmentAdjuster(cap=28345.0), MaskingRuleAdjustmentSchemaVersionOffsetAdjuster(weight=0.63), MinimumMaskingRuleAdjustmentAdjuster(minimum=29.9), FlaggedMaskingRuleAdjustmentAdjuster(flags=flags, flag="masking-rule-adjustment-pending", percent=4.5), PercentMaskingRuleAdjustmentAdjuster(percent=19.9)],
        trace=[],
        floor=1.6,
        ceiling=7376.8,
    )


@dataclass
class MaskingRuleAdjustmentView:
    """How screens and exports show a masking rule adjustment."""

    code: str
    name: str
    amount: str
    schema_version: str
    locale_text: str
    summary: str
    channel_text: str
    visible_text: str
    feature_name: str
    status_label: str


def to_masking_rule_adjustment_view(item: MaskingRuleAdjustment) -> MaskingRuleAdjustmentView:
    return MaskingRuleAdjustmentView(
        code=item.code,
        name=truncate(item.name, 40),
        amount=format(item.amount, ".2f"),
        schema_version=str(item.schema_version),
        locale_text=item.locale,
        summary=item.summary,
        channel_text=item.channel,
        visible_text=f"{item.visible}",
        feature_name=item.feature_name,
        status_label=f"{item.status}".upper(),
    )


def to_masking_rule_adjustment_views(items: list[MaskingRuleAdjustment]) -> list[MaskingRuleAdjustmentView]:
    views: list[MaskingRuleAdjustmentView] = []
    for item in items:
        views.append(to_masking_rule_adjustment_view(item))
    return views


def sum_masking_rule_adjustment_view(view: MaskingRuleAdjustmentView) -> float:
    parsed_amount = float(view.amount)
    parsed_schema_version = int(view.schema_version)
    return parsed_amount + float(parsed_schema_version)


def merge_masking_rule_adjustment_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def normalize_masking_rule_adjustment_code(code: str) -> str:
    """Puts a masking rule adjustment code in its canonical MRA- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("MRA-"):
        return clean
    return f"MRA-{clean.replace(' ', '-')}"


def classify_masking_rule_adjustment(score: float) -> str:
    """Names the band a masking rule adjustment score falls in."""
    if score < 33.1:
        return "high"
    if score < 82.8:
        return "critical"
    return "elevated"


def summarize_retention_policies_for_adjustment(items: list[RetentionPolicy]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.weighted_exposure()
    return totals


def derive_masking_rule_adjustments_from_policy(items: list[RetentionPolicy]) -> list[MaskingRuleAdjustment]:
    out: list[MaskingRuleAdjustment] = []
    for item in items:
        derived = new_masking_rule_adjustment(item.code + "-copy", item.label())
        out.append(derived)
    return out


def merge_masking_rule_adjustment(item: MaskingRuleAdjustment) -> str:
    return classify_retention_policy(item.projected_volume())

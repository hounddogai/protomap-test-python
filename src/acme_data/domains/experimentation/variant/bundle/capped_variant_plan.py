"""Capped variant plans: the record, its validation rules, stores, calculation, views, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp, clamp_float, round_to
from acme_data.kit.text import normalize, truncate


class CappedVariantPlanStatus(StrEnum):
    """Where a capped variant plan is in its life cycle."""

    REQUESTED = "requested"
    GRANTED = "granted"
    REVOKED = "revoked"
    EXPIRED = "expired"


@dataclass
class CappedVariantPlan:
    """One capped variant plan, with what the planners need to act on it."""

    code: str
    label: str
    ends_at: int
    description: str
    approved: bool
    version: int
    phone: str
    pinned: bool
    status: CappedVariantPlanStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case CappedVariantPlanStatus.EXPIRED:
                return True
        return False

    def can_move_to(self, next_: CappedVariantPlanStatus) -> bool:
        match self.status:
            case CappedVariantPlanStatus.REQUESTED:
                match next_:
                    case CappedVariantPlanStatus.GRANTED | CappedVariantPlanStatus.REVOKED:
                        return True
                return False
            case CappedVariantPlanStatus.GRANTED:
                match next_:
                    case CappedVariantPlanStatus.REVOKED | CappedVariantPlanStatus.EXPIRED:
                        return True
                return False
            case CappedVariantPlanStatus.REVOKED:
                match next_:
                    case CappedVariantPlanStatus.EXPIRED:
                        return True
                return False
        return False

    def move_to(self, next_: CappedVariantPlanStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"capped variant plan {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.ends_at = int(time.time())
        self.version += 1

    def display_label(self) -> str:
        return f"{self.code} [{self.label}]"

    def effective_value(self) -> float:
        return round(float(self.version) + float(self.ends_at), 2)

    def copy(self) -> CappedVariantPlan:
        return CappedVariantPlan(
            code=self.code,
            label=self.label,
            ends_at=self.ends_at,
            description=self.description,
            approved=self.approved,
            version=self.version,
            phone=self.phone,
            pinned=self.pinned,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.label)


def new_capped_variant_plan(code: str, label: str) -> CappedVariantPlan:
    """Starts a capped variant plan in status requested."""
    return CappedVariantPlan(
        code=code,
        label=label,
        ends_at=0,
        description="",
        approved=False,
        version=0,
        phone="",
        pinned=False,
        status=CappedVariantPlanStatus.REQUESTED,
    )


class CappedVariantPlanRule(Protocol):
    """A rule a capped variant plan must pass. Check returns its problems, or none."""

    def check(self, item: CappedVariantPlan) -> list[str]: ...


@dataclass
class CappedVariantPlanVersionRangeRule:
    min: int
    max: int

    def check(self, item: CappedVariantPlan) -> list[str]:
        value = item.version
        problems: list[str] = []
        if value < self.min:
            problems.append(f"version {value} is below {self.min}")
        if value > self.max:
            problems.append(f"version {value} is above {self.max}")
        return problems


@dataclass
class CappedVariantPlanRequiredDescriptionRule:
    message: str

    def check(self, item: CappedVariantPlan) -> list[str]:
        if item.description.strip() == "":
            return [self.message]
        return []


@dataclass
class CappedVariantPlanCodePrefixRule:
    prefix: str

    def check(self, item: CappedVariantPlan) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class CappedVariantPlanRequiredLabelRule:
    message: str

    def check(self, item: CappedVariantPlan) -> list[str]:
        if item.label.strip() == "":
            return [self.message]
        return []


@dataclass
class CappedVariantPlanPhoneLengthRule:
    max_length: int

    def check(self, item: CappedVariantPlan) -> list[str]:
        size = len(item.phone)
        if size > self.max_length:
            return [f"phone is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class CappedVariantPlanValidator:
    """Runs every rule of a capped variant plan."""

    rules: list[CappedVariantPlanRule]

    def validate(self, item: CappedVariantPlan) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: CappedVariantPlan) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[CappedVariantPlan]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_capped_variant_plan_validator() -> CappedVariantPlanValidator:
    return CappedVariantPlanValidator(
        rules=[CappedVariantPlanVersionRangeRule(min=86400, max=86400), CappedVariantPlanRequiredDescriptionRule(message="capped variant plan needs a value"), CappedVariantPlanCodePrefixRule(prefix="OPS"), CappedVariantPlanRequiredLabelRule(message="capped variant plan needs this field"), CappedVariantPlanPhoneLengthRule(max_length=255)],
    )


class CappedVariantPlanStore(Protocol):
    """Keeps capped variant plans by code."""

    def find(self, code: str) -> CappedVariantPlan | None: ...

    def save(self, item: CappedVariantPlan) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[CappedVariantPlan]: ...


@dataclass
class MemoryCappedVariantPlanStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, CappedVariantPlan]
    order: list[str]

    def find(self, code: str) -> CappedVariantPlan | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: CappedVariantPlan) -> None:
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

    def list(self) -> list[CappedVariantPlan]:
        out: list[CappedVariantPlan] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_capped_variant_plan_store() -> CappedVariantPlanStore:
    return MemoryCappedVariantPlanStore(items={}, order=[])


@dataclass
class CachedCappedVariantPlanStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryCappedVariantPlanStore
    entries: dict[str, CappedVariantPlan]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> CappedVariantPlan | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> CappedVariantPlan | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: CappedVariantPlan) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[CappedVariantPlan]:
        return self.inner.list()


def new_cached_capped_variant_plan_store(
    inner: MemoryCappedVariantPlanStore,
    ttl: int,
    clock: Clock,
) -> CappedVariantPlanStore:
    return CachedCappedVariantPlanStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class CappedVariantPlanQuery:
    """Selects capped variant plans. Empty fields match all."""

    label: str
    min_version: int
    statuses: list[str]
    limit: int

    def matches(self, item: CappedVariantPlan) -> bool:
        if self.label != "" and normalize(item.label) != normalize(self.label):
            return False
        if item.version < self.min_version:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[CappedVariantPlan]) -> list[CappedVariantPlan]:
        matched: list[CappedVariantPlan] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_capped_variant_plans(
    store: CappedVariantPlanStore,
    query: CappedVariantPlanQuery,
) -> list[CappedVariantPlan]:
    return query.apply(store.list())


class CappedVariantPlanModifier(Protocol):
    """One step of the capped variant plan calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: CappedVariantPlan, value: float) -> float: ...


@dataclass
class CapCappedVariantPlanAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: CappedVariantPlan, value: float) -> float:
        return min(value, self.cap)


@dataclass
class FlaggedCappedVariantPlanAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: CappedVariantPlan, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class RoundingCappedVariantPlanAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: CappedVariantPlan, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class CappedVariantPlanEngine:
    """Runs the capped variant plan steps in order and keeps a trace of each."""

    steps: list[CappedVariantPlanModifier]
    trace: list[str]
    floor: float
    ceiling: float

    def price(self, item: CappedVariantPlan) -> float:
        current = item.effective_value()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[CappedVariantPlan]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.price(item)
        return results


def default_capped_variant_plan_engine(flags: Registry) -> CappedVariantPlanEngine:
    return CappedVariantPlanEngine(
        steps=[CapCappedVariantPlanAdjuster(cap=33470.0), FlaggedCappedVariantPlanAdjuster(flags=flags, flag="capped-variant-plan-default", percent=-7.5), RoundingCappedVariantPlanAdjuster(step=5.0)],
        trace=[],
        floor=3.2,
        ceiling=19995.3,
    )


@dataclass
class CappedVariantPlanView:
    """How screens and exports show a capped variant plan."""

    code: str
    label: str
    ends_at_text: str
    description: str
    approved: str
    version: str
    phone_text: str
    pinned_text: str
    status_label: str


def to_capped_variant_plan_view(item: CappedVariantPlan) -> CappedVariantPlanView:
    return CappedVariantPlanView(
        code=truncate(item.code, 120),
        label=truncate(item.label, 120),
        ends_at_text=str(item.ends_at),
        description=item.description,
        approved=f"{item.approved}",
        version=str(item.version),
        phone_text=truncate(item.phone, 80),
        pinned_text=f"{item.pinned}",
        status_label=f"{item.status}".upper(),
    )


def to_capped_variant_plan_views(items: list[CappedVariantPlan]) -> list[CappedVariantPlanView]:
    views: list[CappedVariantPlanView] = []
    for item in items:
        views.append(to_capped_variant_plan_view(item))
    return views


def sum_capped_variant_plan_view(view: CappedVariantPlanView) -> float:
    parsed_ends_at = int(view.ends_at_text)
    parsed_version = int(view.version)
    return float(parsed_ends_at) + float(parsed_version)


def capped_variant_plan_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 5)) * 1.81
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def classify_capped_variant_plan(score: float) -> str:
    """Names the band a capped variant plan score falls in."""
    if score < 31.3:
        return "critical"
    if score < 58.8:
        return "ok"
    return "watch"


def capped_variant_plan_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 86128.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 86128.0:
            break
        spent += amount
        accepted += 1
    return accepted

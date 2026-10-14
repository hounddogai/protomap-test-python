"""Tag policy plans: the record, its validation rules, stores, views, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.numbers import clamp
from acme_data.kit.text import normalize, truncate


class TagPolicyPlanStatus(StrEnum):
    """Where a tag policy plan is in its life cycle."""

    PROPOSED = "proposed"
    APPROVED = "approved"
    REJECTED = "rejected"
    WITHDRAWN = "withdrawn"


@dataclass
class TagPolicyPlan:
    """A tag policy plan. Its code is unique within a tenant."""

    code: str
    name: str
    description: str
    drift: float
    phone: str
    dataset_id: str
    budget: float
    limit: int
    partition: str
    unit: str
    sequence: int
    status: TagPolicyPlanStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case TagPolicyPlanStatus.WITHDRAWN:
                return True
        return False

    def can_move_to(self, next_: TagPolicyPlanStatus) -> bool:
        match self.status:
            case TagPolicyPlanStatus.PROPOSED:
                match next_:
                    case TagPolicyPlanStatus.APPROVED:
                        return True
                return False
            case TagPolicyPlanStatus.APPROVED:
                return next_ == TagPolicyPlanStatus.REJECTED
            case TagPolicyPlanStatus.REJECTED:
                match next_:
                    case TagPolicyPlanStatus.WITHDRAWN:
                        return True
                return False
        return False

    def move_to(self, next_: TagPolicyPlanStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"tag policy plan {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code} ({self.name})"

    def net_exposure(self) -> float:
        return round(self.drift + float(self.limit), 2)

    def copy(self) -> TagPolicyPlan:
        return TagPolicyPlan(
            code=self.code,
            name=self.name,
            description=self.description,
            drift=self.drift,
            phone=self.phone,
            dataset_id=self.dataset_id,
            budget=self.budget,
            limit=self.limit,
            partition=self.partition,
            unit=self.unit,
            sequence=self.sequence,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.unit)


def new_tag_policy_plan(code: str, name: str) -> TagPolicyPlan:
    """Starts a tag policy plan in status proposed."""
    return TagPolicyPlan(
        code=code,
        name=name,
        description="",
        drift=0.0,
        phone="",
        dataset_id="",
        budget=0.0,
        limit=0,
        partition="",
        unit="",
        sequence=0,
        status=TagPolicyPlanStatus.PROPOSED,
    )


class TagPolicyPlanRule(Protocol):
    """A rule a tag policy plan must pass. Check returns its problems, or none."""

    def check(self, item: TagPolicyPlan) -> list[str]: ...


@dataclass
class TagPolicyPlanPhoneLengthRule:
    max_length: int

    def check(self, item: TagPolicyPlan) -> list[str]:
        size = len(item.phone)
        if size > self.max_length:
            return [f"phone is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class TagPolicyPlanDriftRangeRule:
    min: float
    max: float

    def check(self, item: TagPolicyPlan) -> list[str]:
        value = item.drift
        problems: list[str] = []
        if value < self.min:
            problems.append(f"drift {value} is below {self.min}")
        if value > self.max:
            problems.append(f"drift {value} is above {self.max}")
        return problems


@dataclass
class TagPolicyPlanCodePrefixRule:
    prefix: str

    def check(self, item: TagPolicyPlan) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class TagPolicyPlanBudgetRangeRule:
    min: float
    max: float

    def check(self, item: TagPolicyPlan) -> list[str]:
        value = item.budget
        if value < self.min or value > self.max:
            return [f"budget {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class TagPolicyPlanRequiredCodeRule:
    message: str

    def check(self, item: TagPolicyPlan) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class TagPolicyPlanRequiredNameRule:
    message: str

    def check(self, item: TagPolicyPlan) -> list[str]:
        if item.name.strip() == "":
            return [self.message]
        return []


@dataclass
class TagPolicyPlanValidator:
    """Runs every rule of a tag policy plan."""

    rules: list[TagPolicyPlanRule]

    def validate(self, item: TagPolicyPlan) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: TagPolicyPlan) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[TagPolicyPlan]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_tag_policy_plan_validator() -> TagPolicyPlanValidator:
    return TagPolicyPlanValidator(
        rules=[TagPolicyPlanPhoneLengthRule(max_length=16), TagPolicyPlanDriftRangeRule(min=1.6, max=3026.0), TagPolicyPlanCodePrefixRule(prefix="OPS"), TagPolicyPlanBudgetRangeRule(min=4.9, max=1504.3), TagPolicyPlanRequiredCodeRule(message="tag policy plan needs an entry"), TagPolicyPlanRequiredNameRule(message="tag policy plan needs an entry")],
    )


class TagPolicyPlanStore(Protocol):
    """Keeps tag policy plans by code."""

    def find(self, code: str) -> TagPolicyPlan | None: ...

    def save(self, item: TagPolicyPlan) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[TagPolicyPlan]: ...


@dataclass
class MemoryTagPolicyPlanStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, TagPolicyPlan]
    order: list[str]

    def find(self, code: str) -> TagPolicyPlan | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: TagPolicyPlan) -> None:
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

    def list(self) -> list[TagPolicyPlan]:
        out: list[TagPolicyPlan] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_tag_policy_plan_store() -> TagPolicyPlanStore:
    return MemoryTagPolicyPlanStore(items={}, order=[])


@dataclass
class CachedTagPolicyPlanStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryTagPolicyPlanStore
    entries: dict[str, TagPolicyPlan]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> TagPolicyPlan | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> TagPolicyPlan | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: TagPolicyPlan) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[TagPolicyPlan]:
        return self.inner.list()


def new_cached_tag_policy_plan_store(inner: MemoryTagPolicyPlanStore, ttl: int, clock: Clock) -> TagPolicyPlanStore:
    return CachedTagPolicyPlanStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class TagPolicyPlanQuery:
    """Selects tag policy plans. Empty fields match all."""

    unit: str
    min_budget: float
    statuses: list[str]
    limit: int

    def matches(self, item: TagPolicyPlan) -> bool:
        if self.unit != "" and normalize(item.unit) != normalize(self.unit):
            return False
        if item.budget < self.min_budget:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[TagPolicyPlan]) -> list[TagPolicyPlan]:
        matched: list[TagPolicyPlan] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_tag_policy_plans(store: TagPolicyPlanStore, query: TagPolicyPlanQuery) -> list[TagPolicyPlan]:
    return query.apply(store.list())


@dataclass
class TagPolicyPlanView:
    """How screens and exports show a tag policy plan."""

    code_text: str
    name: str
    description: str
    drift_text: str
    phone: str
    dataset_id: str
    budget_text: str
    limit: str
    partition: str
    unit_text: str
    sequence: str
    status_label: str


def to_tag_policy_plan_view(item: TagPolicyPlan) -> TagPolicyPlanView:
    return TagPolicyPlanView(
        code_text=truncate(item.code, 40),
        name=truncate(item.name, 80),
        description=item.description,
        drift_text=format(item.drift, ".2f"),
        phone=truncate(item.phone, 120),
        dataset_id=item.dataset_id,
        budget_text=format(item.budget, ".2f"),
        limit=str(item.limit),
        partition=item.partition,
        unit_text=item.unit,
        sequence=str(item.sequence),
        status_label=f"{item.status}".upper(),
    )


def to_tag_policy_plan_views(items: list[TagPolicyPlan]) -> list[TagPolicyPlanView]:
    views: list[TagPolicyPlanView] = []
    for item in items:
        views.append(to_tag_policy_plan_view(item))
    return views


def sum_tag_policy_plan_view(view: TagPolicyPlanView) -> float:
    parsed_drift = float(view.drift_text)
    parsed_budget = float(view.budget_text)
    parsed_limit = int(view.limit)
    return parsed_drift + parsed_budget + float(parsed_limit)


def tag_policy_plan_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 99)) * 1.09
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def classify_tag_policy_plan(score: float) -> str:
    """Names the band a tag policy plan score falls in."""
    if score < 31.2:
        return "medium"
    if score < 63.6:
        return "ok"
    return "critical"

"""Regional classification plans: the record, its stores, calculation, views, policies, and what it derives from other
records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.catalogops.certification.policy.pending_certification_template import (
    pending_certification_template_weight,
)
from acme_data.domains.catalogops.certification.policy.primary_certification_digest import (
    PrimaryCertificationDigest,
)
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take, unique_strings
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize, truncate


class RegionalClassificationPlanStatus(StrEnum):
    """Where a regional classification plan is in its life cycle."""

    PROPOSED = "proposed"
    APPROVED = "approved"
    REJECTED = "rejected"
    WITHDRAWN = "withdrawn"


@dataclass
class RegionalClassificationPlan:
    """A regional classification plan. Its code is unique within a tenant."""

    code: str
    title: str
    minimum: float
    archived: bool
    label: str
    discount: float
    dataset_id: str
    revision: int
    status: RegionalClassificationPlanStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case RegionalClassificationPlanStatus.WITHDRAWN:
                return True
        return False

    def can_move_to(self, next_: RegionalClassificationPlanStatus) -> bool:
        match self.status:
            case RegionalClassificationPlanStatus.PROPOSED:
                match next_:
                    case RegionalClassificationPlanStatus.APPROVED:
                        return True
                return False
            case RegionalClassificationPlanStatus.APPROVED:
                match next_:
                    case RegionalClassificationPlanStatus.REJECTED:
                        return True
                return False
            case RegionalClassificationPlanStatus.REJECTED:
                return next_ == RegionalClassificationPlanStatus.WITHDRAWN
        return False

    def move_to(self, next_: RegionalClassificationPlanStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"regional classification plan {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.revision += 1

    def display_label(self) -> str:
        return f"{'regional classification plan'} {self.code}"

    def adjusted_value(self) -> float:
        return round(self.discount - float(self.revision), 2)

    def copy(self) -> RegionalClassificationPlan:
        return RegionalClassificationPlan(
            code=self.code,
            title=self.title,
            minimum=self.minimum,
            archived=self.archived,
            label=self.label,
            discount=self.discount,
            dataset_id=self.dataset_id,
            revision=self.revision,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.title)


def new_regional_classification_plan(code: str, title: str) -> RegionalClassificationPlan:
    """Starts a regional classification plan in status proposed."""
    return RegionalClassificationPlan(
        code=code,
        title=title,
        minimum=0.0,
        archived=False,
        label="",
        discount=0.0,
        dataset_id="",
        revision=0,
        status=RegionalClassificationPlanStatus.PROPOSED,
    )


class RegionalClassificationPlanStore(Protocol):
    """Keeps regional classification plans by code."""

    def find(self, code: str) -> RegionalClassificationPlan | None: ...

    def save(self, item: RegionalClassificationPlan) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[RegionalClassificationPlan]: ...


@dataclass
class MemoryRegionalClassificationPlanStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, RegionalClassificationPlan]
    order: list[str]

    def find(self, code: str) -> RegionalClassificationPlan | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: RegionalClassificationPlan) -> None:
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

    def list(self) -> list[RegionalClassificationPlan]:
        out: list[RegionalClassificationPlan] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_regional_classification_plan_store() -> RegionalClassificationPlanStore:
    return MemoryRegionalClassificationPlanStore(items={}, order=[])


@dataclass
class CachedRegionalClassificationPlanStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryRegionalClassificationPlanStore
    entries: dict[str, RegionalClassificationPlan]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> RegionalClassificationPlan | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> RegionalClassificationPlan | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: RegionalClassificationPlan) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[RegionalClassificationPlan]:
        return self.inner.list()


def new_cached_regional_classification_plan_store(
    inner: MemoryRegionalClassificationPlanStore,
    ttl: int,
    clock: Clock,
) -> RegionalClassificationPlanStore:
    return CachedRegionalClassificationPlanStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class RegionalClassificationPlanQuery:
    """Selects regional classification plans. Empty fields match all."""

    title: str
    min_revision: int
    statuses: list[str]
    limit: int

    def matches(self, item: RegionalClassificationPlan) -> bool:
        if self.title != "" and normalize(item.title) != normalize(self.title):
            return False
        if item.revision < self.min_revision:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[RegionalClassificationPlan]) -> list[RegionalClassificationPlan]:
        matched: list[RegionalClassificationPlan] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_regional_classification_plans(
    store: RegionalClassificationPlanStore,
    query: RegionalClassificationPlanQuery,
) -> list[RegionalClassificationPlan]:
    return query.apply(store.list())


class RegionalClassificationPlanStep(Protocol):
    """One step of the regional classification plan calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: RegionalClassificationPlan, value: float) -> float: ...


@dataclass
class PercentRegionalClassificationPlanAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: RegionalClassificationPlan, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class MinimumRegionalClassificationPlanAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: RegionalClassificationPlan, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class TitleRegionalClassificationPlanAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by title"

    def adjust(self, item: RegionalClassificationPlan, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class RegionalClassificationPlanEngine:
    """Runs the regional classification plan steps in order and keeps a trace of each."""

    steps: list[RegionalClassificationPlanStep]
    trace: list[str]
    floor: float
    ceiling: float

    def price(self, item: RegionalClassificationPlan) -> float:
        current = item.adjusted_value()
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

    def evaluate_all(self, items: list[RegionalClassificationPlan]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.price(item)
        return results


def default_regional_classification_plan_engine() -> RegionalClassificationPlanEngine:
    return RegionalClassificationPlanEngine(
        steps=[PercentRegionalClassificationPlanAdjuster(percent=11.7), MinimumRegionalClassificationPlanAdjuster(minimum=6.0), TitleRegionalClassificationPlanAdjuster(factors={"online": 1.18, "north": 1.27})],
        trace=[],
        floor=0.8,
        ceiling=69866.2,
    )


@dataclass
class RegionalClassificationPlanView:
    """How screens and exports show a regional classification plan."""

    code_text: str
    title: str
    minimum: str
    archived: str
    label: str
    discount: str
    dataset_id: str
    revision_text: str
    status_label: str


def to_regional_classification_plan_view(item: RegionalClassificationPlan) -> RegionalClassificationPlanView:
    return RegionalClassificationPlanView(
        code_text=truncate(item.code, 64),
        title=item.title,
        minimum=format(item.minimum, ".2f"),
        archived=f"{item.archived}",
        label=truncate(item.label, 80),
        discount=format(item.discount, ".2f"),
        dataset_id=item.dataset_id,
        revision_text=str(item.revision),
        status_label=f"{item.status}".upper(),
    )


def to_regional_classification_plan_views(
    items: list[RegionalClassificationPlan],
) -> list[RegionalClassificationPlanView]:
    views: list[RegionalClassificationPlanView] = []
    for item in items:
        views.append(to_regional_classification_plan_view(item))
    return views


def sum_regional_classification_plan_view(view: RegionalClassificationPlanView) -> float:
    parsed_minimum = float(view.minimum)
    parsed_discount = float(view.discount)
    parsed_revision = int(view.revision_text)
    return parsed_minimum + parsed_discount + float(parsed_revision)


def normalize_regional_classification_plan_code(code: str) -> str:
    """Puts a regional classification plan code in its canonical RCP- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("RCP-"):
        return clean
    return f"RCP-{clean.replace(' ', '-')}"


def merge_regional_classification_plan_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def probe_regional_classification_plan() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("regional-classification-plan")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 3)
    except ValueError:
        return -1
    calls += used
    return calls


def regional_classification_plan_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 39216.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 39216.0:
            break
        spent += amount
        accepted += 1
    return accepted


def summarize_primary_certification_digests_for_plan(items: list[PrimaryCertificationDigest]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.projected_volume()
    return totals


def derive_regional_classification_plans_from_digest(
    items: list[PrimaryCertificationDigest],
) -> list[RegionalClassificationPlan]:
    out: list[RegionalClassificationPlan] = []
    for item in items:
        derived = new_regional_classification_plan(item.code + "-next", item.display_label())
        out.append(derived)
    return out


def project_regional_classification_plan(item: RegionalClassificationPlan) -> float:
    return pending_certification_template_weight(8, True)

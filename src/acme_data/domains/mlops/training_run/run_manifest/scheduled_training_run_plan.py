"""Scheduled training run plans: the record, its validation rules, stores, views, policies, and what it derives from
other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.mlops.deployment.request.deployment_request import (
    DeploymentRequest,
    normalize_deployment_request_code,
)
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take, unique_strings
from acme_data.kit.text import normalize, truncate


class ScheduledTrainingRunPlanStatus(StrEnum):
    """Where a scheduled training run plan is in its life cycle."""

    OPEN = "open"
    IN_REVIEW = "in_review"
    RESOLVED = "resolved"
    REOPENED = "reopened"
    ARCHIVED = "archived"


@dataclass
class ScheduledTrainingRunPlan:
    """A scheduled training run plan as the training run team keeps it."""

    code: str
    name: str
    locale: str
    grace_days: int
    country: str
    floor_value: float
    summary: str
    status: ScheduledTrainingRunPlanStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ScheduledTrainingRunPlanStatus.ARCHIVED:
                return True
        return False

    def can_move_to(self, next_: ScheduledTrainingRunPlanStatus) -> bool:
        match self.status:
            case ScheduledTrainingRunPlanStatus.OPEN:
                return next_ == ScheduledTrainingRunPlanStatus.IN_REVIEW
            case ScheduledTrainingRunPlanStatus.IN_REVIEW:
                return next_ == ScheduledTrainingRunPlanStatus.REOPENED or next_ == ScheduledTrainingRunPlanStatus.ARCHIVED
            case ScheduledTrainingRunPlanStatus.RESOLVED:
                match next_:
                    case ScheduledTrainingRunPlanStatus.ARCHIVED:
                        return True
                return False
            case ScheduledTrainingRunPlanStatus.REOPENED:
                match next_:
                    case ScheduledTrainingRunPlanStatus.ARCHIVED:
                        return True
                return False
        return False

    def move_to(self, next_: ScheduledTrainingRunPlanStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"scheduled training run plan {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code} [{self.name}]"

    def weighted_volume(self) -> float:
        return round(self.floor_value + float(self.grace_days), 2)

    def copy(self) -> ScheduledTrainingRunPlan:
        return ScheduledTrainingRunPlan(
            code=self.code,
            name=self.name,
            locale=self.locale,
            grace_days=self.grace_days,
            country=self.country,
            floor_value=self.floor_value,
            summary=self.summary,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.locale)


def new_scheduled_training_run_plan(code: str, name: str) -> ScheduledTrainingRunPlan:
    """Starts a scheduled training run plan in status open."""
    return ScheduledTrainingRunPlan(
        code=code,
        name=name,
        locale="",
        grace_days=0,
        country="",
        floor_value=0.0,
        summary="",
        status=ScheduledTrainingRunPlanStatus.OPEN,
    )


class ScheduledTrainingRunPlanRule(Protocol):
    """A rule a scheduled training run plan must pass. Check returns its problems, or none."""

    def check(self, item: ScheduledTrainingRunPlan) -> list[str]: ...


@dataclass
class ScheduledTrainingRunPlanGraceDaysRangeRule:
    min: int
    max: int

    def check(self, item: ScheduledTrainingRunPlan) -> list[str]:
        value = item.grace_days
        if value < self.min or value > self.max:
            return [f"grace days {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class ScheduledTrainingRunPlanFloorValueRangeRule:
    min: float
    max: float

    def check(self, item: ScheduledTrainingRunPlan) -> list[str]:
        value = item.floor_value
        if value < self.min or value > self.max:
            return [f"floor value {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class ScheduledTrainingRunPlanRequiredLocaleRule:
    message: str

    def check(self, item: ScheduledTrainingRunPlan) -> list[str]:
        if item.locale.strip() == "":
            return [self.message]
        return []


@dataclass
class ScheduledTrainingRunPlanRequiredCountryRule:
    message: str

    def check(self, item: ScheduledTrainingRunPlan) -> list[str]:
        if item.country.strip() == "":
            return [self.message]
        return []


@dataclass
class ScheduledTrainingRunPlanValidator:
    """Runs every rule of a scheduled training run plan."""

    rules: list[ScheduledTrainingRunPlanRule]

    def validate(self, item: ScheduledTrainingRunPlan) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: ScheduledTrainingRunPlan) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[ScheduledTrainingRunPlan]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_scheduled_training_run_plan_validator() -> ScheduledTrainingRunPlanValidator:
    return ScheduledTrainingRunPlanValidator(
        rules=[ScheduledTrainingRunPlanGraceDaysRangeRule(min=120, max=1000), ScheduledTrainingRunPlanFloorValueRangeRule(min=9.0, max=1632.1), ScheduledTrainingRunPlanRequiredLocaleRule(message="scheduled training run plan needs a value"), ScheduledTrainingRunPlanRequiredCountryRule(message="scheduled training run plan needs an entry")],
    )


class ScheduledTrainingRunPlanStore(Protocol):
    """Keeps scheduled training run plans by code."""

    def find(self, code: str) -> ScheduledTrainingRunPlan | None: ...

    def save(self, item: ScheduledTrainingRunPlan) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[ScheduledTrainingRunPlan]: ...


@dataclass
class MemoryScheduledTrainingRunPlanStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, ScheduledTrainingRunPlan]
    order: list[str]

    def find(self, code: str) -> ScheduledTrainingRunPlan | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: ScheduledTrainingRunPlan) -> None:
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

    def list(self) -> list[ScheduledTrainingRunPlan]:
        out: list[ScheduledTrainingRunPlan] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_scheduled_training_run_plan_store() -> ScheduledTrainingRunPlanStore:
    return MemoryScheduledTrainingRunPlanStore(items={}, order=[])


@dataclass
class CachedScheduledTrainingRunPlanStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryScheduledTrainingRunPlanStore
    entries: dict[str, ScheduledTrainingRunPlan]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> ScheduledTrainingRunPlan | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> ScheduledTrainingRunPlan | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: ScheduledTrainingRunPlan) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[ScheduledTrainingRunPlan]:
        return self.inner.list()


def new_cached_scheduled_training_run_plan_store(
    inner: MemoryScheduledTrainingRunPlanStore,
    ttl: int,
    clock: Clock,
) -> ScheduledTrainingRunPlanStore:
    return CachedScheduledTrainingRunPlanStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class ScheduledTrainingRunPlanQuery:
    """Selects scheduled training run plans. Empty fields match all."""

    locale: str
    min_floor_value: float
    statuses: list[str]
    limit: int

    def matches(self, item: ScheduledTrainingRunPlan) -> bool:
        if self.locale != "" and normalize(item.locale) != normalize(self.locale):
            return False
        if item.floor_value < self.min_floor_value:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[ScheduledTrainingRunPlan]) -> list[ScheduledTrainingRunPlan]:
        matched: list[ScheduledTrainingRunPlan] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_scheduled_training_run_plans(
    store: ScheduledTrainingRunPlanStore,
    query: ScheduledTrainingRunPlanQuery,
) -> list[ScheduledTrainingRunPlan]:
    return query.apply(store.list())


@dataclass
class ScheduledTrainingRunPlanView:
    """How screens and exports show a scheduled training run plan."""

    code_text: str
    name: str
    locale: str
    grace_days: str
    country_text: str
    floor_value_text: str
    summary: str
    status_label: str


def to_scheduled_training_run_plan_view(item: ScheduledTrainingRunPlan) -> ScheduledTrainingRunPlanView:
    return ScheduledTrainingRunPlanView(
        code_text=truncate(item.code, 120),
        name=item.name,
        locale=item.locale,
        grace_days=str(item.grace_days),
        country_text=item.country,
        floor_value_text=format(item.floor_value, ".2f"),
        summary=item.summary,
        status_label=f"{item.status}".upper(),
    )


def to_scheduled_training_run_plan_views(
    items: list[ScheduledTrainingRunPlan],
) -> list[ScheduledTrainingRunPlanView]:
    views: list[ScheduledTrainingRunPlanView] = []
    for item in items:
        views.append(to_scheduled_training_run_plan_view(item))
    return views


def sum_scheduled_training_run_plan_view(view: ScheduledTrainingRunPlanView) -> float:
    parsed_grace_days = int(view.grace_days)
    parsed_floor_value = float(view.floor_value_text)
    return float(parsed_grace_days) + parsed_floor_value


def scheduled_training_run_plan_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 60:
        return 0
    return span // 3600


def normalize_scheduled_training_run_plan_code(code: str) -> str:
    """Puts a scheduled training run plan code in its canonical STRP- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("STRP-"):
        return clean
    return f"STRP-{clean.replace(' ', '-')}"


def merge_scheduled_training_run_plan_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def summarize_deployment_requests_for_plan(items: list[DeploymentRequest]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.weighted_volume()
    return totals


def derive_scheduled_training_run_plans_from_request(
    items: list[DeploymentRequest],
) -> list[ScheduledTrainingRunPlan]:
    out: list[ScheduledTrainingRunPlan] = []
    for item in items:
        derived = new_scheduled_training_run_plan(item.code + "-plan", item.display_label())
        out.append(derived)
    return out


def settle_scheduled_training_run_plan(item: ScheduledTrainingRunPlan) -> str:
    return normalize_deployment_request_code(item.code)

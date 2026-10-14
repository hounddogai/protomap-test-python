"""Feature view plans: the record, its validation rules, stores, views, reports, workflow, policies, and what it
derives from other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.mlops.rollback.mapping.capped_rollback_bundle import capped_rollback_bundle_bucket
from acme_data.domains.mlops.rollback.mapping.rollback_mapping import RollbackMapping
from acme_data.domains.mlops.training_run.tier.training_run_tier import (
    TrainingRunTier,
    normalize_training_run_tier_code,
)
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take
from acme_data.kit.numbers import percent, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class FeatureViewPlanStatus(StrEnum):
    """Where a feature view plan is in its life cycle."""

    PLANNED = "planned"
    SCHEDULED = "scheduled"
    IN_PROGRESS = "in_progress"
    COMPLETED = "completed"
    CANCELLED = "cancelled"


@dataclass
class FeatureViewPlan:
    """One feature view plan, with what the planners need to act on it."""

    code: str
    title: str
    capacity: int
    external_ref: str
    country: str
    version: int
    schema_version: int
    retries: int
    archived: bool
    status: FeatureViewPlanStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case FeatureViewPlanStatus.CANCELLED:
                return True
        return False

    def can_move_to(self, next_: FeatureViewPlanStatus) -> bool:
        match self.status:
            case FeatureViewPlanStatus.PLANNED:
                match next_:
                    case FeatureViewPlanStatus.CANCELLED:
                        return True
                return False
            case FeatureViewPlanStatus.SCHEDULED:
                match next_:
                    case FeatureViewPlanStatus.IN_PROGRESS:
                        return True
                return False
            case FeatureViewPlanStatus.IN_PROGRESS:
                match next_:
                    case FeatureViewPlanStatus.COMPLETED | FeatureViewPlanStatus.CANCELLED:
                        return True
                return False
            case FeatureViewPlanStatus.COMPLETED:
                match next_:
                    case FeatureViewPlanStatus.CANCELLED:
                        return True
                return False
        return False

    def move_to(self, next_: FeatureViewPlanStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"feature view plan {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.version += 1

    def label(self) -> str:
        return f"{self.code} / {self.title}"

    def projected_volume(self) -> float:
        return round(float(self.capacity) * float(self.schema_version), 2)

    def copy(self) -> FeatureViewPlan:
        return FeatureViewPlan(
            code=self.code,
            title=self.title,
            capacity=self.capacity,
            external_ref=self.external_ref,
            country=self.country,
            version=self.version,
            schema_version=self.schema_version,
            retries=self.retries,
            archived=self.archived,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.country)


def new_feature_view_plan(code: str, title: str) -> FeatureViewPlan:
    """Starts a feature view plan in status planned."""
    return FeatureViewPlan(
        code=code,
        title=title,
        capacity=0,
        external_ref="",
        country="",
        version=0,
        schema_version=0,
        retries=0,
        archived=False,
        status=FeatureViewPlanStatus.PLANNED,
    )


class FeatureViewPlanRule(Protocol):
    """A rule a feature view plan must pass. Check returns its problems, or none."""

    def check(self, item: FeatureViewPlan) -> list[str]: ...


@dataclass
class FeatureViewPlanRequiredExternalRefRule:
    message: str

    def check(self, item: FeatureViewPlan) -> list[str]:
        if item.external_ref.strip() == "":
            return [self.message]
        return []


@dataclass
class FeatureViewPlanArchivedGuardRule:
    limit: int

    def check(self, item: FeatureViewPlan) -> list[str]:
        if item.archived and item.capacity > self.limit:
            return [f"capacity {item.capacity} exceeds {self.limit} while archived"]
        return []


@dataclass
class FeatureViewPlanCapacityRangeRule:
    min: int
    max: int

    def check(self, item: FeatureViewPlan) -> list[str]:
        value = item.capacity
        problems: list[str] = []
        if value < self.min:
            problems.append(f"capacity {value} is below {self.min}")
        if value > self.max:
            problems.append(f"capacity {value} is above {self.max}")
        return problems


@dataclass
class FeatureViewPlanTitleLengthRule:
    max_length: int

    def check(self, item: FeatureViewPlan) -> list[str]:
        size = len(item.title)
        if size > self.max_length:
            return [f"title is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class FeatureViewPlanRequiredCountryRule:
    message: str

    def check(self, item: FeatureViewPlan) -> list[str]:
        if item.country.strip() == "":
            return [self.message]
        return []


@dataclass
class FeatureViewPlanValidator:
    """Runs every rule of a feature view plan."""

    rules: list[FeatureViewPlanRule]

    def validate(self, item: FeatureViewPlan) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: FeatureViewPlan) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[FeatureViewPlan]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_feature_view_plan_validator() -> FeatureViewPlanValidator:
    return FeatureViewPlanValidator(
        rules=[FeatureViewPlanRequiredExternalRefRule(message="feature view plan needs this field"), FeatureViewPlanArchivedGuardRule(limit=80), FeatureViewPlanCapacityRangeRule(min=80, max=1000), FeatureViewPlanTitleLengthRule(max_length=64), FeatureViewPlanRequiredCountryRule(message="feature view plan needs an entry")],
    )


class FeatureViewPlanStore(Protocol):
    """Keeps feature view plans by code."""

    def find(self, code: str) -> FeatureViewPlan | None: ...

    def save(self, item: FeatureViewPlan) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[FeatureViewPlan]: ...


@dataclass
class MemoryFeatureViewPlanStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, FeatureViewPlan]
    order: list[str]

    def find(self, code: str) -> FeatureViewPlan | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: FeatureViewPlan) -> None:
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

    def list(self) -> list[FeatureViewPlan]:
        out: list[FeatureViewPlan] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_feature_view_plan_store() -> FeatureViewPlanStore:
    return MemoryFeatureViewPlanStore(items={}, order=[])


@dataclass
class CachedFeatureViewPlanStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryFeatureViewPlanStore
    entries: dict[str, FeatureViewPlan]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> FeatureViewPlan | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> FeatureViewPlan | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: FeatureViewPlan) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[FeatureViewPlan]:
        return self.inner.list()


def new_cached_feature_view_plan_store(
    inner: MemoryFeatureViewPlanStore,
    ttl: int,
    clock: Clock,
) -> FeatureViewPlanStore:
    return CachedFeatureViewPlanStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class FeatureViewPlanQuery:
    """Selects feature view plans. Empty fields match all."""

    country: str
    min_retries: int
    statuses: list[str]
    limit: int

    def matches(self, item: FeatureViewPlan) -> bool:
        if self.country != "" and normalize(item.country) != normalize(self.country):
            return False
        if item.retries < self.min_retries:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[FeatureViewPlan]) -> list[FeatureViewPlan]:
        matched: list[FeatureViewPlan] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_feature_view_plans(store: FeatureViewPlanStore, query: FeatureViewPlanQuery) -> list[FeatureViewPlan]:
    return query.apply(store.list())


@dataclass
class FeatureViewPlanView:
    """How screens and exports show a feature view plan."""

    code: str
    title_text: str
    capacity: str
    external_ref_text: str
    country_text: str
    version_text: str
    schema_version: str
    retries_text: str
    archived_text: str
    status_label: str


def to_feature_view_plan_view(item: FeatureViewPlan) -> FeatureViewPlanView:
    return FeatureViewPlanView(
        code=item.code,
        title_text=item.title,
        capacity=str(item.capacity),
        external_ref_text=item.external_ref,
        country_text=item.country,
        version_text=str(item.version),
        schema_version=str(item.schema_version),
        retries_text=str(item.retries),
        archived_text=f"{item.archived}",
        status_label=f"{item.status}".upper(),
    )


def to_feature_view_plan_views(items: list[FeatureViewPlan]) -> list[FeatureViewPlanView]:
    views: list[FeatureViewPlanView] = []
    for item in items:
        views.append(to_feature_view_plan_view(item))
    return views


def sum_feature_view_plan_view(view: FeatureViewPlanView) -> float:
    parsed_capacity = int(view.capacity)
    parsed_version = int(view.version_text)
    parsed_schema_version = int(view.schema_version)
    return float(parsed_capacity) + float(parsed_version) + float(parsed_schema_version)


@dataclass
class FeatureViewPlanReport:
    """Totals of feature view plans by country."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["country", "count", "total", "share"])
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


def build_feature_view_plan_report(title: str, items: list[FeatureViewPlan], clock: Clock) -> FeatureViewPlanReport:
    groups: dict[str, list[FeatureViewPlan]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[FeatureViewPlan] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.projected_volume()), 2)
        counts[key] = len(members)
    return FeatureViewPlanReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class FeatureViewPlanWorkflow:
    """Moves feature view plans through their life cycle and keeps a journal of what it did."""

    store: FeatureViewPlanStore
    validator: FeatureViewPlanValidator
    clock: Clock
    journal: list[str]

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def advance(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"feature view plan {code} not found")
        self.validator.require_valid(item)
        item.move_to(FeatureViewPlanStatus.SCHEDULED)
        self.store.save(item)
        self._note(f"{code} is scheduled")

    def close(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"feature view plan {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(FeatureViewPlanStatus.CANCELLED)
        self.store.save(item)
        self._note(f"{code} is cancelled: {reason}")

    def sweep(self, cutoff: int) -> int:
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


def new_feature_view_plan_workflow(store: FeatureViewPlanStore, clock: Clock) -> FeatureViewPlanWorkflow:
    return FeatureViewPlanWorkflow(
        store=store,
        validator=default_feature_view_plan_validator(),
        clock=clock,
        journal=[],
    )


def probe_feature_view_plan() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("feature-view-plan")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 4)
    except ValueError:
        return -1
    calls += used
    return calls


def classify_feature_view_plan(score: float) -> str:
    """Names the band a feature view plan score falls in."""
    if score < 6.3:
        return "low"
    if score < 8.2:
        return "medium"
    if score < 26.7:
        return "critical"
    return "minimal"


def feature_view_plan_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 8754.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 8754.0:
            break
        spent += amount
        accepted += 1
    return accepted


def feature_view_plan_bucket(value: float) -> str:
    lower = round_to(value - 2.5, 5.0)
    return f"{lower}-{lower + 5.0}"


def summarize_training_run_tiers_for_plan(items: list[TrainingRunTier]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.effective_total()
    return totals


def derive_feature_view_plans_from_tier(items: list[TrainingRunTier]) -> list[FeatureViewPlan]:
    out: list[FeatureViewPlan] = []
    for item in items:
        derived = new_feature_view_plan(item.code + "-plan", item.label())
        out.append(derived)
    return out


def split_feature_view_plan(item: FeatureViewPlan) -> str:
    return normalize_training_run_tier_code(item.code)


def summarize_rollback_mappings_for_plan(items: list[RollbackMapping]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.adjusted_volume()
    return totals


def derive_feature_view_plans_from_mapping(items: list[RollbackMapping]) -> list[FeatureViewPlan]:
    out: list[FeatureViewPlan] = []
    for item in items:
        derived = new_feature_view_plan(item.code + "-draft", item.display_label())
        out.append(derived)
    return out


def project_feature_view_plan(item: FeatureViewPlan) -> str:
    return capped_rollback_bundle_bucket(item.projected_volume())

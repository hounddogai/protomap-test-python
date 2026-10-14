"""Deployment plans: the record, its validation rules, stores, calculation, views, reports, workflow, policies, and
what it derives from other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.mlops.shadow.shadow_estimate.shadow_checkpoint import ShadowCheckpoint
from acme_data.domains.mlops.shadow.shadow_estimate.strict_shadow_bundle import normalize_strict_shadow_bundle_code
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take, unique_strings
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import percent
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class DeploymentPlanStatus(StrEnum):
    """Where a deployment plan is in its life cycle."""

    PLANNED = "planned"
    SCHEDULED = "scheduled"
    IN_PROGRESS = "in_progress"
    COMPLETED = "completed"
    CANCELLED = "cancelled"


@dataclass
class DeploymentPlan:
    """One deployment plan, with what the planners need to act on it."""

    code: str
    name: str
    cost: float
    schema_version: int
    revision: int
    capacity: int
    retries: int
    channel: str
    partition: str
    budget: float
    status: DeploymentPlanStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case DeploymentPlanStatus.CANCELLED:
                return True
        return False

    def can_move_to(self, next_: DeploymentPlanStatus) -> bool:
        match self.status:
            case DeploymentPlanStatus.PLANNED:
                match next_:
                    case DeploymentPlanStatus.IN_PROGRESS | DeploymentPlanStatus.CANCELLED:
                        return True
                return False
            case DeploymentPlanStatus.SCHEDULED:
                return next_ == DeploymentPlanStatus.COMPLETED
            case DeploymentPlanStatus.IN_PROGRESS:
                return next_ == DeploymentPlanStatus.CANCELLED
            case DeploymentPlanStatus.COMPLETED:
                return next_ == DeploymentPlanStatus.CANCELLED
        return False

    def move_to(self, next_: DeploymentPlanStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"deployment plan {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.schema_version += 1

    def label(self) -> str:
        return f"{self.code} ({self.name})"

    def net_value(self) -> float:
        return round(float(self.schema_version) - float(self.retries), 2)

    def copy(self) -> DeploymentPlan:
        return DeploymentPlan(
            code=self.code,
            name=self.name,
            cost=self.cost,
            schema_version=self.schema_version,
            revision=self.revision,
            capacity=self.capacity,
            retries=self.retries,
            channel=self.channel,
            partition=self.partition,
            budget=self.budget,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.channel)


def new_deployment_plan(code: str, name: str) -> DeploymentPlan:
    """Starts a deployment plan in status planned."""
    return DeploymentPlan(
        code=code,
        name=name,
        cost=0.0,
        schema_version=0,
        revision=0,
        capacity=0,
        retries=0,
        channel="",
        partition="",
        budget=0.0,
        status=DeploymentPlanStatus.PLANNED,
    )


class DeploymentPlanRule(Protocol):
    """A rule a deployment plan must pass. Check returns its problems, or none."""

    def check(self, item: DeploymentPlan) -> list[str]: ...


@dataclass
class DeploymentPlanChannelLengthRule:
    max_length: int

    def check(self, item: DeploymentPlan) -> list[str]:
        size = len(item.channel)
        if size > self.max_length:
            return [f"channel is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class DeploymentPlanRequiredCodeRule:
    message: str

    def check(self, item: DeploymentPlan) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class DeploymentPlanNameLengthRule:
    max_length: int

    def check(self, item: DeploymentPlan) -> list[str]:
        size = len(item.name)
        if size > self.max_length:
            return [f"name is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class DeploymentPlanValidator:
    """Runs every rule of a deployment plan."""

    rules: list[DeploymentPlanRule]

    def validate(self, item: DeploymentPlan) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: DeploymentPlan) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[DeploymentPlan]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_deployment_plan_validator() -> DeploymentPlanValidator:
    return DeploymentPlanValidator(
        rules=[DeploymentPlanChannelLengthRule(max_length=86400), DeploymentPlanRequiredCodeRule(message="deployment plan needs a value"), DeploymentPlanNameLengthRule(max_length=86400)],
    )


class DeploymentPlanStore(Protocol):
    """Keeps deployment plans by code."""

    def find(self, code: str) -> DeploymentPlan | None: ...

    def save(self, item: DeploymentPlan) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[DeploymentPlan]: ...


@dataclass
class MemoryDeploymentPlanStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, DeploymentPlan]
    order: list[str]

    def find(self, code: str) -> DeploymentPlan | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: DeploymentPlan) -> None:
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

    def list(self) -> list[DeploymentPlan]:
        out: list[DeploymentPlan] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_deployment_plan_store() -> DeploymentPlanStore:
    return MemoryDeploymentPlanStore(items={}, order=[])


@dataclass
class CachedDeploymentPlanStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryDeploymentPlanStore
    entries: dict[str, DeploymentPlan]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> DeploymentPlan | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> DeploymentPlan | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: DeploymentPlan) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[DeploymentPlan]:
        return self.inner.list()


def new_cached_deployment_plan_store(
    inner: MemoryDeploymentPlanStore,
    ttl: int,
    clock: Clock,
) -> DeploymentPlanStore:
    return CachedDeploymentPlanStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class DeploymentPlanQuery:
    """Selects deployment plans. Empty fields match all."""

    channel: str
    min_capacity: int
    statuses: list[str]
    limit: int

    def matches(self, item: DeploymentPlan) -> bool:
        if self.channel != "" and normalize(item.channel) != normalize(self.channel):
            return False
        if item.capacity < self.min_capacity:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[DeploymentPlan]) -> list[DeploymentPlan]:
        matched: list[DeploymentPlan] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_deployment_plans(store: DeploymentPlanStore, query: DeploymentPlanQuery) -> list[DeploymentPlan]:
    return query.apply(store.list())


class DeploymentPlanModifier(Protocol):
    """One step of the deployment plan calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: DeploymentPlan, value: float) -> float: ...


@dataclass
class CapDeploymentPlanAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: DeploymentPlan, value: float) -> float:
        return min(value, self.cap)


@dataclass
class ChannelDeploymentPlanAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by channel"

    def adjust(self, item: DeploymentPlan, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class DeploymentPlanSchemaVersionOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus schema version times {self.weight}"

    def adjust(self, item: DeploymentPlan, value: float) -> float:
        return value + float(item.schema_version) * self.weight


@dataclass
class FlaggedDeploymentPlanAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: DeploymentPlan, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class DeploymentPlanEngine:
    """Runs the deployment plan steps in order and keeps a trace of each."""

    steps: list[DeploymentPlanModifier]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: DeploymentPlan) -> float:
        current = item.net_value()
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

    def evaluate_all(self, items: list[DeploymentPlan]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_deployment_plan_engine(flags: Registry) -> DeploymentPlanEngine:
    return DeploymentPlanEngine(
        steps=[CapDeploymentPlanAdjuster(cap=1127.0), ChannelDeploymentPlanAdjuster(factors={"online": 0.79, "south": 1.3}), DeploymentPlanSchemaVersionOffsetAdjuster(weight=0.27), FlaggedDeploymentPlanAdjuster(flags=flags, flag="deployment-plan-weighted", percent=-1.9)],
        trace=[],
        floor=2.8,
        ceiling=41022.4,
    )


@dataclass
class DeploymentPlanView:
    """How screens and exports show a deployment plan."""

    code: str
    name: str
    cost: str
    schema_version_text: str
    revision: str
    capacity_text: str
    retries_text: str
    channel: str
    partition: str
    budget: str
    status_label: str


def to_deployment_plan_view(item: DeploymentPlan) -> DeploymentPlanView:
    return DeploymentPlanView(
        code=item.code,
        name=item.name,
        cost=format(item.cost, ".2f"),
        schema_version_text=str(item.schema_version),
        revision=str(item.revision),
        capacity_text=str(item.capacity),
        retries_text=str(item.retries),
        channel=item.channel,
        partition=item.partition,
        budget=format(item.budget, ".2f"),
        status_label=f"{item.status}".upper(),
    )


def to_deployment_plan_views(items: list[DeploymentPlan]) -> list[DeploymentPlanView]:
    views: list[DeploymentPlanView] = []
    for item in items:
        views.append(to_deployment_plan_view(item))
    return views


def sum_deployment_plan_view(view: DeploymentPlanView) -> float:
    parsed_cost = float(view.cost)
    parsed_schema_version = int(view.schema_version_text)
    parsed_revision = int(view.revision)
    return parsed_cost + float(parsed_schema_version) + float(parsed_revision)


@dataclass
class DeploymentPlanReport:
    """Totals of deployment plans by channel."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["channel", "count", "total", "share"])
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


def build_deployment_plan_report(title: str, items: list[DeploymentPlan], clock: Clock) -> DeploymentPlanReport:
    groups: dict[str, list[DeploymentPlan]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[DeploymentPlan] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.net_value()), 2)
        counts[key] = len(members)
    return DeploymentPlanReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class DeploymentPlanWorkflow:
    """Moves deployment plans through their life cycle and keeps a journal of what it did."""

    store: DeploymentPlanStore
    validator: DeploymentPlanValidator
    clock: Clock
    journal: list[str]
    engine: DeploymentPlanEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def open(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"deployment plan {code} not found")
        self.validator.require_valid(item)
        item.move_to(DeploymentPlanStatus.SCHEDULED)
        self.store.save(item)
        self._note(f"{code} is scheduled")

    def finish(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"deployment plan {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(DeploymentPlanStatus.CANCELLED)
        self.store.save(item)
        self._note(f"{code} is cancelled: {reason}")

    def evaluate(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"deployment plan {code} not found")
        result = self.engine.evaluate(item)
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


def new_deployment_plan_workflow(
    store: DeploymentPlanStore,
    clock: Clock,
    flags: Registry,
) -> DeploymentPlanWorkflow:
    return DeploymentPlanWorkflow(
        store=store,
        validator=default_deployment_plan_validator(),
        clock=clock,
        journal=[],
        engine=default_deployment_plan_engine(flags),
    )


def merge_deployment_plan_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def deployment_plan_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 77132.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 77132.0:
            break
        spent += amount
        accepted += 1
    return accepted


def summarize_shadow_checkpoints_for_plan(items: list[ShadowCheckpoint]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.projected_value()
    return totals


def derive_deployment_plans_from_checkpoint(items: list[ShadowCheckpoint]) -> list[DeploymentPlan]:
    out: list[DeploymentPlan] = []
    for item in items:
        derived = new_deployment_plan(item.code + "-copy", item.label())
        out.append(derived)
    return out


def normalize_deployment_plan(item: DeploymentPlan) -> str:
    return normalize_strict_shadow_bundle_code(item.code)

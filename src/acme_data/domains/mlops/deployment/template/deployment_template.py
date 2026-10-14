"""Deployment templates: the record, its validation rules, stores, calculation, views, reports, workflow, and policies.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take
from acme_data.kit.numbers import clamp, clamp_float, percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class DeploymentTemplateStatus(StrEnum):
    """Where a deployment template is in its life cycle."""

    PLANNED = "planned"
    SCHEDULED = "scheduled"
    IN_PROGRESS = "in_progress"
    COMPLETED = "completed"
    CANCELLED = "cancelled"


@dataclass
class DeploymentTemplate:
    """A deployment template. Its code is unique within a tenant."""

    code: str
    label: str
    job_id: str
    dataset_id: str
    schema_version: int
    ends_at: int
    weight: float
    floor_value: float
    maximum: float
    model_id: str
    channel: str
    status: DeploymentTemplateStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case DeploymentTemplateStatus.CANCELLED:
                return True
        return False

    def can_move_to(self, next_: DeploymentTemplateStatus) -> bool:
        match self.status:
            case DeploymentTemplateStatus.PLANNED:
                return next_ == DeploymentTemplateStatus.IN_PROGRESS or next_ == DeploymentTemplateStatus.CANCELLED
            case DeploymentTemplateStatus.SCHEDULED:
                return next_ == DeploymentTemplateStatus.COMPLETED or next_ == DeploymentTemplateStatus.CANCELLED
            case DeploymentTemplateStatus.IN_PROGRESS:
                match next_:
                    case DeploymentTemplateStatus.COMPLETED:
                        return True
                return False
            case DeploymentTemplateStatus.COMPLETED:
                match next_:
                    case DeploymentTemplateStatus.CANCELLED:
                        return True
                return False
        return False

    def move_to(self, next_: DeploymentTemplateStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"deployment template {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.ends_at = int(time.time())
        self.schema_version += 1

    def display_label(self) -> str:
        return f"{'deployment template'} {self.code}"

    def effective_volume(self) -> float:
        return round(float(self.ends_at) * self.weight, 2)

    def copy(self) -> DeploymentTemplate:
        return DeploymentTemplate(
            code=self.code,
            label=self.label,
            job_id=self.job_id,
            dataset_id=self.dataset_id,
            schema_version=self.schema_version,
            ends_at=self.ends_at,
            weight=self.weight,
            floor_value=self.floor_value,
            maximum=self.maximum,
            model_id=self.model_id,
            channel=self.channel,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.channel)


def new_deployment_template(code: str, label: str) -> DeploymentTemplate:
    """Starts a deployment template in status planned."""
    return DeploymentTemplate(
        code=code,
        label=label,
        job_id="",
        dataset_id="",
        schema_version=0,
        ends_at=0,
        weight=0.0,
        floor_value=0.0,
        maximum=0.0,
        model_id="",
        channel="",
        status=DeploymentTemplateStatus.PLANNED,
    )


class DeploymentTemplateRule(Protocol):
    """A rule a deployment template must pass. Check returns its problems, or none."""

    def check(self, item: DeploymentTemplate) -> list[str]: ...


@dataclass
class DeploymentTemplateFloorValueRangeRule:
    min: float
    max: float

    def check(self, item: DeploymentTemplate) -> list[str]:
        value = item.floor_value
        problems: list[str] = []
        if value < self.min:
            problems.append(f"floor value {value} is below {self.min}")
        if value > self.max:
            problems.append(f"floor value {value} is above {self.max}")
        return problems


@dataclass
class DeploymentTemplateJobIdLengthRule:
    max_length: int

    def check(self, item: DeploymentTemplate) -> list[str]:
        size = len(item.job_id)
        if size > self.max_length:
            return [f"job id is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class DeploymentTemplateRequiredJobIdRule:
    message: str

    def check(self, item: DeploymentTemplate) -> list[str]:
        if item.job_id.strip() == "":
            return [self.message]
        return []


@dataclass
class DeploymentTemplateRequiredCodeRule:
    message: str

    def check(self, item: DeploymentTemplate) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class DeploymentTemplateSchemaVersionRangeRule:
    min: int
    max: int

    def check(self, item: DeploymentTemplate) -> list[str]:
        value = item.schema_version
        problems: list[str] = []
        if value < self.min:
            problems.append(f"schema version {value} is below {self.min}")
        if value > self.max:
            problems.append(f"schema version {value} is above {self.max}")
        return problems


@dataclass
class DeploymentTemplateValidator:
    """Runs every rule of a deployment template."""

    rules: list[DeploymentTemplateRule]

    def validate(self, item: DeploymentTemplate) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: DeploymentTemplate) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[DeploymentTemplate]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_deployment_template_validator() -> DeploymentTemplateValidator:
    return DeploymentTemplateValidator(
        rules=[DeploymentTemplateFloorValueRangeRule(min=3.8, max=2051.3), DeploymentTemplateJobIdLengthRule(max_length=120), DeploymentTemplateRequiredJobIdRule(message="deployment template needs an entry"), DeploymentTemplateRequiredCodeRule(message="deployment template needs a value"), DeploymentTemplateSchemaVersionRangeRule(min=64, max=1000)],
    )


class DeploymentTemplateStore(Protocol):
    """Keeps deployment templates by code."""

    def find(self, code: str) -> DeploymentTemplate | None: ...

    def save(self, item: DeploymentTemplate) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[DeploymentTemplate]: ...


@dataclass
class MemoryDeploymentTemplateStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, DeploymentTemplate]
    order: list[str]

    def find(self, code: str) -> DeploymentTemplate | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: DeploymentTemplate) -> None:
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

    def list(self) -> list[DeploymentTemplate]:
        out: list[DeploymentTemplate] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_deployment_template_store() -> DeploymentTemplateStore:
    return MemoryDeploymentTemplateStore(items={}, order=[])


@dataclass
class CachedDeploymentTemplateStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryDeploymentTemplateStore
    entries: dict[str, DeploymentTemplate]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> DeploymentTemplate | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> DeploymentTemplate | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: DeploymentTemplate) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[DeploymentTemplate]:
        return self.inner.list()


def new_cached_deployment_template_store(
    inner: MemoryDeploymentTemplateStore,
    ttl: int,
    clock: Clock,
) -> DeploymentTemplateStore:
    return CachedDeploymentTemplateStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class DeploymentTemplateQuery:
    """Selects deployment templates. Empty fields match all."""

    channel: str
    min_ends_at: int
    statuses: list[str]
    limit: int

    def matches(self, item: DeploymentTemplate) -> bool:
        if self.channel != "" and normalize(item.channel) != normalize(self.channel):
            return False
        if item.ends_at < self.min_ends_at:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[DeploymentTemplate]) -> list[DeploymentTemplate]:
        matched: list[DeploymentTemplate] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_deployment_templates(
    store: DeploymentTemplateStore,
    query: DeploymentTemplateQuery,
) -> list[DeploymentTemplate]:
    return query.apply(store.list())


class DeploymentTemplateStep(Protocol):
    """One step of the deployment template calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: DeploymentTemplate, value: float) -> float: ...


@dataclass
class PercentDeploymentTemplateAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: DeploymentTemplate, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class CapDeploymentTemplateAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: DeploymentTemplate, value: float) -> float:
        return min(value, self.cap)


@dataclass
class RoundingDeploymentTemplateAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: DeploymentTemplate, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class DeploymentTemplateEngine:
    """Runs the deployment template steps in order and keeps a trace of each."""

    steps: list[DeploymentTemplateStep]
    trace: list[str]
    floor: float
    ceiling: float

    def compute(self, item: DeploymentTemplate) -> float:
        current = item.effective_volume()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[DeploymentTemplate]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.compute(item)
        return results


def default_deployment_template_engine() -> DeploymentTemplateEngine:
    return DeploymentTemplateEngine(
        steps=[PercentDeploymentTemplateAdjuster(percent=13.2), CapDeploymentTemplateAdjuster(cap=42901.0), RoundingDeploymentTemplateAdjuster(step=0.25)],
        trace=[],
        floor=3.4,
        ceiling=73457.7,
    )


@dataclass
class DeploymentTemplateView:
    """How screens and exports show a deployment template."""

    code: str
    label: str
    job_id: str
    dataset_id: str
    schema_version: str
    ends_at: str
    weight: str
    floor_value: str
    maximum_text: str
    model_id_text: str
    channel_text: str
    status_label: str


def to_deployment_template_view(item: DeploymentTemplate) -> DeploymentTemplateView:
    return DeploymentTemplateView(
        code=item.code,
        label=item.label,
        job_id=item.job_id,
        dataset_id=item.dataset_id,
        schema_version=str(item.schema_version),
        ends_at=str(item.ends_at),
        weight=format(item.weight, ".2f"),
        floor_value=format(item.floor_value, ".2f"),
        maximum_text=format(item.maximum, ".2f"),
        model_id_text=item.model_id,
        channel_text=item.channel,
        status_label=f"{item.status}".upper(),
    )


def to_deployment_template_views(items: list[DeploymentTemplate]) -> list[DeploymentTemplateView]:
    views: list[DeploymentTemplateView] = []
    for item in items:
        views.append(to_deployment_template_view(item))
    return views


def sum_deployment_template_view(view: DeploymentTemplateView) -> float:
    parsed_schema_version = int(view.schema_version)
    parsed_ends_at = int(view.ends_at)
    parsed_weight = float(view.weight)
    return float(parsed_schema_version) + float(parsed_ends_at) + parsed_weight


@dataclass
class DeploymentTemplateReport:
    """Totals of deployment templates by channel."""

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


def build_deployment_template_report(
    title: str,
    items: list[DeploymentTemplate],
    clock: Clock,
) -> DeploymentTemplateReport:
    groups: dict[str, list[DeploymentTemplate]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[DeploymentTemplate] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.effective_volume()), 2)
        counts[key] = len(members)
    return DeploymentTemplateReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class DeploymentTemplateDesk:
    """Moves deployment templates through their life cycle and keeps a journal of what it did."""

    store: DeploymentTemplateStore
    validator: DeploymentTemplateValidator
    clock: Clock
    journal: list[str]
    engine: DeploymentTemplateEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def advance(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"deployment template {code} not found")
        self.validator.require_valid(item)
        item.move_to(DeploymentTemplateStatus.SCHEDULED)
        self.store.save(item)
        self._note(f"{code} is scheduled")

    def retire(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"deployment template {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(DeploymentTemplateStatus.CANCELLED)
        self.store.save(item)
        self._note(f"{code} is cancelled: {reason}")

    def score(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"deployment template {code} not found")
        result = self.engine.compute(item)
        self._note(f"{code} evaluated at {result}")
        return result

    def sweep(self, cutoff: int) -> int:
        changed = 0
        for item in self.store.list():
            if item.is_terminal():
                continue
            if item.ends_at > cutoff:
                continue
            problems = self.validator.validate(item)
            if len(problems) == 0:
                continue
            self._note(f"{item.code} needs attention: {', '.join(problems)}")
            changed += 1
        return changed


def new_deployment_template_desk(store: DeploymentTemplateStore, clock: Clock) -> DeploymentTemplateDesk:
    return DeploymentTemplateDesk(
        store=store,
        validator=default_deployment_template_validator(),
        clock=clock,
        journal=[],
        engine=default_deployment_template_engine(),
    )


def normalize_deployment_template_code(code: str) -> str:
    """Puts a deployment template code in its canonical DT- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("DT-"):
        return clean
    return f"DT-{clean.replace(' ', '-')}"


def deployment_template_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 5)) * 2.44
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def deployment_template_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 28663.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 28663.0:
            break
        spent += amount
        accepted += 1
    return accepted


def deployment_template_bucket(value: float) -> str:
    lower = round_to(value - 5.0, 10.0)
    return f"{lower}-{lower + 10.0}"

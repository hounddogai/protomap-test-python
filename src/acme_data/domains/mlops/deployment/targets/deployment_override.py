"""Deployment overrides: the record, its validation rules, stores, calculation, views, workflow, policies, and what it
derives from other records.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.mlops.rollback.reservation.rollback_milestone import classify_rollback_milestone
from acme_data.domains.mlops.rollback.reservation.rollback_schedule import RollbackSchedule
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.numbers import clamp_float, round_to
from acme_data.kit.text import normalize, truncate


class DeploymentOverrideStatus(StrEnum):
    """Where a deployment override is in its life cycle."""

    PLANNED = "planned"
    SCHEDULED = "scheduled"
    IN_PROGRESS = "in_progress"
    COMPLETED = "completed"
    CANCELLED = "cancelled"


@dataclass
class DeploymentOverride:
    """A deployment override as the deployment team keeps it."""

    code: str
    name: str
    limit: int
    expires_at: int
    ceiling: float
    status: DeploymentOverrideStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case DeploymentOverrideStatus.CANCELLED:
                return True
        return False

    def can_move_to(self, next_: DeploymentOverrideStatus) -> bool:
        match self.status:
            case DeploymentOverrideStatus.PLANNED:
                return next_ == DeploymentOverrideStatus.SCHEDULED or next_ == DeploymentOverrideStatus.COMPLETED
            case DeploymentOverrideStatus.SCHEDULED:
                match next_:
                    case DeploymentOverrideStatus.IN_PROGRESS:
                        return True
                return False
            case DeploymentOverrideStatus.IN_PROGRESS:
                return next_ == DeploymentOverrideStatus.COMPLETED
            case DeploymentOverrideStatus.COMPLETED:
                return next_ == DeploymentOverrideStatus.CANCELLED
        return False

    def move_to(self, next_: DeploymentOverrideStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"deployment override {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.expires_at = int(time.time())

    def label(self) -> str:
        return f"{'deployment override'} {self.code}"

    def adjusted_exposure(self) -> float:
        return round(float(self.expires_at) + float(self.limit), 2)

    def copy(self) -> DeploymentOverride:
        return DeploymentOverride(
            code=self.code,
            name=self.name,
            limit=self.limit,
            expires_at=self.expires_at,
            ceiling=self.ceiling,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.name)


def new_deployment_override(code: str, name: str) -> DeploymentOverride:
    """Starts a deployment override in status planned."""
    return DeploymentOverride(
        code=code,
        name=name,
        limit=0,
        expires_at=0,
        ceiling=0.0,
        status=DeploymentOverrideStatus.PLANNED,
    )


class DeploymentOverrideRule(Protocol):
    """A rule a deployment override must pass. Check returns its problems, or none."""

    def check(self, item: DeploymentOverride) -> list[str]: ...


@dataclass
class DeploymentOverrideRequiredNameRule:
    message: str

    def check(self, item: DeploymentOverride) -> list[str]:
        if item.name.strip() == "":
            return [self.message]
        return []


@dataclass
class DeploymentOverrideAllowedCodeRule:
    allowed: list[str]

    def check(self, item: DeploymentOverride) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.code) in self.allowed:
            return [f"code {item.code} is too long"]
        return []


@dataclass
class DeploymentOverrideCodeLengthRule:
    max_length: int

    def check(self, item: DeploymentOverride) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class DeploymentOverrideCodePrefixRule:
    prefix: str

    def check(self, item: DeploymentOverride) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class DeploymentOverrideLimitRangeRule:
    min: int
    max: int

    def check(self, item: DeploymentOverride) -> list[str]:
        value = item.limit
        problems: list[str] = []
        if value < self.min:
            problems.append(f"limit {value} is below {self.min}")
        if value > self.max:
            problems.append(f"limit {value} is above {self.max}")
        return problems


@dataclass
class DeploymentOverrideRequiredCodeRule:
    message: str

    def check(self, item: DeploymentOverride) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class DeploymentOverrideValidator:
    """Runs every rule of a deployment override."""

    rules: list[DeploymentOverrideRule]

    def validate(self, item: DeploymentOverride) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: DeploymentOverride) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[DeploymentOverride]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_deployment_override_validator() -> DeploymentOverrideValidator:
    return DeploymentOverrideValidator(
        rules=[DeploymentOverrideRequiredNameRule(message="deployment override needs this field"), DeploymentOverrideAllowedCodeRule(allowed=[]), DeploymentOverrideCodeLengthRule(max_length=3600), DeploymentOverrideCodePrefixRule(prefix="ACM"), DeploymentOverrideLimitRangeRule(min=255, max=86400), DeploymentOverrideRequiredCodeRule(message="deployment override needs an entry")],
    )


class DeploymentOverrideStore(Protocol):
    """Keeps deployment overrides by code."""

    def find(self, code: str) -> DeploymentOverride | None: ...

    def save(self, item: DeploymentOverride) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[DeploymentOverride]: ...


@dataclass
class MemoryDeploymentOverrideStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, DeploymentOverride]
    order: list[str]

    def find(self, code: str) -> DeploymentOverride | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: DeploymentOverride) -> None:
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

    def list(self) -> list[DeploymentOverride]:
        out: list[DeploymentOverride] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_deployment_override_store() -> DeploymentOverrideStore:
    return MemoryDeploymentOverrideStore(items={}, order=[])


@dataclass
class CachedDeploymentOverrideStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryDeploymentOverrideStore
    entries: dict[str, DeploymentOverride]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> DeploymentOverride | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> DeploymentOverride | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: DeploymentOverride) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[DeploymentOverride]:
        return self.inner.list()


def new_cached_deployment_override_store(
    inner: MemoryDeploymentOverrideStore,
    ttl: int,
    clock: Clock,
) -> DeploymentOverrideStore:
    return CachedDeploymentOverrideStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class DeploymentOverrideQuery:
    """Selects deployment overrides. Empty fields match all."""

    name: str
    min_ceiling: float
    statuses: list[str]
    limit: int

    def matches(self, item: DeploymentOverride) -> bool:
        if self.name != "" and normalize(item.name) != normalize(self.name):
            return False
        if item.ceiling < self.min_ceiling:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[DeploymentOverride]) -> list[DeploymentOverride]:
        matched: list[DeploymentOverride] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_deployment_overrides(
    store: DeploymentOverrideStore,
    query: DeploymentOverrideQuery,
) -> list[DeploymentOverride]:
    return query.apply(store.list())


class DeploymentOverrideModifier(Protocol):
    """One step of the deployment override calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: DeploymentOverride, value: float) -> float: ...


@dataclass
class DeploymentOverrideExpiresAtOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus expires at times {self.weight}"

    def adjust(self, item: DeploymentOverride, value: float) -> float:
        return value + float(item.expires_at) * self.weight


@dataclass
class NameDeploymentOverrideAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by name"

    def adjust(self, item: DeploymentOverride, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class PercentDeploymentOverrideAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: DeploymentOverride, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class RoundingDeploymentOverrideAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: DeploymentOverride, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class CapDeploymentOverrideAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: DeploymentOverride, value: float) -> float:
        return min(value, self.cap)


@dataclass
class DeploymentOverrideEngine:
    """Runs the deployment override steps in order and keeps a trace of each."""

    steps: list[DeploymentOverrideModifier]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: DeploymentOverride) -> float:
        current = item.adjusted_exposure()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[DeploymentOverride]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_deployment_override_engine() -> DeploymentOverrideEngine:
    return DeploymentOverrideEngine(
        steps=[DeploymentOverrideExpiresAtOffsetAdjuster(weight=0.45), NameDeploymentOverrideAdjuster(factors={"retail": 1.18, "east": 0.99}), PercentDeploymentOverrideAdjuster(percent=20.7), RoundingDeploymentOverrideAdjuster(step=0.05), CapDeploymentOverrideAdjuster(cap=35626.0)],
        trace=[],
        floor=1.5,
        ceiling=61499.3,
    )


@dataclass
class DeploymentOverrideView:
    """How screens and exports show a deployment override."""

    code_text: str
    name: str
    limit: str
    expires_at_text: str
    ceiling: str
    status_label: str


def to_deployment_override_view(item: DeploymentOverride) -> DeploymentOverrideView:
    return DeploymentOverrideView(
        code_text=item.code,
        name=truncate(item.name, 80),
        limit=str(item.limit),
        expires_at_text=str(item.expires_at),
        ceiling=format(item.ceiling, ".2f"),
        status_label=f"{item.status}".upper(),
    )


def to_deployment_override_views(items: list[DeploymentOverride]) -> list[DeploymentOverrideView]:
    views: list[DeploymentOverrideView] = []
    for item in items:
        views.append(to_deployment_override_view(item))
    return views


def sum_deployment_override_view(view: DeploymentOverrideView) -> float:
    parsed_limit = int(view.limit)
    parsed_expires_at = int(view.expires_at_text)
    parsed_ceiling = float(view.ceiling)
    return float(parsed_limit) + float(parsed_expires_at) + parsed_ceiling


@dataclass
class DeploymentOverrideWorkflow:
    """Moves deployment overrides through their life cycle and keeps a journal of what it did."""

    store: DeploymentOverrideStore
    validator: DeploymentOverrideValidator
    clock: Clock
    journal: list[str]
    engine: DeploymentOverrideEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def advance(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"deployment override {code} not found")
        self.validator.require_valid(item)
        item.move_to(DeploymentOverrideStatus.SCHEDULED)
        self.store.save(item)
        self._note(f"{code} is scheduled")

    def retire(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"deployment override {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(DeploymentOverrideStatus.CANCELLED)
        self.store.save(item)
        self._note(f"{code} is cancelled: {reason}")

    def evaluate(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"deployment override {code} not found")
        result = self.engine.evaluate(item)
        self._note(f"{code} evaluated at {result}")
        return result

    def scan(self, cutoff: int) -> int:
        changed = 0
        for item in self.store.list():
            if item.is_terminal():
                continue
            if item.expires_at > cutoff:
                continue
            problems = self.validator.validate(item)
            if len(problems) == 0:
                continue
            self._note(f"{item.code} needs attention: {', '.join(problems)}")
            changed += 1
        return changed


def new_deployment_override_workflow(store: DeploymentOverrideStore, clock: Clock) -> DeploymentOverrideWorkflow:
    return DeploymentOverrideWorkflow(
        store=store,
        validator=default_deployment_override_validator(),
        clock=clock,
        journal=[],
        engine=default_deployment_override_engine(),
    )


def classify_deployment_override(score: float) -> str:
    """Names the band a deployment override score falls in."""
    if score < 17.5:
        return "elevated"
    if score < 44.9:
        return "low"
    if score < 57.7:
        return "watch"
    if score < 60.2:
        return "medium"
    return "ok"


def deployment_override_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 44589.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 44589.0:
            break
        spent += amount
        accepted += 1
    return accepted


def summarize_rollback_schedules_for_override(items: list[RollbackSchedule]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.effective_load()
    return totals


def derive_deployment_overrides_from_schedule(items: list[RollbackSchedule]) -> list[DeploymentOverride]:
    out: list[DeploymentOverride] = []
    for item in items:
        derived = new_deployment_override(item.code + "-next", item.display_label())
        out.append(derived)
    return out


def merge_deployment_override(item: DeploymentOverride) -> str:
    return classify_rollback_milestone(item.adjusted_exposure())

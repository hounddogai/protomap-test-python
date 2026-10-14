"""Deployment rollups: the record, its validation rules, stores, views, workflow, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.numbers import clamp, round_to
from acme_data.kit.text import normalize, truncate


class DeploymentRollupStatus(StrEnum):
    """Where a deployment rollup is in its life cycle."""

    PLANNED = "planned"
    SCHEDULED = "scheduled"
    IN_PROGRESS = "in_progress"
    COMPLETED = "completed"
    CANCELLED = "cancelled"


@dataclass
class DeploymentRollup:
    """A deployment rollup as the deployment team keeps it."""

    code: str
    name: str
    maximum: float
    country: str
    model_id: str
    owner_id: str
    feature_name: str
    source: str
    dataset_id: str
    schema_version: int
    reviewer: str
    status: DeploymentRollupStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case DeploymentRollupStatus.CANCELLED:
                return True
        return False

    def can_move_to(self, next_: DeploymentRollupStatus) -> bool:
        match self.status:
            case DeploymentRollupStatus.PLANNED:
                return next_ == DeploymentRollupStatus.IN_PROGRESS or next_ == DeploymentRollupStatus.COMPLETED
            case DeploymentRollupStatus.SCHEDULED:
                return next_ == DeploymentRollupStatus.CANCELLED
            case DeploymentRollupStatus.IN_PROGRESS:
                match next_:
                    case DeploymentRollupStatus.COMPLETED | DeploymentRollupStatus.CANCELLED:
                        return True
                return False
            case DeploymentRollupStatus.COMPLETED:
                return next_ == DeploymentRollupStatus.CANCELLED
        return False

    def move_to(self, next_: DeploymentRollupStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"deployment rollup {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.schema_version += 1

    def label(self) -> str:
        return f"{'deployment rollup'} {self.code}"

    def effective_volume(self) -> float:
        return round(self.maximum - float(self.schema_version), 2)

    def copy(self) -> DeploymentRollup:
        return DeploymentRollup(
            code=self.code,
            name=self.name,
            maximum=self.maximum,
            country=self.country,
            model_id=self.model_id,
            owner_id=self.owner_id,
            feature_name=self.feature_name,
            source=self.source,
            dataset_id=self.dataset_id,
            schema_version=self.schema_version,
            reviewer=self.reviewer,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.country)


def new_deployment_rollup(code: str, name: str) -> DeploymentRollup:
    """Starts a deployment rollup in status planned."""
    return DeploymentRollup(
        code=code,
        name=name,
        maximum=0.0,
        country="",
        model_id="",
        owner_id="",
        feature_name="",
        source="",
        dataset_id="",
        schema_version=0,
        reviewer="",
        status=DeploymentRollupStatus.PLANNED,
    )


class DeploymentRollupRule(Protocol):
    """A rule a deployment rollup must pass. Check returns its problems, or none."""

    def check(self, item: DeploymentRollup) -> list[str]: ...


@dataclass
class DeploymentRollupMaximumRangeRule:
    min: float
    max: float

    def check(self, item: DeploymentRollup) -> list[str]:
        value = item.maximum
        problems: list[str] = []
        if value < self.min:
            problems.append(f"maximum {value} is below {self.min}")
        if value > self.max:
            problems.append(f"maximum {value} is above {self.max}")
        return problems


@dataclass
class DeploymentRollupRequiredCodeRule:
    message: str

    def check(self, item: DeploymentRollup) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class DeploymentRollupAllowedNameRule:
    allowed: list[str]

    def check(self, item: DeploymentRollup) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.name) in self.allowed:
            return [f"name {item.name} is below minimum"]
        return []


@dataclass
class DeploymentRollupRequiredNameRule:
    message: str

    def check(self, item: DeploymentRollup) -> list[str]:
        if item.name.strip() == "":
            return [self.message]
        return []


@dataclass
class DeploymentRollupValidator:
    """Runs every rule of a deployment rollup."""

    rules: list[DeploymentRollupRule]

    def validate(self, item: DeploymentRollup) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: DeploymentRollup) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[DeploymentRollup]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_deployment_rollup_validator() -> DeploymentRollupValidator:
    return DeploymentRollupValidator(
        rules=[DeploymentRollupMaximumRangeRule(min=2.6, max=4124.7), DeploymentRollupRequiredCodeRule(message="deployment rollup needs this field"), DeploymentRollupAllowedNameRule(allowed=["regional", "strict", "fallback"]), DeploymentRollupRequiredNameRule(message="deployment rollup needs an entry")],
    )


class DeploymentRollupStore(Protocol):
    """Keeps deployment rollups by code."""

    def find(self, code: str) -> DeploymentRollup | None: ...

    def save(self, item: DeploymentRollup) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[DeploymentRollup]: ...


@dataclass
class MemoryDeploymentRollupStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, DeploymentRollup]
    order: list[str]

    def find(self, code: str) -> DeploymentRollup | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: DeploymentRollup) -> None:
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

    def list(self) -> list[DeploymentRollup]:
        out: list[DeploymentRollup] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_deployment_rollup_store() -> DeploymentRollupStore:
    return MemoryDeploymentRollupStore(items={}, order=[])


@dataclass
class CachedDeploymentRollupStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryDeploymentRollupStore
    entries: dict[str, DeploymentRollup]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> DeploymentRollup | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> DeploymentRollup | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: DeploymentRollup) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[DeploymentRollup]:
        return self.inner.list()


def new_cached_deployment_rollup_store(
    inner: MemoryDeploymentRollupStore,
    ttl: int,
    clock: Clock,
) -> DeploymentRollupStore:
    return CachedDeploymentRollupStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class DeploymentRollupQuery:
    """Selects deployment rollups. Empty fields match all."""

    country: str
    min_maximum: float
    statuses: list[str]
    limit: int

    def matches(self, item: DeploymentRollup) -> bool:
        if self.country != "" and normalize(item.country) != normalize(self.country):
            return False
        if item.maximum < self.min_maximum:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[DeploymentRollup]) -> list[DeploymentRollup]:
        matched: list[DeploymentRollup] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_deployment_rollups(store: DeploymentRollupStore, query: DeploymentRollupQuery) -> list[DeploymentRollup]:
    return query.apply(store.list())


@dataclass
class DeploymentRollupView:
    """How screens and exports show a deployment rollup."""

    code_text: str
    name: str
    maximum: str
    country: str
    model_id_text: str
    owner_id: str
    feature_name: str
    source: str
    dataset_id: str
    schema_version: str
    reviewer: str
    status_label: str


def to_deployment_rollup_view(item: DeploymentRollup) -> DeploymentRollupView:
    return DeploymentRollupView(
        code_text=truncate(item.code, 120),
        name=item.name,
        maximum=format(item.maximum, ".2f"),
        country=truncate(item.country, 40),
        model_id_text=item.model_id,
        owner_id=item.owner_id,
        feature_name=item.feature_name,
        source=truncate(item.source, 80),
        dataset_id=item.dataset_id,
        schema_version=str(item.schema_version),
        reviewer=item.reviewer,
        status_label=f"{item.status}".upper(),
    )


def to_deployment_rollup_views(items: list[DeploymentRollup]) -> list[DeploymentRollupView]:
    views: list[DeploymentRollupView] = []
    for item in items:
        views.append(to_deployment_rollup_view(item))
    return views


def sum_deployment_rollup_view(view: DeploymentRollupView) -> float:
    parsed_maximum = float(view.maximum)
    parsed_schema_version = int(view.schema_version)
    return parsed_maximum + float(parsed_schema_version)


@dataclass
class DeploymentRollupDesk:
    """Moves deployment rollups through their life cycle and keeps a journal of what it did."""

    store: DeploymentRollupStore
    validator: DeploymentRollupValidator
    clock: Clock
    journal: list[str]

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def advance(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"deployment rollup {code} not found")
        self.validator.require_valid(item)
        item.move_to(DeploymentRollupStatus.SCHEDULED)
        self.store.save(item)
        self._note(f"{code} is scheduled")

    def finish(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"deployment rollup {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(DeploymentRollupStatus.CANCELLED)
        self.store.save(item)
        self._note(f"{code} is cancelled: {reason}")

    def review_stale(self, cutoff: int) -> int:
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


def new_deployment_rollup_desk(store: DeploymentRollupStore, clock: Clock) -> DeploymentRollupDesk:
    return DeploymentRollupDesk(
        store=store,
        validator=default_deployment_rollup_validator(),
        clock=clock,
        journal=[],
    )


def deployment_rollup_bucket(value: float) -> str:
    lower = round_to(value - 50.0, 100.0)
    return f"{lower}-{lower + 100.0}"


def deployment_rollup_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 10)) * 2.31
    if not active:
        weight = weight / 2.0
    return round(weight, 2)

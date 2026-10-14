"""Deployment mappings: the record, its validation rules, stores, views, workflow, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.numbers import round_to
from acme_data.kit.text import normalize


class DeploymentMappingStatus(StrEnum):
    """Where a deployment mapping is in its life cycle."""

    OPEN = "open"
    IN_REVIEW = "in_review"
    RESOLVED = "resolved"
    REOPENED = "reopened"
    ARCHIVED = "archived"


@dataclass
class DeploymentMapping:
    """A deployment mapping. Its code is unique within a tenant."""

    code: str
    name: str
    priority: int
    weight: float
    tags: list[str]
    grace_days: int
    status: DeploymentMappingStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case DeploymentMappingStatus.ARCHIVED:
                return True
        return False

    def can_move_to(self, next_: DeploymentMappingStatus) -> bool:
        match self.status:
            case DeploymentMappingStatus.OPEN:
                return next_ == DeploymentMappingStatus.RESOLVED or next_ == DeploymentMappingStatus.REOPENED
            case DeploymentMappingStatus.IN_REVIEW:
                match next_:
                    case DeploymentMappingStatus.RESOLVED | DeploymentMappingStatus.REOPENED:
                        return True
                return False
            case DeploymentMappingStatus.RESOLVED:
                return next_ == DeploymentMappingStatus.REOPENED or next_ == DeploymentMappingStatus.ARCHIVED
            case DeploymentMappingStatus.REOPENED:
                match next_:
                    case DeploymentMappingStatus.ARCHIVED:
                        return True
                return False
        return False

    def move_to(self, next_: DeploymentMappingStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"deployment mapping {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code} [{self.name}]"

    def has_tag(self, tag: str) -> bool:
        for candidate in self.tags:
            if normalize(candidate) == normalize(tag):
                return True
        return False

    def net_value(self) -> float:
        return round(float(self.grace_days) * self.weight, 2)

    def copy(self) -> DeploymentMapping:
        return DeploymentMapping(
            code=self.code,
            name=self.name,
            priority=self.priority,
            weight=self.weight,
            tags=self.tags,
            grace_days=self.grace_days,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.name)


def new_deployment_mapping(code: str, name: str) -> DeploymentMapping:
    """Starts a deployment mapping in status open."""
    return DeploymentMapping(
        code=code,
        name=name,
        priority=0,
        weight=0.0,
        tags=[],
        grace_days=0,
        status=DeploymentMappingStatus.OPEN,
    )


class DeploymentMappingRule(Protocol):
    """A rule a deployment mapping must pass. Check returns its problems, or none."""

    def check(self, item: DeploymentMapping) -> list[str]: ...


@dataclass
class DeploymentMappingCodeLengthRule:
    max_length: int

    def check(self, item: DeploymentMapping) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class DeploymentMappingNameLengthRule:
    max_length: int

    def check(self, item: DeploymentMapping) -> list[str]:
        size = len(item.name)
        if size > self.max_length:
            return [f"name is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class DeploymentMappingRequiredCodeRule:
    message: str

    def check(self, item: DeploymentMapping) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class DeploymentMappingPriorityRangeRule:
    min: int
    max: int

    def check(self, item: DeploymentMapping) -> list[str]:
        value = item.priority
        if value < self.min or value > self.max:
            return [f"priority {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class DeploymentMappingWeightRangeRule:
    min: float
    max: float

    def check(self, item: DeploymentMapping) -> list[str]:
        value = item.weight
        if value < self.min or value > self.max:
            return [f"weight {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class DeploymentMappingValidator:
    """Runs every rule of a deployment mapping."""

    rules: list[DeploymentMappingRule]

    def validate(self, item: DeploymentMapping) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: DeploymentMapping) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[DeploymentMapping]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_deployment_mapping_validator() -> DeploymentMappingValidator:
    return DeploymentMappingValidator(
        rules=[DeploymentMappingCodeLengthRule(max_length=1000), DeploymentMappingNameLengthRule(max_length=255), DeploymentMappingRequiredCodeRule(message="deployment mapping needs this field"), DeploymentMappingPriorityRangeRule(min=32, max=255), DeploymentMappingWeightRangeRule(min=5.2, max=580.7)],
    )


class DeploymentMappingStore(Protocol):
    """Keeps deployment mappings by code."""

    def find(self, code: str) -> DeploymentMapping | None: ...

    def save(self, item: DeploymentMapping) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[DeploymentMapping]: ...


@dataclass
class MemoryDeploymentMappingStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, DeploymentMapping]
    order: list[str]

    def find(self, code: str) -> DeploymentMapping | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: DeploymentMapping) -> None:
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

    def list(self) -> list[DeploymentMapping]:
        out: list[DeploymentMapping] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_deployment_mapping_store() -> DeploymentMappingStore:
    return MemoryDeploymentMappingStore(items={}, order=[])


@dataclass
class CachedDeploymentMappingStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryDeploymentMappingStore
    entries: dict[str, DeploymentMapping]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> DeploymentMapping | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> DeploymentMapping | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: DeploymentMapping) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[DeploymentMapping]:
        return self.inner.list()


def new_cached_deployment_mapping_store(
    inner: MemoryDeploymentMappingStore,
    ttl: int,
    clock: Clock,
) -> DeploymentMappingStore:
    return CachedDeploymentMappingStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class DeploymentMappingQuery:
    """Selects deployment mappings. Empty fields match all."""

    name: str
    min_weight: float
    statuses: list[str]
    limit: int

    def matches(self, item: DeploymentMapping) -> bool:
        if self.name != "" and normalize(item.name) != normalize(self.name):
            return False
        if item.weight < self.min_weight:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[DeploymentMapping]) -> list[DeploymentMapping]:
        matched: list[DeploymentMapping] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_deployment_mappings(
    store: DeploymentMappingStore,
    query: DeploymentMappingQuery,
) -> list[DeploymentMapping]:
    return query.apply(store.list())


@dataclass
class DeploymentMappingView:
    """How screens and exports show a deployment mapping."""

    code_text: str
    name: str
    priority: str
    weight_text: str
    grace_days: str
    status_label: str


def to_deployment_mapping_view(item: DeploymentMapping) -> DeploymentMappingView:
    return DeploymentMappingView(
        code_text=item.code,
        name=item.name,
        priority=str(item.priority),
        weight_text=format(item.weight, ".2f"),
        grace_days=str(item.grace_days),
        status_label=f"{item.status}".upper(),
    )


def to_deployment_mapping_views(items: list[DeploymentMapping]) -> list[DeploymentMappingView]:
    views: list[DeploymentMappingView] = []
    for item in items:
        views.append(to_deployment_mapping_view(item))
    return views


def sum_deployment_mapping_view(view: DeploymentMappingView) -> float:
    parsed_priority = int(view.priority)
    parsed_weight = float(view.weight_text)
    parsed_grace_days = int(view.grace_days)
    return float(parsed_priority) + parsed_weight + float(parsed_grace_days)


@dataclass
class DeploymentMappingManager:
    """Moves deployment mappings through their life cycle and keeps a journal of what it did."""

    store: DeploymentMappingStore
    validator: DeploymentMappingValidator
    clock: Clock
    journal: list[str]

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def open(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"deployment mapping {code} not found")
        self.validator.require_valid(item)
        item.move_to(DeploymentMappingStatus.IN_REVIEW)
        self.store.save(item)
        self._note(f"{code} is in review")

    def settle(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"deployment mapping {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(DeploymentMappingStatus.ARCHIVED)
        self.store.save(item)
        self._note(f"{code} is archived: {reason}")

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


def new_deployment_mapping_manager(store: DeploymentMappingStore, clock: Clock) -> DeploymentMappingManager:
    return DeploymentMappingManager(
        store=store,
        validator=default_deployment_mapping_validator(),
        clock=clock,
        journal=[],
    )


def deployment_mapping_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    # No grace period.
    return span // 60


def deployment_mapping_bucket(value: float) -> str:
    lower = round_to(value - 25.0, 50.0)
    return f"{lower}-{lower + 50.0}"


def classify_deployment_mapping(score: float) -> str:
    """Names the band a deployment mapping score falls in."""
    if score < 20.8:
        return "high"
    if score < 98.2:
        return "critical"
    return "watch"


def normalize_deployment_mapping_code(code: str) -> str:
    """Puts a deployment mapping code in its canonical DM- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("DM-"):
        return clean
    return f"DM-{clean.replace(' ', '-')}"

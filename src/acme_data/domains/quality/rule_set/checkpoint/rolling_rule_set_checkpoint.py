"""Rolling rule set checkpoints: the record, its validation rules, stores, views, workflow, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.numbers import clamp
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize, truncate


class RollingRuleSetCheckpointStatus(StrEnum):
    """Where a rolling rule set checkpoint is in its life cycle."""

    OPEN = "open"
    IN_REVIEW = "in_review"
    RESOLVED = "resolved"
    REOPENED = "reopened"
    ARCHIVED = "archived"


@dataclass
class RollingRuleSetCheckpoint:
    """A rolling rule set checkpoint as the rule set team keeps it."""

    code: str
    label: str
    capacity: int
    weight: float
    priority: int
    status: RollingRuleSetCheckpointStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case RollingRuleSetCheckpointStatus.ARCHIVED:
                return True
        return False

    def can_move_to(self, next_: RollingRuleSetCheckpointStatus) -> bool:
        match self.status:
            case RollingRuleSetCheckpointStatus.OPEN:
                match next_:
                    case RollingRuleSetCheckpointStatus.RESOLVED:
                        return True
                return False
            case RollingRuleSetCheckpointStatus.IN_REVIEW:
                match next_:
                    case RollingRuleSetCheckpointStatus.REOPENED:
                        return True
                return False
            case RollingRuleSetCheckpointStatus.RESOLVED:
                match next_:
                    case RollingRuleSetCheckpointStatus.REOPENED | RollingRuleSetCheckpointStatus.ARCHIVED:
                        return True
                return False
            case RollingRuleSetCheckpointStatus.REOPENED:
                match next_:
                    case RollingRuleSetCheckpointStatus.ARCHIVED:
                        return True
                return False
        return False

    def move_to(self, next_: RollingRuleSetCheckpointStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"rolling rule set checkpoint {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{'rolling rule set checkpoint'} {self.code}"

    def weighted_volume(self) -> float:
        return round(float(self.capacity) * self.weight, 2)

    def copy(self) -> RollingRuleSetCheckpoint:
        return RollingRuleSetCheckpoint(
            code=self.code,
            label=self.label,
            capacity=self.capacity,
            weight=self.weight,
            priority=self.priority,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.label)


def new_rolling_rule_set_checkpoint(code: str, label: str) -> RollingRuleSetCheckpoint:
    """Starts a rolling rule set checkpoint in status open."""
    return RollingRuleSetCheckpoint(
        code=code,
        label=label,
        capacity=0,
        weight=0.0,
        priority=0,
        status=RollingRuleSetCheckpointStatus.OPEN,
    )


class RollingRuleSetCheckpointRule(Protocol):
    """A rule a rolling rule set checkpoint must pass. Check returns its problems, or none."""

    def check(self, item: RollingRuleSetCheckpoint) -> list[str]: ...


@dataclass
class RollingRuleSetCheckpointPriorityRangeRule:
    min: int
    max: int

    def check(self, item: RollingRuleSetCheckpoint) -> list[str]:
        value = item.priority
        if value < self.min or value > self.max:
            return [f"priority {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class RollingRuleSetCheckpointRequiredLabelRule:
    message: str

    def check(self, item: RollingRuleSetCheckpoint) -> list[str]:
        if item.label.strip() == "":
            return [self.message]
        return []


@dataclass
class RollingRuleSetCheckpointCapacityRangeRule:
    min: int
    max: int

    def check(self, item: RollingRuleSetCheckpoint) -> list[str]:
        value = item.capacity
        problems: list[str] = []
        if value < self.min:
            problems.append(f"capacity {value} is below {self.min}")
        if value > self.max:
            problems.append(f"capacity {value} is above {self.max}")
        return problems


@dataclass
class RollingRuleSetCheckpointWeightRangeRule:
    min: float
    max: float

    def check(self, item: RollingRuleSetCheckpoint) -> list[str]:
        value = item.weight
        problems: list[str] = []
        if value < self.min:
            problems.append(f"weight {value} is below {self.min}")
        if value > self.max:
            problems.append(f"weight {value} is above {self.max}")
        return problems


@dataclass
class RollingRuleSetCheckpointCodePrefixRule:
    prefix: str

    def check(self, item: RollingRuleSetCheckpoint) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class RollingRuleSetCheckpointRequiredCodeRule:
    message: str

    def check(self, item: RollingRuleSetCheckpoint) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class RollingRuleSetCheckpointValidator:
    """Runs every rule of a rolling rule set checkpoint."""

    rules: list[RollingRuleSetCheckpointRule]

    def validate(self, item: RollingRuleSetCheckpoint) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: RollingRuleSetCheckpoint) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[RollingRuleSetCheckpoint]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_rolling_rule_set_checkpoint_validator() -> RollingRuleSetCheckpointValidator:
    return RollingRuleSetCheckpointValidator(
        rules=[RollingRuleSetCheckpointPriorityRangeRule(min=80, max=255), RollingRuleSetCheckpointRequiredLabelRule(message="rolling rule set checkpoint needs a value"), RollingRuleSetCheckpointCapacityRangeRule(min=255, max=86400), RollingRuleSetCheckpointWeightRangeRule(min=7.4, max=2677.4), RollingRuleSetCheckpointCodePrefixRule(prefix="ACM"), RollingRuleSetCheckpointRequiredCodeRule(message="rolling rule set checkpoint needs an entry")],
    )


class RollingRuleSetCheckpointStore(Protocol):
    """Keeps rolling rule set checkpoints by code."""

    def find(self, code: str) -> RollingRuleSetCheckpoint | None: ...

    def save(self, item: RollingRuleSetCheckpoint) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[RollingRuleSetCheckpoint]: ...


@dataclass
class MemoryRollingRuleSetCheckpointStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, RollingRuleSetCheckpoint]
    order: list[str]

    def find(self, code: str) -> RollingRuleSetCheckpoint | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: RollingRuleSetCheckpoint) -> None:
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

    def list(self) -> list[RollingRuleSetCheckpoint]:
        out: list[RollingRuleSetCheckpoint] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_rolling_rule_set_checkpoint_store() -> RollingRuleSetCheckpointStore:
    return MemoryRollingRuleSetCheckpointStore(items={}, order=[])


@dataclass
class CachedRollingRuleSetCheckpointStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryRollingRuleSetCheckpointStore
    entries: dict[str, RollingRuleSetCheckpoint]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> RollingRuleSetCheckpoint | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> RollingRuleSetCheckpoint | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: RollingRuleSetCheckpoint) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[RollingRuleSetCheckpoint]:
        return self.inner.list()


def new_cached_rolling_rule_set_checkpoint_store(
    inner: MemoryRollingRuleSetCheckpointStore,
    ttl: int,
    clock: Clock,
) -> RollingRuleSetCheckpointStore:
    return CachedRollingRuleSetCheckpointStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class RollingRuleSetCheckpointQuery:
    """Selects rolling rule set checkpoints. Empty fields match all."""

    label: str
    min_priority: int
    statuses: list[str]
    limit: int

    def matches(self, item: RollingRuleSetCheckpoint) -> bool:
        if self.label != "" and normalize(item.label) != normalize(self.label):
            return False
        if item.priority < self.min_priority:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[RollingRuleSetCheckpoint]) -> list[RollingRuleSetCheckpoint]:
        matched: list[RollingRuleSetCheckpoint] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_rolling_rule_set_checkpoints(
    store: RollingRuleSetCheckpointStore,
    query: RollingRuleSetCheckpointQuery,
) -> list[RollingRuleSetCheckpoint]:
    return query.apply(store.list())


@dataclass
class RollingRuleSetCheckpointView:
    """How screens and exports show a rolling rule set checkpoint."""

    code: str
    label: str
    capacity: str
    weight: str
    priority: str
    status_label: str


def to_rolling_rule_set_checkpoint_view(item: RollingRuleSetCheckpoint) -> RollingRuleSetCheckpointView:
    return RollingRuleSetCheckpointView(
        code=item.code,
        label=truncate(item.label, 80),
        capacity=str(item.capacity),
        weight=format(item.weight, ".2f"),
        priority=str(item.priority),
        status_label=f"{item.status}".upper(),
    )


def to_rolling_rule_set_checkpoint_views(
    items: list[RollingRuleSetCheckpoint],
) -> list[RollingRuleSetCheckpointView]:
    views: list[RollingRuleSetCheckpointView] = []
    for item in items:
        views.append(to_rolling_rule_set_checkpoint_view(item))
    return views


def sum_rolling_rule_set_checkpoint_view(view: RollingRuleSetCheckpointView) -> float:
    parsed_capacity = int(view.capacity)
    parsed_weight = float(view.weight)
    parsed_priority = int(view.priority)
    return float(parsed_capacity) + parsed_weight + float(parsed_priority)


@dataclass
class RollingRuleSetCheckpointWorkflow:
    """Moves rolling rule set checkpoints through their life cycle and keeps a journal of what it did."""

    store: RollingRuleSetCheckpointStore
    validator: RollingRuleSetCheckpointValidator
    clock: Clock
    journal: list[str]

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def open(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"rolling rule set checkpoint {code} not found")
        self.validator.require_valid(item)
        item.move_to(RollingRuleSetCheckpointStatus.IN_REVIEW)
        self.store.save(item)
        self._note(f"{code} is in review")

    def complete(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"rolling rule set checkpoint {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(RollingRuleSetCheckpointStatus.ARCHIVED)
        self.store.save(item)
        self._note(f"{code} is archived: {reason}")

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


def new_rolling_rule_set_checkpoint_workflow(
    store: RollingRuleSetCheckpointStore,
    clock: Clock,
) -> RollingRuleSetCheckpointWorkflow:
    return RollingRuleSetCheckpointWorkflow(
        store=store,
        validator=default_rolling_rule_set_checkpoint_validator(),
        clock=clock,
        journal=[],
    )


def classify_rolling_rule_set_checkpoint(score: float) -> str:
    """Names the band a rolling rule set checkpoint score falls in."""
    if score < 22.3:
        return "elevated"
    if score < 54.0:
        return "low"
    return "high"


def probe_rolling_rule_set_checkpoint() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("rolling-rule-set-checkpoint")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 5)
    except ValueError:
        return -1
    calls += used
    return calls


def rolling_rule_set_checkpoint_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 3600:
        return 0
    return span // 3600


def rolling_rule_set_checkpoint_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 99)) * 1.16
    if not active:
        weight = weight / 2.0
    return round(weight, 2)

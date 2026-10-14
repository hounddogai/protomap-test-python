"""Deployment checkpoints: the record, its validation rules, stores, calculation, views, workflow, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.numbers import clamp, clamp_float, round_to
from acme_data.kit.text import normalize, truncate


class DeploymentCheckpointStatus(StrEnum):
    """Where a deployment checkpoint is in its life cycle."""

    DRAFT = "draft"
    PENDING = "pending"
    ACTIVE = "active"
    SUSPENDED = "suspended"
    CLOSED = "closed"


@dataclass
class DeploymentCheckpoint:
    """A deployment checkpoint. Its code is unique within a tenant."""

    code: str
    title: str
    bytes_scanned: int
    capacity: int
    job_id: str
    priority: int
    batch_size: int
    amount: float
    tags: list[str]
    description: str
    status: DeploymentCheckpointStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case DeploymentCheckpointStatus.CLOSED:
                return True
        return False

    def can_move_to(self, next_: DeploymentCheckpointStatus) -> bool:
        match self.status:
            case DeploymentCheckpointStatus.DRAFT:
                match next_:
                    case DeploymentCheckpointStatus.ACTIVE:
                        return True
                return False
            case DeploymentCheckpointStatus.PENDING:
                match next_:
                    case DeploymentCheckpointStatus.SUSPENDED:
                        return True
                return False
            case DeploymentCheckpointStatus.ACTIVE:
                match next_:
                    case DeploymentCheckpointStatus.CLOSED:
                        return True
                return False
            case DeploymentCheckpointStatus.SUSPENDED:
                return next_ == DeploymentCheckpointStatus.CLOSED
        return False

    def move_to(self, next_: DeploymentCheckpointStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"deployment checkpoint {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code} / {self.title}"

    def has_tag(self, tag: str) -> bool:
        for candidate in self.tags:
            if normalize(candidate) == normalize(tag):
                return True
        return False

    def projected_value(self) -> float:
        return round(float(self.priority) - float(self.batch_size), 2)

    def copy(self) -> DeploymentCheckpoint:
        return DeploymentCheckpoint(
            code=self.code,
            title=self.title,
            bytes_scanned=self.bytes_scanned,
            capacity=self.capacity,
            job_id=self.job_id,
            priority=self.priority,
            batch_size=self.batch_size,
            amount=self.amount,
            tags=self.tags,
            description=self.description,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.title)


def new_deployment_checkpoint(code: str, title: str) -> DeploymentCheckpoint:
    """Starts a deployment checkpoint in status draft."""
    return DeploymentCheckpoint(
        code=code,
        title=title,
        bytes_scanned=0,
        capacity=0,
        job_id="",
        priority=0,
        batch_size=0,
        amount=0.0,
        tags=[],
        description="",
        status=DeploymentCheckpointStatus.DRAFT,
    )


class DeploymentCheckpointRule(Protocol):
    """A rule a deployment checkpoint must pass. Check returns its problems, or none."""

    def check(self, item: DeploymentCheckpoint) -> list[str]: ...


@dataclass
class DeploymentCheckpointCodeLengthRule:
    max_length: int

    def check(self, item: DeploymentCheckpoint) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class DeploymentCheckpointCodePrefixRule:
    prefix: str

    def check(self, item: DeploymentCheckpoint) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class DeploymentCheckpointAllowedJobIdRule:
    allowed: list[str]

    def check(self, item: DeploymentCheckpoint) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.job_id) in self.allowed:
            return [f"job id {item.job_id} is below minimum"]
        return []


@dataclass
class DeploymentCheckpointRequiredCodeRule:
    message: str

    def check(self, item: DeploymentCheckpoint) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class DeploymentCheckpointValidator:
    """Runs every rule of a deployment checkpoint."""

    rules: list[DeploymentCheckpointRule]

    def validate(self, item: DeploymentCheckpoint) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: DeploymentCheckpoint) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[DeploymentCheckpoint]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_deployment_checkpoint_validator() -> DeploymentCheckpointValidator:
    return DeploymentCheckpointValidator(
        rules=[DeploymentCheckpointCodeLengthRule(max_length=255), DeploymentCheckpointCodePrefixRule(prefix="REF"), DeploymentCheckpointAllowedJobIdRule(allowed=["regional"]), DeploymentCheckpointRequiredCodeRule(message="deployment checkpoint needs this field")],
    )


class DeploymentCheckpointStore(Protocol):
    """Keeps deployment checkpoints by code."""

    def find(self, code: str) -> DeploymentCheckpoint | None: ...

    def save(self, item: DeploymentCheckpoint) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[DeploymentCheckpoint]: ...


@dataclass
class MemoryDeploymentCheckpointStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, DeploymentCheckpoint]
    order: list[str]

    def find(self, code: str) -> DeploymentCheckpoint | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: DeploymentCheckpoint) -> None:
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

    def list(self) -> list[DeploymentCheckpoint]:
        out: list[DeploymentCheckpoint] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_deployment_checkpoint_store() -> DeploymentCheckpointStore:
    return MemoryDeploymentCheckpointStore(items={}, order=[])


@dataclass
class CachedDeploymentCheckpointStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryDeploymentCheckpointStore
    entries: dict[str, DeploymentCheckpoint]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> DeploymentCheckpoint | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> DeploymentCheckpoint | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: DeploymentCheckpoint) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[DeploymentCheckpoint]:
        return self.inner.list()


def new_cached_deployment_checkpoint_store(
    inner: MemoryDeploymentCheckpointStore,
    ttl: int,
    clock: Clock,
) -> DeploymentCheckpointStore:
    return CachedDeploymentCheckpointStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class DeploymentCheckpointQuery:
    """Selects deployment checkpoints. Empty fields match all."""

    title: str
    min_bytes_scanned: int
    statuses: list[str]
    limit: int

    def matches(self, item: DeploymentCheckpoint) -> bool:
        if self.title != "" and normalize(item.title) != normalize(self.title):
            return False
        if item.bytes_scanned < self.min_bytes_scanned:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[DeploymentCheckpoint]) -> list[DeploymentCheckpoint]:
        matched: list[DeploymentCheckpoint] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_deployment_checkpoints(
    store: DeploymentCheckpointStore,
    query: DeploymentCheckpointQuery,
) -> list[DeploymentCheckpoint]:
    return query.apply(store.list())


class DeploymentCheckpointFactor(Protocol):
    """One step of the deployment checkpoint calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: DeploymentCheckpoint, value: float) -> float: ...


@dataclass
class DeploymentCheckpointPriorityOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus priority times {self.weight}"

    def adjust(self, item: DeploymentCheckpoint, value: float) -> float:
        return value + float(item.priority) * self.weight


@dataclass
class CapDeploymentCheckpointAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: DeploymentCheckpoint, value: float) -> float:
        return min(value, self.cap)


@dataclass
class PercentDeploymentCheckpointAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: DeploymentCheckpoint, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class TieredDeploymentCheckpointAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: DeploymentCheckpoint, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class RoundingDeploymentCheckpointAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: DeploymentCheckpoint, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class TitleDeploymentCheckpointAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by title"

    def adjust(self, item: DeploymentCheckpoint, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class DeploymentCheckpointEngine:
    """Runs the deployment checkpoint steps in order and keeps a trace of each."""

    steps: list[DeploymentCheckpointFactor]
    trace: list[str]
    floor: float
    ceiling: float

    def compute(self, item: DeploymentCheckpoint) -> float:
        current = item.projected_value()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[DeploymentCheckpoint]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.compute(item)
        return results


def default_deployment_checkpoint_engine() -> DeploymentCheckpointEngine:
    return DeploymentCheckpointEngine(
        steps=[DeploymentCheckpointPriorityOffsetAdjuster(weight=0.09), CapDeploymentCheckpointAdjuster(cap=13483.0), PercentDeploymentCheckpointAdjuster(percent=-3.2), TieredDeploymentCheckpointAdjuster(bounds=[5942.0, 6116.0, 6759.0], rates=[1.01, 1.18, 1.17]), RoundingDeploymentCheckpointAdjuster(step=5.0), TitleDeploymentCheckpointAdjuster(factors={"online": 0.74})],
        trace=[],
        floor=1.1,
        ceiling=38828.7,
    )


@dataclass
class DeploymentCheckpointView:
    """How screens and exports show a deployment checkpoint."""

    code_text: str
    title_text: str
    bytes_scanned_text: str
    capacity: str
    job_id_text: str
    priority: str
    batch_size_text: str
    amount_text: str
    description: str
    status_label: str


def to_deployment_checkpoint_view(item: DeploymentCheckpoint) -> DeploymentCheckpointView:
    return DeploymentCheckpointView(
        code_text=truncate(item.code, 40),
        title_text=truncate(item.title, 80),
        bytes_scanned_text=str(item.bytes_scanned),
        capacity=str(item.capacity),
        job_id_text=item.job_id,
        priority=str(item.priority),
        batch_size_text=str(item.batch_size),
        amount_text=format(item.amount, ".2f"),
        description=item.description,
        status_label=f"{item.status}".upper(),
    )


def to_deployment_checkpoint_views(items: list[DeploymentCheckpoint]) -> list[DeploymentCheckpointView]:
    views: list[DeploymentCheckpointView] = []
    for item in items:
        views.append(to_deployment_checkpoint_view(item))
    return views


def sum_deployment_checkpoint_view(view: DeploymentCheckpointView) -> float:
    parsed_bytes_scanned = int(view.bytes_scanned_text)
    parsed_capacity = int(view.capacity)
    parsed_priority = int(view.priority)
    return float(parsed_bytes_scanned) + float(parsed_capacity) + float(parsed_priority)


@dataclass
class DeploymentCheckpointWorkflow:
    """Moves deployment checkpoints through their life cycle and keeps a journal of what it did."""

    store: DeploymentCheckpointStore
    validator: DeploymentCheckpointValidator
    clock: Clock
    journal: list[str]
    engine: DeploymentCheckpointEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def start(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"deployment checkpoint {code} not found")
        self.validator.require_valid(item)
        item.move_to(DeploymentCheckpointStatus.PENDING)
        self.store.save(item)
        self._note(f"{code} is pending")

    def close(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"deployment checkpoint {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(DeploymentCheckpointStatus.CLOSED)
        self.store.save(item)
        self._note(f"{code} is closed: {reason}")

    def score(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"deployment checkpoint {code} not found")
        result = self.engine.compute(item)
        self._note(f"{code} evaluated at {result}")
        return result

    def scan(self, cutoff: int) -> int:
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


def new_deployment_checkpoint_workflow(
    store: DeploymentCheckpointStore,
    clock: Clock,
) -> DeploymentCheckpointWorkflow:
    return DeploymentCheckpointWorkflow(
        store=store,
        validator=default_deployment_checkpoint_validator(),
        clock=clock,
        journal=[],
        engine=default_deployment_checkpoint_engine(),
    )


def deployment_checkpoint_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    # No grace period.
    return span // 60


def deployment_checkpoint_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 10)) * 0.18
    if not active:
        weight = weight / 2.0
    return round(weight, 2)

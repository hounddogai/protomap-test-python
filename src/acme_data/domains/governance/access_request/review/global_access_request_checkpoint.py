"""Global access request checkpoints: the record, its validation rules, stores, calculation, views, workflow, and
policies.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take, unique_strings
from acme_data.kit.numbers import clamp, clamp_float, round_to
from acme_data.kit.text import normalize, truncate


class GlobalAccessRequestCheckpointStatus(StrEnum):
    """Where a global access request checkpoint is in its life cycle."""

    PROPOSED = "proposed"
    APPROVED = "approved"
    REJECTED = "rejected"
    WITHDRAWN = "withdrawn"


@dataclass
class GlobalAccessRequestCheckpoint:
    """The record of a global access request checkpoint and its current status."""

    code: str
    label: str
    ceiling: float
    priority: int
    contact_email: str
    source: str
    quantity: int
    status: GlobalAccessRequestCheckpointStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case GlobalAccessRequestCheckpointStatus.WITHDRAWN:
                return True
        return False

    def can_move_to(self, next_: GlobalAccessRequestCheckpointStatus) -> bool:
        match self.status:
            case GlobalAccessRequestCheckpointStatus.PROPOSED:
                match next_:
                    case GlobalAccessRequestCheckpointStatus.APPROVED | GlobalAccessRequestCheckpointStatus.WITHDRAWN:
                        return True
                return False
            case GlobalAccessRequestCheckpointStatus.APPROVED:
                match next_:
                    case GlobalAccessRequestCheckpointStatus.REJECTED | GlobalAccessRequestCheckpointStatus.WITHDRAWN:
                        return True
                return False
            case GlobalAccessRequestCheckpointStatus.REJECTED:
                match next_:
                    case GlobalAccessRequestCheckpointStatus.WITHDRAWN:
                        return True
                return False
        return False

    def move_to(self, next_: GlobalAccessRequestCheckpointStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"global access request checkpoint {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{self.code}: {self.label}"

    def effective_load(self) -> float:
        return round(float(self.quantity) + self.ceiling, 2)

    def copy(self) -> GlobalAccessRequestCheckpoint:
        return GlobalAccessRequestCheckpoint(
            code=self.code,
            label=self.label,
            ceiling=self.ceiling,
            priority=self.priority,
            contact_email=self.contact_email,
            source=self.source,
            quantity=self.quantity,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.source)


def new_global_access_request_checkpoint(code: str, label: str) -> GlobalAccessRequestCheckpoint:
    """Starts a global access request checkpoint in status proposed."""
    return GlobalAccessRequestCheckpoint(
        code=code,
        label=label,
        ceiling=0.0,
        priority=0,
        contact_email="",
        source="",
        quantity=0,
        status=GlobalAccessRequestCheckpointStatus.PROPOSED,
    )


class GlobalAccessRequestCheckpointRule(Protocol):
    """A rule a global access request checkpoint must pass. Check returns its problems, or none."""

    def check(self, item: GlobalAccessRequestCheckpoint) -> list[str]: ...


@dataclass
class GlobalAccessRequestCheckpointRequiredCodeRule:
    message: str

    def check(self, item: GlobalAccessRequestCheckpoint) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class GlobalAccessRequestCheckpointCodeLengthRule:
    max_length: int

    def check(self, item: GlobalAccessRequestCheckpoint) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class GlobalAccessRequestCheckpointQuantityRangeRule:
    min: int
    max: int

    def check(self, item: GlobalAccessRequestCheckpoint) -> list[str]:
        value = item.quantity
        problems: list[str] = []
        if value < self.min:
            problems.append(f"quantity {value} is below {self.min}")
        if value > self.max:
            problems.append(f"quantity {value} is above {self.max}")
        return problems


@dataclass
class GlobalAccessRequestCheckpointAllowedContactEmailRule:
    allowed: list[str]

    def check(self, item: GlobalAccessRequestCheckpoint) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.contact_email) in self.allowed:
            return [f"contact email {item.contact_email} is out of range"]
        return []


@dataclass
class GlobalAccessRequestCheckpointContactEmailLengthRule:
    max_length: int

    def check(self, item: GlobalAccessRequestCheckpoint) -> list[str]:
        size = len(item.contact_email)
        if size > self.max_length:
            return [f"contact email is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class GlobalAccessRequestCheckpointRequiredLabelRule:
    message: str

    def check(self, item: GlobalAccessRequestCheckpoint) -> list[str]:
        if item.label.strip() == "":
            return [self.message]
        return []


@dataclass
class GlobalAccessRequestCheckpointValidator:
    """Runs every rule of a global access request checkpoint."""

    rules: list[GlobalAccessRequestCheckpointRule]

    def validate(self, item: GlobalAccessRequestCheckpoint) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: GlobalAccessRequestCheckpoint) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[GlobalAccessRequestCheckpoint]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_global_access_request_checkpoint_validator() -> GlobalAccessRequestCheckpointValidator:
    return GlobalAccessRequestCheckpointValidator(
        rules=[GlobalAccessRequestCheckpointRequiredCodeRule(message="global access request checkpoint needs this field"), GlobalAccessRequestCheckpointCodeLengthRule(max_length=1000), GlobalAccessRequestCheckpointQuantityRangeRule(min=80, max=120), GlobalAccessRequestCheckpointAllowedContactEmailRule(allowed=["fallback", "seasonal", "capped"]), GlobalAccessRequestCheckpointContactEmailLengthRule(max_length=3600), GlobalAccessRequestCheckpointRequiredLabelRule(message="global access request checkpoint needs a value")],
    )


class GlobalAccessRequestCheckpointStore(Protocol):
    """Keeps global access request checkpoints by code."""

    def find(self, code: str) -> GlobalAccessRequestCheckpoint | None: ...

    def save(self, item: GlobalAccessRequestCheckpoint) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[GlobalAccessRequestCheckpoint]: ...


@dataclass
class MemoryGlobalAccessRequestCheckpointStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, GlobalAccessRequestCheckpoint]
    order: list[str]

    def find(self, code: str) -> GlobalAccessRequestCheckpoint | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: GlobalAccessRequestCheckpoint) -> None:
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

    def list(self) -> list[GlobalAccessRequestCheckpoint]:
        out: list[GlobalAccessRequestCheckpoint] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_global_access_request_checkpoint_store() -> GlobalAccessRequestCheckpointStore:
    return MemoryGlobalAccessRequestCheckpointStore(items={}, order=[])


@dataclass
class CachedGlobalAccessRequestCheckpointStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryGlobalAccessRequestCheckpointStore
    entries: dict[str, GlobalAccessRequestCheckpoint]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> GlobalAccessRequestCheckpoint | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> GlobalAccessRequestCheckpoint | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: GlobalAccessRequestCheckpoint) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[GlobalAccessRequestCheckpoint]:
        return self.inner.list()


def new_cached_global_access_request_checkpoint_store(
    inner: MemoryGlobalAccessRequestCheckpointStore,
    ttl: int,
    clock: Clock,
) -> GlobalAccessRequestCheckpointStore:
    return CachedGlobalAccessRequestCheckpointStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class GlobalAccessRequestCheckpointQuery:
    """Selects global access request checkpoints. Empty fields match all."""

    source: str
    min_quantity: int
    statuses: list[str]
    limit: int

    def matches(self, item: GlobalAccessRequestCheckpoint) -> bool:
        if self.source != "" and normalize(item.source) != normalize(self.source):
            return False
        if item.quantity < self.min_quantity:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[GlobalAccessRequestCheckpoint]) -> list[GlobalAccessRequestCheckpoint]:
        matched: list[GlobalAccessRequestCheckpoint] = filter_items(
            items,
            lambda candidate: self.matches(candidate),
        )
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_global_access_request_checkpoints(
    store: GlobalAccessRequestCheckpointStore,
    query: GlobalAccessRequestCheckpointQuery,
) -> list[GlobalAccessRequestCheckpoint]:
    return query.apply(store.list())


class GlobalAccessRequestCheckpointModifier(Protocol):
    """One step of the global access request checkpoint calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: GlobalAccessRequestCheckpoint, value: float) -> float: ...


@dataclass
class MinimumGlobalAccessRequestCheckpointAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: GlobalAccessRequestCheckpoint, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class PercentGlobalAccessRequestCheckpointAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: GlobalAccessRequestCheckpoint, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class RoundingGlobalAccessRequestCheckpointAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: GlobalAccessRequestCheckpoint, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class GlobalAccessRequestCheckpointEngine:
    """Runs the global access request checkpoint steps in order and keeps a trace of each."""

    steps: list[GlobalAccessRequestCheckpointModifier]
    trace: list[str]
    floor: float
    ceiling: float

    def price(self, item: GlobalAccessRequestCheckpoint) -> float:
        current = item.effective_load()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[GlobalAccessRequestCheckpoint]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.price(item)
        return results


def default_global_access_request_checkpoint_engine() -> GlobalAccessRequestCheckpointEngine:
    return GlobalAccessRequestCheckpointEngine(
        steps=[MinimumGlobalAccessRequestCheckpointAdjuster(minimum=7.7), PercentGlobalAccessRequestCheckpointAdjuster(percent=-17.0), RoundingGlobalAccessRequestCheckpointAdjuster(step=0.5)],
        trace=[],
        floor=2.8,
        ceiling=97248.0,
    )


@dataclass
class GlobalAccessRequestCheckpointView:
    """How screens and exports show a global access request checkpoint."""

    code: str
    label_text: str
    ceiling: str
    priority: str
    contact_email: str
    source: str
    quantity: str
    status_label: str


def to_global_access_request_checkpoint_view(
    item: GlobalAccessRequestCheckpoint,
) -> GlobalAccessRequestCheckpointView:
    return GlobalAccessRequestCheckpointView(
        code=item.code,
        label_text=item.label,
        ceiling=format(item.ceiling, ".2f"),
        priority=str(item.priority),
        contact_email=truncate(item.contact_email, 120),
        source=truncate(item.source, 64),
        quantity=str(item.quantity),
        status_label=f"{item.status}".upper(),
    )


def to_global_access_request_checkpoint_views(
    items: list[GlobalAccessRequestCheckpoint],
) -> list[GlobalAccessRequestCheckpointView]:
    views: list[GlobalAccessRequestCheckpointView] = []
    for item in items:
        views.append(to_global_access_request_checkpoint_view(item))
    return views


def sum_global_access_request_checkpoint_view(view: GlobalAccessRequestCheckpointView) -> float:
    parsed_ceiling = float(view.ceiling)
    parsed_priority = int(view.priority)
    parsed_quantity = int(view.quantity)
    return parsed_ceiling + float(parsed_priority) + float(parsed_quantity)


@dataclass
class GlobalAccessRequestCheckpointService:
    """Moves global access request checkpoints through their life cycle and keeps a journal of what it did."""

    store: GlobalAccessRequestCheckpointStore
    validator: GlobalAccessRequestCheckpointValidator
    clock: Clock
    journal: list[str]
    engine: GlobalAccessRequestCheckpointEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def start(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"global access request checkpoint {code} not found")
        self.validator.require_valid(item)
        item.move_to(GlobalAccessRequestCheckpointStatus.APPROVED)
        self.store.save(item)
        self._note(f"{code} is approved")

    def retire(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"global access request checkpoint {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(GlobalAccessRequestCheckpointStatus.WITHDRAWN)
        self.store.save(item)
        self._note(f"{code} is withdrawn: {reason}")

    def score(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"global access request checkpoint {code} not found")
        result = self.engine.price(item)
        self._note(f"{code} evaluated at {result}")
        return result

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


def new_global_access_request_checkpoint_service(
    store: GlobalAccessRequestCheckpointStore,
    clock: Clock,
) -> GlobalAccessRequestCheckpointService:
    return GlobalAccessRequestCheckpointService(
        store=store,
        validator=default_global_access_request_checkpoint_validator(),
        clock=clock,
        journal=[],
        engine=default_global_access_request_checkpoint_engine(),
    )


def global_access_request_checkpoint_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 10)) * 2.62
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def merge_global_access_request_checkpoint_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)

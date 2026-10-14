"""Rolling audit checkpoints: the record, its validation rules, stores, views, workflow, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.numbers import clamp, round_to
from acme_data.kit.text import normalize, truncate


class RollingAuditCheckpointStatus(StrEnum):
    """Where a rolling audit checkpoint is in its life cycle."""

    CREATED = "created"
    VALIDATED = "validated"
    PUBLISHED = "published"
    RETIRED = "retired"


@dataclass
class RollingAuditCheckpoint:
    """A rolling audit checkpoint as the audit team keeps it."""

    code: str
    name: str
    job_id: str
    channel: str
    label: str
    maximum: float
    partition: str
    status: RollingAuditCheckpointStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case RollingAuditCheckpointStatus.RETIRED:
                return True
        return False

    def can_move_to(self, next_: RollingAuditCheckpointStatus) -> bool:
        match self.status:
            case RollingAuditCheckpointStatus.CREATED:
                return next_ == RollingAuditCheckpointStatus.PUBLISHED
            case RollingAuditCheckpointStatus.VALIDATED:
                return next_ == RollingAuditCheckpointStatus.PUBLISHED or next_ == RollingAuditCheckpointStatus.RETIRED
            case RollingAuditCheckpointStatus.PUBLISHED:
                match next_:
                    case RollingAuditCheckpointStatus.RETIRED:
                        return True
                return False
        return False

    def move_to(self, next_: RollingAuditCheckpointStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"rolling audit checkpoint {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{self.code}: {self.name}"

    def measured_value(self) -> float:
        return self.maximum

    def copy(self) -> RollingAuditCheckpoint:
        return RollingAuditCheckpoint(
            code=self.code,
            name=self.name,
            job_id=self.job_id,
            channel=self.channel,
            label=self.label,
            maximum=self.maximum,
            partition=self.partition,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.channel)


def new_rolling_audit_checkpoint(code: str, name: str) -> RollingAuditCheckpoint:
    """Starts a rolling audit checkpoint in status created."""
    return RollingAuditCheckpoint(
        code=code,
        name=name,
        job_id="",
        channel="",
        label="",
        maximum=0.0,
        partition="",
        status=RollingAuditCheckpointStatus.CREATED,
    )


class RollingAuditCheckpointRule(Protocol):
    """A rule a rolling audit checkpoint must pass. Check returns its problems, or none."""

    def check(self, item: RollingAuditCheckpoint) -> list[str]: ...


@dataclass
class RollingAuditCheckpointChannelLengthRule:
    max_length: int

    def check(self, item: RollingAuditCheckpoint) -> list[str]:
        size = len(item.channel)
        if size > self.max_length:
            return [f"channel is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class RollingAuditCheckpointAllowedNameRule:
    allowed: list[str]

    def check(self, item: RollingAuditCheckpoint) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.name) in self.allowed:
            return [f"name {item.name} is unknown"]
        return []


@dataclass
class RollingAuditCheckpointMaximumRangeRule:
    min: float
    max: float

    def check(self, item: RollingAuditCheckpoint) -> list[str]:
        value = item.maximum
        if value < self.min or value > self.max:
            return [f"maximum {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class RollingAuditCheckpointJobIdLengthRule:
    max_length: int

    def check(self, item: RollingAuditCheckpoint) -> list[str]:
        size = len(item.job_id)
        if size > self.max_length:
            return [f"job id is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class RollingAuditCheckpointRequiredChannelRule:
    message: str

    def check(self, item: RollingAuditCheckpoint) -> list[str]:
        if item.channel.strip() == "":
            return [self.message]
        return []


@dataclass
class RollingAuditCheckpointCodeLengthRule:
    max_length: int

    def check(self, item: RollingAuditCheckpoint) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class RollingAuditCheckpointValidator:
    """Runs every rule of a rolling audit checkpoint."""

    rules: list[RollingAuditCheckpointRule]

    def validate(self, item: RollingAuditCheckpoint) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: RollingAuditCheckpoint) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[RollingAuditCheckpoint]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_rolling_audit_checkpoint_validator() -> RollingAuditCheckpointValidator:
    return RollingAuditCheckpointValidator(
        rules=[RollingAuditCheckpointChannelLengthRule(max_length=16), RollingAuditCheckpointAllowedNameRule(allowed=["rolling", "pending", "lenient"]), RollingAuditCheckpointMaximumRangeRule(min=6.9, max=1950.5), RollingAuditCheckpointJobIdLengthRule(max_length=255), RollingAuditCheckpointRequiredChannelRule(message="rolling audit checkpoint needs this field"), RollingAuditCheckpointCodeLengthRule(max_length=80)],
    )


class RollingAuditCheckpointStore(Protocol):
    """Keeps rolling audit checkpoints by code."""

    def find(self, code: str) -> RollingAuditCheckpoint | None: ...

    def save(self, item: RollingAuditCheckpoint) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[RollingAuditCheckpoint]: ...


@dataclass
class MemoryRollingAuditCheckpointStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, RollingAuditCheckpoint]
    order: list[str]

    def find(self, code: str) -> RollingAuditCheckpoint | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: RollingAuditCheckpoint) -> None:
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

    def list(self) -> list[RollingAuditCheckpoint]:
        out: list[RollingAuditCheckpoint] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_rolling_audit_checkpoint_store() -> RollingAuditCheckpointStore:
    return MemoryRollingAuditCheckpointStore(items={}, order=[])


@dataclass
class CachedRollingAuditCheckpointStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryRollingAuditCheckpointStore
    entries: dict[str, RollingAuditCheckpoint]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> RollingAuditCheckpoint | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> RollingAuditCheckpoint | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: RollingAuditCheckpoint) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[RollingAuditCheckpoint]:
        return self.inner.list()


def new_cached_rolling_audit_checkpoint_store(
    inner: MemoryRollingAuditCheckpointStore,
    ttl: int,
    clock: Clock,
) -> RollingAuditCheckpointStore:
    return CachedRollingAuditCheckpointStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class RollingAuditCheckpointQuery:
    """Selects rolling audit checkpoints. Empty fields match all."""

    channel: str
    min_maximum: float
    statuses: list[str]
    limit: int

    def matches(self, item: RollingAuditCheckpoint) -> bool:
        if self.channel != "" and normalize(item.channel) != normalize(self.channel):
            return False
        if item.maximum < self.min_maximum:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[RollingAuditCheckpoint]) -> list[RollingAuditCheckpoint]:
        matched: list[RollingAuditCheckpoint] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_rolling_audit_checkpoints(
    store: RollingAuditCheckpointStore,
    query: RollingAuditCheckpointQuery,
) -> list[RollingAuditCheckpoint]:
    return query.apply(store.list())


@dataclass
class RollingAuditCheckpointView:
    """How screens and exports show a rolling audit checkpoint."""

    code: str
    name_text: str
    job_id_text: str
    channel: str
    label: str
    maximum_text: str
    partition_text: str
    status_label: str


def to_rolling_audit_checkpoint_view(item: RollingAuditCheckpoint) -> RollingAuditCheckpointView:
    return RollingAuditCheckpointView(
        code=item.code,
        name_text=truncate(item.name, 80),
        job_id_text=item.job_id,
        channel=truncate(item.channel, 64),
        label=item.label,
        maximum_text=format(item.maximum, ".2f"),
        partition_text=item.partition,
        status_label=f"{item.status}".upper(),
    )


def to_rolling_audit_checkpoint_views(items: list[RollingAuditCheckpoint]) -> list[RollingAuditCheckpointView]:
    views: list[RollingAuditCheckpointView] = []
    for item in items:
        views.append(to_rolling_audit_checkpoint_view(item))
    return views


def sum_rolling_audit_checkpoint_view(view: RollingAuditCheckpointView) -> float:
    parsed_maximum = float(view.maximum_text)
    return parsed_maximum


@dataclass
class RollingAuditCheckpointManager:
    """Moves rolling audit checkpoints through their life cycle and keeps a journal of what it did."""

    store: RollingAuditCheckpointStore
    validator: RollingAuditCheckpointValidator
    clock: Clock
    journal: list[str]

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def start(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"rolling audit checkpoint {code} not found")
        self.validator.require_valid(item)
        item.move_to(RollingAuditCheckpointStatus.VALIDATED)
        self.store.save(item)
        self._note(f"{code} is validated")

    def close(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"rolling audit checkpoint {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(RollingAuditCheckpointStatus.RETIRED)
        self.store.save(item)
        self._note(f"{code} is retired: {reason}")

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


def new_rolling_audit_checkpoint_manager(
    store: RollingAuditCheckpointStore,
    clock: Clock,
) -> RollingAuditCheckpointManager:
    return RollingAuditCheckpointManager(
        store=store,
        validator=default_rolling_audit_checkpoint_validator(),
        clock=clock,
        journal=[],
    )


def rolling_audit_checkpoint_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 60:
        return 0
    return span // 3600


def rolling_audit_checkpoint_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 10)) * 1.05
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def rolling_audit_checkpoint_bucket(value: float) -> str:
    lower = round_to(value - 25.0, 50.0)
    return f"{lower}-{lower + 50.0}"


def rolling_audit_checkpoint_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 66691.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 66691.0:
            break
        spent += amount
        accepted += 1
    return accepted

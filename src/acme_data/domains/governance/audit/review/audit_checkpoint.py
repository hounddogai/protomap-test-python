"""Audit checkpoints: the record, its validation rules, stores, views, reports, workflow, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take, unique_strings
from acme_data.kit.numbers import clamp, percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class AuditCheckpointStatus(StrEnum):
    """Where a audit checkpoint is in its life cycle."""

    IDLE = "idle"
    WARMING = "warming"
    READY = "ready"
    DRAINING = "draining"
    STOPPED = "stopped"


@dataclass
class AuditCheckpoint:
    """One audit checkpoint, with what the planners need to act on it."""

    code: str
    name: str
    external_ref: str
    attempts: int
    margin: float
    column: str
    window_days: int
    feature_name: str
    limit: int
    status: AuditCheckpointStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case AuditCheckpointStatus.STOPPED:
                return True
        return False

    def can_move_to(self, next_: AuditCheckpointStatus) -> bool:
        match self.status:
            case AuditCheckpointStatus.IDLE:
                match next_:
                    case AuditCheckpointStatus.WARMING | AuditCheckpointStatus.STOPPED:
                        return True
                return False
            case AuditCheckpointStatus.WARMING:
                return next_ == AuditCheckpointStatus.STOPPED
            case AuditCheckpointStatus.READY:
                match next_:
                    case AuditCheckpointStatus.DRAINING | AuditCheckpointStatus.STOPPED:
                        return True
                return False
            case AuditCheckpointStatus.DRAINING:
                match next_:
                    case AuditCheckpointStatus.STOPPED:
                        return True
                return False
        return False

    def move_to(self, next_: AuditCheckpointStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"audit checkpoint {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code} ({self.name})"

    def projected_total(self) -> float:
        return round(float(self.attempts) + float(self.window_days), 2)

    def copy(self) -> AuditCheckpoint:
        return AuditCheckpoint(
            code=self.code,
            name=self.name,
            external_ref=self.external_ref,
            attempts=self.attempts,
            margin=self.margin,
            column=self.column,
            window_days=self.window_days,
            feature_name=self.feature_name,
            limit=self.limit,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.name)


def new_audit_checkpoint(code: str, name: str) -> AuditCheckpoint:
    """Starts a audit checkpoint in status idle."""
    return AuditCheckpoint(
        code=code,
        name=name,
        external_ref="",
        attempts=0,
        margin=0.0,
        column="",
        window_days=0,
        feature_name="",
        limit=0,
        status=AuditCheckpointStatus.IDLE,
    )


class AuditCheckpointRule(Protocol):
    """A rule a audit checkpoint must pass. Check returns its problems, or none."""

    def check(self, item: AuditCheckpoint) -> list[str]: ...


@dataclass
class AuditCheckpointCodePrefixRule:
    prefix: str

    def check(self, item: AuditCheckpoint) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class AuditCheckpointRequiredColumnRule:
    message: str

    def check(self, item: AuditCheckpoint) -> list[str]:
        if item.column.strip() == "":
            return [self.message]
        return []


@dataclass
class AuditCheckpointAllowedColumnRule:
    allowed: list[str]

    def check(self, item: AuditCheckpoint) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.column) in self.allowed:
            return [f"column {item.column} is stale"]
        return []


@dataclass
class AuditCheckpointRequiredExternalRefRule:
    message: str

    def check(self, item: AuditCheckpoint) -> list[str]:
        if item.external_ref.strip() == "":
            return [self.message]
        return []


@dataclass
class AuditCheckpointValidator:
    """Runs every rule of a audit checkpoint."""

    rules: list[AuditCheckpointRule]

    def validate(self, item: AuditCheckpoint) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: AuditCheckpoint) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[AuditCheckpoint]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_audit_checkpoint_validator() -> AuditCheckpointValidator:
    return AuditCheckpointValidator(
        rules=[AuditCheckpointCodePrefixRule(prefix="Q"), AuditCheckpointRequiredColumnRule(message="audit checkpoint needs a value"), AuditCheckpointAllowedColumnRule(allowed=["manual", "manual"]), AuditCheckpointRequiredExternalRefRule(message="audit checkpoint needs a value")],
    )


class AuditCheckpointStore(Protocol):
    """Keeps audit checkpoints by code."""

    def find(self, code: str) -> AuditCheckpoint | None: ...

    def save(self, item: AuditCheckpoint) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[AuditCheckpoint]: ...


@dataclass
class MemoryAuditCheckpointStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, AuditCheckpoint]
    order: list[str]

    def find(self, code: str) -> AuditCheckpoint | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: AuditCheckpoint) -> None:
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

    def list(self) -> list[AuditCheckpoint]:
        out: list[AuditCheckpoint] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_audit_checkpoint_store() -> AuditCheckpointStore:
    return MemoryAuditCheckpointStore(items={}, order=[])


@dataclass
class CachedAuditCheckpointStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryAuditCheckpointStore
    entries: dict[str, AuditCheckpoint]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> AuditCheckpoint | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> AuditCheckpoint | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: AuditCheckpoint) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[AuditCheckpoint]:
        return self.inner.list()


def new_cached_audit_checkpoint_store(
    inner: MemoryAuditCheckpointStore,
    ttl: int,
    clock: Clock,
) -> AuditCheckpointStore:
    return CachedAuditCheckpointStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class AuditCheckpointQuery:
    """Selects audit checkpoints. Empty fields match all."""

    name: str
    min_limit: int
    statuses: list[str]
    limit: int

    def matches(self, item: AuditCheckpoint) -> bool:
        if self.name != "" and normalize(item.name) != normalize(self.name):
            return False
        if item.limit < self.min_limit:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[AuditCheckpoint]) -> list[AuditCheckpoint]:
        matched: list[AuditCheckpoint] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_audit_checkpoints(store: AuditCheckpointStore, query: AuditCheckpointQuery) -> list[AuditCheckpoint]:
    return query.apply(store.list())


@dataclass
class AuditCheckpointView:
    """How screens and exports show a audit checkpoint."""

    code_text: str
    name: str
    external_ref: str
    attempts: str
    margin_text: str
    column: str
    window_days: str
    feature_name: str
    limit: str
    status_label: str


def to_audit_checkpoint_view(item: AuditCheckpoint) -> AuditCheckpointView:
    return AuditCheckpointView(
        code_text=item.code,
        name=truncate(item.name, 40),
        external_ref=truncate(item.external_ref, 40),
        attempts=str(item.attempts),
        margin_text=format(item.margin, ".2f"),
        column=item.column,
        window_days=str(item.window_days),
        feature_name=item.feature_name,
        limit=str(item.limit),
        status_label=f"{item.status}".upper(),
    )


def to_audit_checkpoint_views(items: list[AuditCheckpoint]) -> list[AuditCheckpointView]:
    views: list[AuditCheckpointView] = []
    for item in items:
        views.append(to_audit_checkpoint_view(item))
    return views


def sum_audit_checkpoint_view(view: AuditCheckpointView) -> float:
    parsed_attempts = int(view.attempts)
    parsed_margin = float(view.margin_text)
    parsed_window_days = int(view.window_days)
    return float(parsed_attempts) + parsed_margin + float(parsed_window_days)


@dataclass
class AuditCheckpointReport:
    """Totals of audit checkpoints by name."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["name", "count", "total", "share"])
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


def build_audit_checkpoint_report(title: str, items: list[AuditCheckpoint], clock: Clock) -> AuditCheckpointReport:
    groups: dict[str, list[AuditCheckpoint]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[AuditCheckpoint] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.projected_total()), 2)
        counts[key] = len(members)
    return AuditCheckpointReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class AuditCheckpointWorkflow:
    """Moves audit checkpoints through their life cycle and keeps a journal of what it did."""

    store: AuditCheckpointStore
    validator: AuditCheckpointValidator
    clock: Clock
    journal: list[str]

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def advance(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"audit checkpoint {code} not found")
        self.validator.require_valid(item)
        item.move_to(AuditCheckpointStatus.WARMING)
        self.store.save(item)
        self._note(f"{code} is warming")

    def complete(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"audit checkpoint {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(AuditCheckpointStatus.STOPPED)
        self.store.save(item)
        self._note(f"{code} is stopped: {reason}")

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


def new_audit_checkpoint_workflow(store: AuditCheckpointStore, clock: Clock) -> AuditCheckpointWorkflow:
    return AuditCheckpointWorkflow(
        store=store,
        validator=default_audit_checkpoint_validator(),
        clock=clock,
        journal=[],
    )


def audit_checkpoint_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 900:
        return 0
    return span // 60


def audit_checkpoint_bucket(value: float) -> str:
    lower = round_to(value - 25.0, 50.0)
    return f"{lower}-{lower + 50.0}"


def audit_checkpoint_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 5)) * 0.46
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def merge_audit_checkpoint_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)

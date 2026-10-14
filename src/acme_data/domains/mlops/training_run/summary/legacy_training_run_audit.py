"""Legacy training run audits: the record, its validation rules, stores, reports, workflow, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take, unique_strings
from acme_data.kit.numbers import percent
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class LegacyTrainingRunAuditStatus(StrEnum):
    """Where a legacy training run audit is in its life cycle."""

    DRAFT = "draft"
    PENDING = "pending"
    ACTIVE = "active"
    SUSPENDED = "suspended"
    CLOSED = "closed"


@dataclass
class LegacyTrainingRunAudit:
    """One legacy training run audit, with what the planners need to act on it."""

    code: str
    title: str
    margin: float
    model_id: str
    sequence: int
    batch_size: int
    source: str
    bytes_scanned: int
    ratio: float
    status: LegacyTrainingRunAuditStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case LegacyTrainingRunAuditStatus.CLOSED:
                return True
        return False

    def can_move_to(self, next_: LegacyTrainingRunAuditStatus) -> bool:
        match self.status:
            case LegacyTrainingRunAuditStatus.DRAFT:
                return next_ == LegacyTrainingRunAuditStatus.SUSPENDED or next_ == LegacyTrainingRunAuditStatus.CLOSED
            case LegacyTrainingRunAuditStatus.PENDING:
                return next_ == LegacyTrainingRunAuditStatus.ACTIVE
            case LegacyTrainingRunAuditStatus.ACTIVE:
                match next_:
                    case LegacyTrainingRunAuditStatus.SUSPENDED | LegacyTrainingRunAuditStatus.CLOSED:
                        return True
                return False
            case LegacyTrainingRunAuditStatus.SUSPENDED:
                return next_ == LegacyTrainingRunAuditStatus.CLOSED
        return False

    def move_to(self, next_: LegacyTrainingRunAuditStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"legacy training run audit {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code}: {self.title}"

    def weighted_total(self) -> float:
        return round(self.margin * float(self.batch_size), 2)

    def copy(self) -> LegacyTrainingRunAudit:
        return LegacyTrainingRunAudit(
            code=self.code,
            title=self.title,
            margin=self.margin,
            model_id=self.model_id,
            sequence=self.sequence,
            batch_size=self.batch_size,
            source=self.source,
            bytes_scanned=self.bytes_scanned,
            ratio=self.ratio,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.source)


def new_legacy_training_run_audit(code: str, title: str) -> LegacyTrainingRunAudit:
    """Starts a legacy training run audit in status draft."""
    return LegacyTrainingRunAudit(
        code=code,
        title=title,
        margin=0.0,
        model_id="",
        sequence=0,
        batch_size=0,
        source="",
        bytes_scanned=0,
        ratio=0.0,
        status=LegacyTrainingRunAuditStatus.DRAFT,
    )


class LegacyTrainingRunAuditRule(Protocol):
    """A rule a legacy training run audit must pass. Check returns its problems, or none."""

    def check(self, item: LegacyTrainingRunAudit) -> list[str]: ...


@dataclass
class LegacyTrainingRunAuditBytesScannedRangeRule:
    min: int
    max: int

    def check(self, item: LegacyTrainingRunAudit) -> list[str]:
        value = item.bytes_scanned
        if value < self.min or value > self.max:
            return [f"bytes scanned {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class LegacyTrainingRunAuditMarginRangeRule:
    min: float
    max: float

    def check(self, item: LegacyTrainingRunAudit) -> list[str]:
        value = item.margin
        problems: list[str] = []
        if value < self.min:
            problems.append(f"margin {value} is below {self.min}")
        if value > self.max:
            problems.append(f"margin {value} is above {self.max}")
        return problems


@dataclass
class LegacyTrainingRunAuditRequiredTitleRule:
    message: str

    def check(self, item: LegacyTrainingRunAudit) -> list[str]:
        if item.title.strip() == "":
            return [self.message]
        return []


@dataclass
class LegacyTrainingRunAuditRequiredModelIdRule:
    message: str

    def check(self, item: LegacyTrainingRunAudit) -> list[str]:
        if item.model_id.strip() == "":
            return [self.message]
        return []


@dataclass
class LegacyTrainingRunAuditSourceLengthRule:
    max_length: int

    def check(self, item: LegacyTrainingRunAudit) -> list[str]:
        size = len(item.source)
        if size > self.max_length:
            return [f"source is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class LegacyTrainingRunAuditValidator:
    """Runs every rule of a legacy training run audit."""

    rules: list[LegacyTrainingRunAuditRule]

    def validate(self, item: LegacyTrainingRunAudit) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: LegacyTrainingRunAudit) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[LegacyTrainingRunAudit]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_legacy_training_run_audit_validator() -> LegacyTrainingRunAuditValidator:
    return LegacyTrainingRunAuditValidator(
        rules=[LegacyTrainingRunAuditBytesScannedRangeRule(min=120, max=1000), LegacyTrainingRunAuditMarginRangeRule(min=1.2, max=1950.6), LegacyTrainingRunAuditRequiredTitleRule(message="legacy training run audit needs this field"), LegacyTrainingRunAuditRequiredModelIdRule(message="legacy training run audit needs this field"), LegacyTrainingRunAuditSourceLengthRule(max_length=80)],
    )


class LegacyTrainingRunAuditStore(Protocol):
    """Keeps legacy training run audits by code."""

    def find(self, code: str) -> LegacyTrainingRunAudit | None: ...

    def save(self, item: LegacyTrainingRunAudit) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[LegacyTrainingRunAudit]: ...


@dataclass
class MemoryLegacyTrainingRunAuditStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, LegacyTrainingRunAudit]
    order: list[str]

    def find(self, code: str) -> LegacyTrainingRunAudit | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: LegacyTrainingRunAudit) -> None:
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

    def list(self) -> list[LegacyTrainingRunAudit]:
        out: list[LegacyTrainingRunAudit] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_legacy_training_run_audit_store() -> LegacyTrainingRunAuditStore:
    return MemoryLegacyTrainingRunAuditStore(items={}, order=[])


@dataclass
class CachedLegacyTrainingRunAuditStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryLegacyTrainingRunAuditStore
    entries: dict[str, LegacyTrainingRunAudit]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> LegacyTrainingRunAudit | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> LegacyTrainingRunAudit | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: LegacyTrainingRunAudit) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[LegacyTrainingRunAudit]:
        return self.inner.list()


def new_cached_legacy_training_run_audit_store(
    inner: MemoryLegacyTrainingRunAuditStore,
    ttl: int,
    clock: Clock,
) -> LegacyTrainingRunAuditStore:
    return CachedLegacyTrainingRunAuditStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class LegacyTrainingRunAuditQuery:
    """Selects legacy training run audits. Empty fields match all."""

    source: str
    min_batch_size: int
    statuses: list[str]
    limit: int

    def matches(self, item: LegacyTrainingRunAudit) -> bool:
        if self.source != "" and normalize(item.source) != normalize(self.source):
            return False
        if item.batch_size < self.min_batch_size:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[LegacyTrainingRunAudit]) -> list[LegacyTrainingRunAudit]:
        matched: list[LegacyTrainingRunAudit] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_legacy_training_run_audits(
    store: LegacyTrainingRunAuditStore,
    query: LegacyTrainingRunAuditQuery,
) -> list[LegacyTrainingRunAudit]:
    return query.apply(store.list())


@dataclass
class LegacyTrainingRunAuditReport:
    """Totals of legacy training run audits by source."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["source", "count", "total", "share"])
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


def build_legacy_training_run_audit_report(
    title: str,
    items: list[LegacyTrainingRunAudit],
    clock: Clock,
) -> LegacyTrainingRunAuditReport:
    groups: dict[str, list[LegacyTrainingRunAudit]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[LegacyTrainingRunAudit] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.weighted_total()), 2)
        counts[key] = len(members)
    return LegacyTrainingRunAuditReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class LegacyTrainingRunAuditWorkflow:
    """Moves legacy training run audits through their life cycle and keeps a journal of what it did."""

    store: LegacyTrainingRunAuditStore
    validator: LegacyTrainingRunAuditValidator
    clock: Clock
    journal: list[str]

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def start(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"legacy training run audit {code} not found")
        self.validator.require_valid(item)
        item.move_to(LegacyTrainingRunAuditStatus.PENDING)
        self.store.save(item)
        self._note(f"{code} is pending")

    def retire(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"legacy training run audit {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(LegacyTrainingRunAuditStatus.CLOSED)
        self.store.save(item)
        self._note(f"{code} is closed: {reason}")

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


def new_legacy_training_run_audit_workflow(
    store: LegacyTrainingRunAuditStore,
    clock: Clock,
) -> LegacyTrainingRunAuditWorkflow:
    return LegacyTrainingRunAuditWorkflow(
        store=store,
        validator=default_legacy_training_run_audit_validator(),
        clock=clock,
        journal=[],
    )


def legacy_training_run_audit_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 93342.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 93342.0:
            break
        spent += amount
        accepted += 1
    return accepted


def merge_legacy_training_run_audit_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)

"""Guardrail checkpoints: the record, its validation rules, stores, reports, workflow, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take
from acme_data.kit.numbers import percent
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class GuardrailCheckpointStatus(StrEnum):
    """Where a guardrail checkpoint is in its life cycle."""

    OPEN = "open"
    IN_REVIEW = "in_review"
    RESOLVED = "resolved"
    REOPENED = "reopened"
    ARCHIVED = "archived"


@dataclass
class GuardrailCheckpoint:
    """A guardrail checkpoint. Its code is unique within a tenant."""

    code: str
    name: str
    quantity: int
    accuracy: float
    job_id: str
    approved: bool
    owner_team: str
    label: str
    watermark: int
    discount: float
    status: GuardrailCheckpointStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case GuardrailCheckpointStatus.ARCHIVED:
                return True
        return False

    def can_move_to(self, next_: GuardrailCheckpointStatus) -> bool:
        match self.status:
            case GuardrailCheckpointStatus.OPEN:
                match next_:
                    case GuardrailCheckpointStatus.RESOLVED | GuardrailCheckpointStatus.ARCHIVED:
                        return True
                return False
            case GuardrailCheckpointStatus.IN_REVIEW:
                match next_:
                    case GuardrailCheckpointStatus.ARCHIVED:
                        return True
                return False
            case GuardrailCheckpointStatus.RESOLVED:
                match next_:
                    case GuardrailCheckpointStatus.ARCHIVED:
                        return True
                return False
            case GuardrailCheckpointStatus.REOPENED:
                return next_ == GuardrailCheckpointStatus.ARCHIVED
        return False

    def move_to(self, next_: GuardrailCheckpointStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"guardrail checkpoint {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{self.code} / {self.name}"

    def adjusted_exposure(self) -> float:
        return round(float(self.watermark) - float(self.quantity), 2)

    def copy(self) -> GuardrailCheckpoint:
        return GuardrailCheckpoint(
            code=self.code,
            name=self.name,
            quantity=self.quantity,
            accuracy=self.accuracy,
            job_id=self.job_id,
            approved=self.approved,
            owner_team=self.owner_team,
            label=self.label,
            watermark=self.watermark,
            discount=self.discount,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.owner_team)


def new_guardrail_checkpoint(code: str, name: str) -> GuardrailCheckpoint:
    """Starts a guardrail checkpoint in status open."""
    return GuardrailCheckpoint(
        code=code,
        name=name,
        quantity=0,
        accuracy=0.0,
        job_id="",
        approved=False,
        owner_team="",
        label="",
        watermark=0,
        discount=0.0,
        status=GuardrailCheckpointStatus.OPEN,
    )


class GuardrailCheckpointRule(Protocol):
    """A rule a guardrail checkpoint must pass. Check returns its problems, or none."""

    def check(self, item: GuardrailCheckpoint) -> list[str]: ...


@dataclass
class GuardrailCheckpointAccuracyRangeRule:
    min: float
    max: float

    def check(self, item: GuardrailCheckpoint) -> list[str]:
        value = item.accuracy
        problems: list[str] = []
        if value < self.min:
            problems.append(f"accuracy {value} is below {self.min}")
        if value > self.max:
            problems.append(f"accuracy {value} is above {self.max}")
        return problems


@dataclass
class GuardrailCheckpointJobIdLengthRule:
    max_length: int

    def check(self, item: GuardrailCheckpoint) -> list[str]:
        size = len(item.job_id)
        if size > self.max_length:
            return [f"job id is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class GuardrailCheckpointRequiredNameRule:
    message: str

    def check(self, item: GuardrailCheckpoint) -> list[str]:
        if item.name.strip() == "":
            return [self.message]
        return []


@dataclass
class GuardrailCheckpointRequiredJobIdRule:
    message: str

    def check(self, item: GuardrailCheckpoint) -> list[str]:
        if item.job_id.strip() == "":
            return [self.message]
        return []


@dataclass
class GuardrailCheckpointWatermarkRangeRule:
    min: int
    max: int

    def check(self, item: GuardrailCheckpoint) -> list[str]:
        value = item.watermark
        problems: list[str] = []
        if value < self.min:
            problems.append(f"watermark {value} is below {self.min}")
        if value > self.max:
            problems.append(f"watermark {value} is above {self.max}")
        return problems


@dataclass
class GuardrailCheckpointValidator:
    """Runs every rule of a guardrail checkpoint."""

    rules: list[GuardrailCheckpointRule]

    def validate(self, item: GuardrailCheckpoint) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: GuardrailCheckpoint) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[GuardrailCheckpoint]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_guardrail_checkpoint_validator() -> GuardrailCheckpointValidator:
    return GuardrailCheckpointValidator(
        rules=[GuardrailCheckpointAccuracyRangeRule(min=5.0, max=1928.6), GuardrailCheckpointJobIdLengthRule(max_length=16), GuardrailCheckpointRequiredNameRule(message="guardrail checkpoint needs an entry"), GuardrailCheckpointRequiredJobIdRule(message="guardrail checkpoint needs a value"), GuardrailCheckpointWatermarkRangeRule(min=32, max=80)],
    )


class GuardrailCheckpointStore(Protocol):
    """Keeps guardrail checkpoints by code."""

    def find(self, code: str) -> GuardrailCheckpoint | None: ...

    def save(self, item: GuardrailCheckpoint) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[GuardrailCheckpoint]: ...


@dataclass
class MemoryGuardrailCheckpointStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, GuardrailCheckpoint]
    order: list[str]

    def find(self, code: str) -> GuardrailCheckpoint | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: GuardrailCheckpoint) -> None:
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

    def list(self) -> list[GuardrailCheckpoint]:
        out: list[GuardrailCheckpoint] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_guardrail_checkpoint_store() -> GuardrailCheckpointStore:
    return MemoryGuardrailCheckpointStore(items={}, order=[])


@dataclass
class CachedGuardrailCheckpointStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryGuardrailCheckpointStore
    entries: dict[str, GuardrailCheckpoint]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> GuardrailCheckpoint | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> GuardrailCheckpoint | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: GuardrailCheckpoint) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[GuardrailCheckpoint]:
        return self.inner.list()


def new_cached_guardrail_checkpoint_store(
    inner: MemoryGuardrailCheckpointStore,
    ttl: int,
    clock: Clock,
) -> GuardrailCheckpointStore:
    return CachedGuardrailCheckpointStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class GuardrailCheckpointQuery:
    """Selects guardrail checkpoints. Empty fields match all."""

    owner_team: str
    min_accuracy: float
    statuses: list[str]
    limit: int

    def matches(self, item: GuardrailCheckpoint) -> bool:
        if self.owner_team != "" and normalize(item.owner_team) != normalize(self.owner_team):
            return False
        if item.accuracy < self.min_accuracy:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[GuardrailCheckpoint]) -> list[GuardrailCheckpoint]:
        matched: list[GuardrailCheckpoint] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_guardrail_checkpoints(
    store: GuardrailCheckpointStore,
    query: GuardrailCheckpointQuery,
) -> list[GuardrailCheckpoint]:
    return query.apply(store.list())


@dataclass
class GuardrailCheckpointReport:
    """Totals of guardrail checkpoints by owner team."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["owner team", "count", "total", "share"])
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


def build_guardrail_checkpoint_report(
    title: str,
    items: list[GuardrailCheckpoint],
    clock: Clock,
) -> GuardrailCheckpointReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        if item.is_terminal():
            continue
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.adjusted_exposure()
        counts[key] = counts.get(key, 0) + 1
    return GuardrailCheckpointReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class GuardrailCheckpointWorkflow:
    """Moves guardrail checkpoints through their life cycle and keeps a journal of what it did."""

    store: GuardrailCheckpointStore
    validator: GuardrailCheckpointValidator
    clock: Clock
    journal: list[str]

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def open(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"guardrail checkpoint {code} not found")
        self.validator.require_valid(item)
        item.move_to(GuardrailCheckpointStatus.IN_REVIEW)
        self.store.save(item)
        self._note(f"{code} is in review")

    def complete(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"guardrail checkpoint {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(GuardrailCheckpointStatus.ARCHIVED)
        self.store.save(item)
        self._note(f"{code} is archived: {reason}")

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


def new_guardrail_checkpoint_workflow(store: GuardrailCheckpointStore, clock: Clock) -> GuardrailCheckpointWorkflow:
    return GuardrailCheckpointWorkflow(
        store=store,
        validator=default_guardrail_checkpoint_validator(),
        clock=clock,
        journal=[],
    )


def normalize_guardrail_checkpoint_code(code: str) -> str:
    """Puts a guardrail checkpoint code in its canonical GC- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("GC-"):
        return clean
    return f"GC-{clean.replace(' ', '-')}"


def guardrail_checkpoint_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 60:
        return 0
    return span // 86400

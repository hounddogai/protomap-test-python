"""Glossary term batches: the record, its validation rules, stores, reports, workflow, policies, and what it derives
from other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.catalogops.steward.notice.steward_audit import StewardAudit
from acme_data.domains.catalogops.steward.notice.steward_notice import normalize_steward_notice_code
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take, unique_strings
from acme_data.kit.numbers import percent
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class GlossaryTermBatchStatus(StrEnum):
    """Where a glossary term batch is in its life cycle."""

    OPEN = "open"
    IN_REVIEW = "in_review"
    RESOLVED = "resolved"
    REOPENED = "reopened"
    ARCHIVED = "archived"


@dataclass
class GlossaryTermBatch:
    """The record of a glossary term batch and its current status."""

    code: str
    name: str
    schema_version: int
    accuracy: float
    partition: str
    duration_minutes: int
    attempts: int
    status: GlossaryTermBatchStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case GlossaryTermBatchStatus.ARCHIVED:
                return True
        return False

    def can_move_to(self, next_: GlossaryTermBatchStatus) -> bool:
        match self.status:
            case GlossaryTermBatchStatus.OPEN:
                match next_:
                    case GlossaryTermBatchStatus.RESOLVED | GlossaryTermBatchStatus.ARCHIVED:
                        return True
                return False
            case GlossaryTermBatchStatus.IN_REVIEW:
                return next_ == GlossaryTermBatchStatus.RESOLVED or next_ == GlossaryTermBatchStatus.ARCHIVED
            case GlossaryTermBatchStatus.RESOLVED:
                match next_:
                    case GlossaryTermBatchStatus.ARCHIVED:
                        return True
                return False
            case GlossaryTermBatchStatus.REOPENED:
                return next_ == GlossaryTermBatchStatus.ARCHIVED
        return False

    def move_to(self, next_: GlossaryTermBatchStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"glossary term batch {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.schema_version += 1

    def label(self) -> str:
        return f"{self.code} / {self.name}"

    def weighted_load(self) -> float:
        return round(float(self.duration_minutes) * float(self.attempts), 2)

    def copy(self) -> GlossaryTermBatch:
        return GlossaryTermBatch(
            code=self.code,
            name=self.name,
            schema_version=self.schema_version,
            accuracy=self.accuracy,
            partition=self.partition,
            duration_minutes=self.duration_minutes,
            attempts=self.attempts,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.name)


def new_glossary_term_batch(code: str, name: str) -> GlossaryTermBatch:
    """Starts a glossary term batch in status open."""
    return GlossaryTermBatch(
        code=code,
        name=name,
        schema_version=0,
        accuracy=0.0,
        partition="",
        duration_minutes=0,
        attempts=0,
        status=GlossaryTermBatchStatus.OPEN,
    )


class GlossaryTermBatchRule(Protocol):
    """A rule a glossary term batch must pass. Check returns its problems, or none."""

    def check(self, item: GlossaryTermBatch) -> list[str]: ...


@dataclass
class GlossaryTermBatchAttemptsRangeRule:
    min: int
    max: int

    def check(self, item: GlossaryTermBatch) -> list[str]:
        value = item.attempts
        if value < self.min or value > self.max:
            return [f"attempts {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class GlossaryTermBatchCodePrefixRule:
    prefix: str

    def check(self, item: GlossaryTermBatch) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class GlossaryTermBatchCodeLengthRule:
    max_length: int

    def check(self, item: GlossaryTermBatch) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class GlossaryTermBatchValidator:
    """Runs every rule of a glossary term batch."""

    rules: list[GlossaryTermBatchRule]

    def validate(self, item: GlossaryTermBatch) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: GlossaryTermBatch) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[GlossaryTermBatch]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_glossary_term_batch_validator() -> GlossaryTermBatchValidator:
    return GlossaryTermBatchValidator(
        rules=[GlossaryTermBatchAttemptsRangeRule(min=64, max=255), GlossaryTermBatchCodePrefixRule(prefix="REF"), GlossaryTermBatchCodeLengthRule(max_length=64)],
    )


class GlossaryTermBatchStore(Protocol):
    """Keeps glossary term batches by code."""

    def find(self, code: str) -> GlossaryTermBatch | None: ...

    def save(self, item: GlossaryTermBatch) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[GlossaryTermBatch]: ...


@dataclass
class MemoryGlossaryTermBatchStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, GlossaryTermBatch]
    order: list[str]

    def find(self, code: str) -> GlossaryTermBatch | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: GlossaryTermBatch) -> None:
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

    def list(self) -> list[GlossaryTermBatch]:
        out: list[GlossaryTermBatch] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_glossary_term_batch_store() -> GlossaryTermBatchStore:
    return MemoryGlossaryTermBatchStore(items={}, order=[])


@dataclass
class CachedGlossaryTermBatchStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryGlossaryTermBatchStore
    entries: dict[str, GlossaryTermBatch]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> GlossaryTermBatch | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> GlossaryTermBatch | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: GlossaryTermBatch) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[GlossaryTermBatch]:
        return self.inner.list()


def new_cached_glossary_term_batch_store(
    inner: MemoryGlossaryTermBatchStore,
    ttl: int,
    clock: Clock,
) -> GlossaryTermBatchStore:
    return CachedGlossaryTermBatchStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class GlossaryTermBatchQuery:
    """Selects glossary term batches. Empty fields match all."""

    name: str
    min_duration_minutes: int
    statuses: list[str]
    limit: int

    def matches(self, item: GlossaryTermBatch) -> bool:
        if self.name != "" and normalize(item.name) != normalize(self.name):
            return False
        if item.duration_minutes < self.min_duration_minutes:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[GlossaryTermBatch]) -> list[GlossaryTermBatch]:
        matched: list[GlossaryTermBatch] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_glossary_term_batches(
    store: GlossaryTermBatchStore,
    query: GlossaryTermBatchQuery,
) -> list[GlossaryTermBatch]:
    return query.apply(store.list())


@dataclass
class GlossaryTermBatchReport:
    """Totals of glossary term batches by name."""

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


def build_glossary_term_batch_report(
    title: str,
    items: list[GlossaryTermBatch],
    clock: Clock,
) -> GlossaryTermBatchReport:
    groups: dict[str, list[GlossaryTermBatch]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[GlossaryTermBatch] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.weighted_load()), 2)
        counts[key] = len(members)
    return GlossaryTermBatchReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class GlossaryTermBatchManager:
    """Moves glossary term batches through their life cycle and keeps a journal of what it did."""

    store: GlossaryTermBatchStore
    validator: GlossaryTermBatchValidator
    clock: Clock
    journal: list[str]

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def submit(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"glossary term batch {code} not found")
        self.validator.require_valid(item)
        item.move_to(GlossaryTermBatchStatus.IN_REVIEW)
        self.store.save(item)
        self._note(f"{code} is in review")

    def close(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"glossary term batch {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(GlossaryTermBatchStatus.ARCHIVED)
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


def new_glossary_term_batch_manager(store: GlossaryTermBatchStore, clock: Clock) -> GlossaryTermBatchManager:
    return GlossaryTermBatchManager(
        store=store,
        validator=default_glossary_term_batch_validator(),
        clock=clock,
        journal=[],
    )


def glossary_term_batch_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 97983.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 97983.0:
            break
        spent += amount
        accepted += 1
    return accepted


def merge_glossary_term_batch_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def summarize_steward_audits_for_batch(items: list[StewardAudit]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.projected_total()
    return totals


def derive_glossary_term_batches_from_audit(items: list[StewardAudit]) -> list[GlossaryTermBatch]:
    out: list[GlossaryTermBatch] = []
    for item in items:
        derived = new_glossary_term_batch(item.code + "-copy", item.display_label())
        out.append(derived)
    return out


def reconcile_glossary_term_batch(item: GlossaryTermBatch) -> str:
    return normalize_steward_notice_code(item.code)

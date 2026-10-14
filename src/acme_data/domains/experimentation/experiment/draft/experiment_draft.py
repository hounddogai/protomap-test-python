"""Experiment drafts: the record, its validation rules, stores, reports, workflow, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take, unique_strings
from acme_data.kit.numbers import clamp, percent
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class ExperimentDraftStatus(StrEnum):
    """Where a experiment draft is in its life cycle."""

    PROPOSED = "proposed"
    APPROVED = "approved"
    REJECTED = "rejected"
    WITHDRAWN = "withdrawn"


@dataclass
class ExperimentDraft:
    """One experiment draft, with what the planners need to act on it."""

    code: str
    title: str
    floor_value: float
    unit: str
    notes: str
    cost: float
    status: ExperimentDraftStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ExperimentDraftStatus.WITHDRAWN:
                return True
        return False

    def can_move_to(self, next_: ExperimentDraftStatus) -> bool:
        match self.status:
            case ExperimentDraftStatus.PROPOSED:
                match next_:
                    case ExperimentDraftStatus.WITHDRAWN:
                        return True
                return False
            case ExperimentDraftStatus.APPROVED:
                return next_ == ExperimentDraftStatus.REJECTED
            case ExperimentDraftStatus.REJECTED:
                match next_:
                    case ExperimentDraftStatus.WITHDRAWN:
                        return True
                return False
        return False

    def move_to(self, next_: ExperimentDraftStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"experiment draft {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{'experiment draft'} {self.code}"

    def effective_volume(self) -> float:
        return round(self.cost - self.floor_value, 2)

    def copy(self) -> ExperimentDraft:
        return ExperimentDraft(
            code=self.code,
            title=self.title,
            floor_value=self.floor_value,
            unit=self.unit,
            notes=self.notes,
            cost=self.cost,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.unit)


def new_experiment_draft(code: str, title: str) -> ExperimentDraft:
    """Starts a experiment draft in status proposed."""
    return ExperimentDraft(
        code=code,
        title=title,
        floor_value=0.0,
        unit="",
        notes="",
        cost=0.0,
        status=ExperimentDraftStatus.PROPOSED,
    )


class ExperimentDraftRule(Protocol):
    """A rule a experiment draft must pass. Check returns its problems, or none."""

    def check(self, item: ExperimentDraft) -> list[str]: ...


@dataclass
class ExperimentDraftCodePrefixRule:
    prefix: str

    def check(self, item: ExperimentDraft) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class ExperimentDraftAllowedCodeRule:
    allowed: list[str]

    def check(self, item: ExperimentDraft) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.code) in self.allowed:
            return [f"code {item.code} is blocked"]
        return []


@dataclass
class ExperimentDraftRequiredNotesRule:
    message: str

    def check(self, item: ExperimentDraft) -> list[str]:
        if item.notes.strip() == "":
            return [self.message]
        return []


@dataclass
class ExperimentDraftFloorValueRangeRule:
    min: float
    max: float

    def check(self, item: ExperimentDraft) -> list[str]:
        value = item.floor_value
        if value < self.min or value > self.max:
            return [f"floor value {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class ExperimentDraftCostRangeRule:
    min: float
    max: float

    def check(self, item: ExperimentDraft) -> list[str]:
        value = item.cost
        if value < self.min or value > self.max:
            return [f"cost {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class ExperimentDraftValidator:
    """Runs every rule of a experiment draft."""

    rules: list[ExperimentDraftRule]

    def validate(self, item: ExperimentDraft) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: ExperimentDraft) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[ExperimentDraft]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_experiment_draft_validator() -> ExperimentDraftValidator:
    return ExperimentDraftValidator(
        rules=[ExperimentDraftCodePrefixRule(prefix="REF"), ExperimentDraftAllowedCodeRule(allowed=["rolling", "primary"]), ExperimentDraftRequiredNotesRule(message="experiment draft needs a value"), ExperimentDraftFloorValueRangeRule(min=6.9, max=1623.2), ExperimentDraftCostRangeRule(min=5.4, max=4535.0)],
    )


class ExperimentDraftStore(Protocol):
    """Keeps experiment drafts by code."""

    def find(self, code: str) -> ExperimentDraft | None: ...

    def save(self, item: ExperimentDraft) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[ExperimentDraft]: ...


@dataclass
class MemoryExperimentDraftStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, ExperimentDraft]
    order: list[str]

    def find(self, code: str) -> ExperimentDraft | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: ExperimentDraft) -> None:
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

    def list(self) -> list[ExperimentDraft]:
        out: list[ExperimentDraft] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_experiment_draft_store() -> ExperimentDraftStore:
    return MemoryExperimentDraftStore(items={}, order=[])


@dataclass
class CachedExperimentDraftStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryExperimentDraftStore
    entries: dict[str, ExperimentDraft]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> ExperimentDraft | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> ExperimentDraft | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: ExperimentDraft) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[ExperimentDraft]:
        return self.inner.list()


def new_cached_experiment_draft_store(
    inner: MemoryExperimentDraftStore,
    ttl: int,
    clock: Clock,
) -> ExperimentDraftStore:
    return CachedExperimentDraftStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class ExperimentDraftQuery:
    """Selects experiment drafts. Empty fields match all."""

    unit: str
    min_cost: float
    statuses: list[str]
    limit: int

    def matches(self, item: ExperimentDraft) -> bool:
        if self.unit != "" and normalize(item.unit) != normalize(self.unit):
            return False
        if item.cost < self.min_cost:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[ExperimentDraft]) -> list[ExperimentDraft]:
        matched: list[ExperimentDraft] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_experiment_drafts(store: ExperimentDraftStore, query: ExperimentDraftQuery) -> list[ExperimentDraft]:
    return query.apply(store.list())


@dataclass
class ExperimentDraftReport:
    """Totals of experiment drafts by unit."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["unit", "count", "total", "share"])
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


def build_experiment_draft_report(title: str, items: list[ExperimentDraft], clock: Clock) -> ExperimentDraftReport:
    groups: dict[str, list[ExperimentDraft]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[ExperimentDraft] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.effective_volume()), 2)
        counts[key] = len(members)
    return ExperimentDraftReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class ExperimentDraftDesk:
    """Moves experiment drafts through their life cycle and keeps a journal of what it did."""

    store: ExperimentDraftStore
    validator: ExperimentDraftValidator
    clock: Clock
    journal: list[str]

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def start(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"experiment draft {code} not found")
        self.validator.require_valid(item)
        item.move_to(ExperimentDraftStatus.APPROVED)
        self.store.save(item)
        self._note(f"{code} is approved")

    def close(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"experiment draft {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(ExperimentDraftStatus.WITHDRAWN)
        self.store.save(item)
        self._note(f"{code} is withdrawn: {reason}")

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


def new_experiment_draft_desk(store: ExperimentDraftStore, clock: Clock) -> ExperimentDraftDesk:
    return ExperimentDraftDesk(store=store, validator=default_experiment_draft_validator(), clock=clock, journal=[])


def experiment_draft_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 9)) * 2.89
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def merge_experiment_draft_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)

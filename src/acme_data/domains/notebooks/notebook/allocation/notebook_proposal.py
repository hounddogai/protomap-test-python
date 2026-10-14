"""Notebook proposals: the record, its validation rules, stores, reports, workflow, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take
from acme_data.kit.numbers import percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class NotebookProposalStatus(StrEnum):
    """Where a notebook proposal is in its life cycle."""

    OPEN = "open"
    IN_REVIEW = "in_review"
    RESOLVED = "resolved"
    REOPENED = "reopened"
    ARCHIVED = "archived"


@dataclass
class NotebookProposal:
    """The record of a notebook proposal and its current status."""

    code: str
    name: str
    title: str
    label: str
    region: str
    batch_size: int
    locale: str
    status: NotebookProposalStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case NotebookProposalStatus.ARCHIVED:
                return True
        return False

    def can_move_to(self, next_: NotebookProposalStatus) -> bool:
        match self.status:
            case NotebookProposalStatus.OPEN:
                match next_:
                    case NotebookProposalStatus.IN_REVIEW:
                        return True
                return False
            case NotebookProposalStatus.IN_REVIEW:
                match next_:
                    case NotebookProposalStatus.RESOLVED | NotebookProposalStatus.ARCHIVED:
                        return True
                return False
            case NotebookProposalStatus.RESOLVED:
                match next_:
                    case NotebookProposalStatus.REOPENED:
                        return True
                return False
            case NotebookProposalStatus.REOPENED:
                match next_:
                    case NotebookProposalStatus.ARCHIVED:
                        return True
                return False
        return False

    def move_to(self, next_: NotebookProposalStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"notebook proposal {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{self.code} / {self.name}"

    def measured_value(self) -> float:
        return float(self.batch_size)

    def copy(self) -> NotebookProposal:
        return NotebookProposal(
            code=self.code,
            name=self.name,
            title=self.title,
            label=self.label,
            region=self.region,
            batch_size=self.batch_size,
            locale=self.locale,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.region)


def new_notebook_proposal(code: str, name: str) -> NotebookProposal:
    """Starts a notebook proposal in status open."""
    return NotebookProposal(
        code=code,
        name=name,
        title="",
        label="",
        region="",
        batch_size=0,
        locale="",
        status=NotebookProposalStatus.OPEN,
    )


class NotebookProposalRule(Protocol):
    """A rule a notebook proposal must pass. Check returns its problems, or none."""

    def check(self, item: NotebookProposal) -> list[str]: ...


@dataclass
class NotebookProposalBatchSizeRangeRule:
    min: int
    max: int

    def check(self, item: NotebookProposal) -> list[str]:
        value = item.batch_size
        problems: list[str] = []
        if value < self.min:
            problems.append(f"batch size {value} is below {self.min}")
        if value > self.max:
            problems.append(f"batch size {value} is above {self.max}")
        return problems


@dataclass
class NotebookProposalCodeLengthRule:
    max_length: int

    def check(self, item: NotebookProposal) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class NotebookProposalNameLengthRule:
    max_length: int

    def check(self, item: NotebookProposal) -> list[str]:
        size = len(item.name)
        if size > self.max_length:
            return [f"name is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class NotebookProposalValidator:
    """Runs every rule of a notebook proposal."""

    rules: list[NotebookProposalRule]

    def validate(self, item: NotebookProposal) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: NotebookProposal) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[NotebookProposal]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_notebook_proposal_validator() -> NotebookProposalValidator:
    return NotebookProposalValidator(
        rules=[NotebookProposalBatchSizeRangeRule(min=1000, max=86400), NotebookProposalCodeLengthRule(max_length=255), NotebookProposalNameLengthRule(max_length=1000)],
    )


class NotebookProposalStore(Protocol):
    """Keeps notebook proposals by code."""

    def find(self, code: str) -> NotebookProposal | None: ...

    def save(self, item: NotebookProposal) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[NotebookProposal]: ...


@dataclass
class MemoryNotebookProposalStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, NotebookProposal]
    order: list[str]

    def find(self, code: str) -> NotebookProposal | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: NotebookProposal) -> None:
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

    def list(self) -> list[NotebookProposal]:
        out: list[NotebookProposal] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_notebook_proposal_store() -> NotebookProposalStore:
    return MemoryNotebookProposalStore(items={}, order=[])


@dataclass
class CachedNotebookProposalStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryNotebookProposalStore
    entries: dict[str, NotebookProposal]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> NotebookProposal | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> NotebookProposal | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: NotebookProposal) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[NotebookProposal]:
        return self.inner.list()


def new_cached_notebook_proposal_store(
    inner: MemoryNotebookProposalStore,
    ttl: int,
    clock: Clock,
) -> NotebookProposalStore:
    return CachedNotebookProposalStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class NotebookProposalQuery:
    """Selects notebook proposals. Empty fields match all."""

    region: str
    min_batch_size: int
    statuses: list[str]
    limit: int

    def matches(self, item: NotebookProposal) -> bool:
        if self.region != "" and normalize(item.region) != normalize(self.region):
            return False
        if item.batch_size < self.min_batch_size:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[NotebookProposal]) -> list[NotebookProposal]:
        matched: list[NotebookProposal] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_notebook_proposals(store: NotebookProposalStore, query: NotebookProposalQuery) -> list[NotebookProposal]:
    return query.apply(store.list())


@dataclass
class NotebookProposalReport:
    """Totals of notebook proposals by region."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["region", "count", "total", "share"])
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


def build_notebook_proposal_report(
    title: str,
    items: list[NotebookProposal],
    clock: Clock,
) -> NotebookProposalReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        if item.is_terminal():
            continue
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.measured_value()
        counts[key] = counts.get(key, 0) + 1
    return NotebookProposalReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class NotebookProposalCoordinator:
    """Moves notebook proposals through their life cycle and keeps a journal of what it did."""

    store: NotebookProposalStore
    validator: NotebookProposalValidator
    clock: Clock
    journal: list[str]

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def submit(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"notebook proposal {code} not found")
        self.validator.require_valid(item)
        item.move_to(NotebookProposalStatus.IN_REVIEW)
        self.store.save(item)
        self._note(f"{code} is in review")

    def close(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"notebook proposal {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(NotebookProposalStatus.ARCHIVED)
        self.store.save(item)
        self._note(f"{code} is archived: {reason}")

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


def new_notebook_proposal_coordinator(store: NotebookProposalStore, clock: Clock) -> NotebookProposalCoordinator:
    return NotebookProposalCoordinator(
        store=store,
        validator=default_notebook_proposal_validator(),
        clock=clock,
        journal=[],
    )


def classify_notebook_proposal(score: float) -> str:
    """Names the band a notebook proposal score falls in."""
    if score < 9.6:
        return "medium"
    if score < 29.2:
        return "minimal"
    return "high"


def notebook_proposal_bucket(value: float) -> str:
    lower = round_to(value - 25.0, 50.0)
    return f"{lower}-{lower + 50.0}"

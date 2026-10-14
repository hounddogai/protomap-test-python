"""Capped glossary term checkpoints: the record, its validation rules, stores, views, reports, workflow, policies, and
what it derives from other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.catalogops.certification.certification_batch.certification_summary import (
    CertificationSummary,
    normalize_certification_summary_code,
)
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take
from acme_data.kit.numbers import percent
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class CappedGlossaryTermCheckpointStatus(StrEnum):
    """Where a capped glossary term checkpoint is in its life cycle."""

    NEW = "new"
    QUEUED = "queued"
    RUNNING = "running"
    DONE = "done"
    FAILED = "failed"


@dataclass
class CappedGlossaryTermCheckpoint:
    """The record of a capped glossary term checkpoint and its current status."""

    code: str
    name: str
    timezone: str
    margin: float
    reviewer: str
    budget: float
    status: CappedGlossaryTermCheckpointStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case CappedGlossaryTermCheckpointStatus.FAILED:
                return True
        return False

    def can_move_to(self, next_: CappedGlossaryTermCheckpointStatus) -> bool:
        match self.status:
            case CappedGlossaryTermCheckpointStatus.NEW:
                return next_ == CappedGlossaryTermCheckpointStatus.QUEUED or next_ == CappedGlossaryTermCheckpointStatus.RUNNING
            case CappedGlossaryTermCheckpointStatus.QUEUED:
                match next_:
                    case CappedGlossaryTermCheckpointStatus.RUNNING | CappedGlossaryTermCheckpointStatus.FAILED:
                        return True
                return False
            case CappedGlossaryTermCheckpointStatus.RUNNING:
                return next_ == CappedGlossaryTermCheckpointStatus.FAILED
            case CappedGlossaryTermCheckpointStatus.DONE:
                match next_:
                    case CappedGlossaryTermCheckpointStatus.FAILED:
                        return True
                return False
        return False

    def move_to(self, next_: CappedGlossaryTermCheckpointStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"capped glossary term checkpoint {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code} ({self.name})"

    def net_volume(self) -> float:
        return round(self.budget + self.margin, 2)

    def copy(self) -> CappedGlossaryTermCheckpoint:
        return CappedGlossaryTermCheckpoint(
            code=self.code,
            name=self.name,
            timezone=self.timezone,
            margin=self.margin,
            reviewer=self.reviewer,
            budget=self.budget,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.name)


def new_capped_glossary_term_checkpoint(code: str, name: str) -> CappedGlossaryTermCheckpoint:
    """Starts a capped glossary term checkpoint in status new."""
    return CappedGlossaryTermCheckpoint(
        code=code,
        name=name,
        timezone="",
        margin=0.0,
        reviewer="",
        budget=0.0,
        status=CappedGlossaryTermCheckpointStatus.NEW,
    )


class CappedGlossaryTermCheckpointRule(Protocol):
    """A rule a capped glossary term checkpoint must pass. Check returns its problems, or none."""

    def check(self, item: CappedGlossaryTermCheckpoint) -> list[str]: ...


@dataclass
class CappedGlossaryTermCheckpointRequiredReviewerRule:
    message: str

    def check(self, item: CappedGlossaryTermCheckpoint) -> list[str]:
        if item.reviewer.strip() == "":
            return [self.message]
        return []


@dataclass
class CappedGlossaryTermCheckpointMarginRangeRule:
    min: float
    max: float

    def check(self, item: CappedGlossaryTermCheckpoint) -> list[str]:
        value = item.margin
        problems: list[str] = []
        if value < self.min:
            problems.append(f"margin {value} is below {self.min}")
        if value > self.max:
            problems.append(f"margin {value} is above {self.max}")
        return problems


@dataclass
class CappedGlossaryTermCheckpointRequiredNameRule:
    message: str

    def check(self, item: CappedGlossaryTermCheckpoint) -> list[str]:
        if item.name.strip() == "":
            return [self.message]
        return []


@dataclass
class CappedGlossaryTermCheckpointReviewerLengthRule:
    max_length: int

    def check(self, item: CappedGlossaryTermCheckpoint) -> list[str]:
        size = len(item.reviewer)
        if size > self.max_length:
            return [f"reviewer is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class CappedGlossaryTermCheckpointCodeLengthRule:
    max_length: int

    def check(self, item: CappedGlossaryTermCheckpoint) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class CappedGlossaryTermCheckpointTimezoneLengthRule:
    max_length: int

    def check(self, item: CappedGlossaryTermCheckpoint) -> list[str]:
        size = len(item.timezone)
        if size > self.max_length:
            return [f"timezone is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class CappedGlossaryTermCheckpointValidator:
    """Runs every rule of a capped glossary term checkpoint."""

    rules: list[CappedGlossaryTermCheckpointRule]

    def validate(self, item: CappedGlossaryTermCheckpoint) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: CappedGlossaryTermCheckpoint) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[CappedGlossaryTermCheckpoint]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_capped_glossary_term_checkpoint_validator() -> CappedGlossaryTermCheckpointValidator:
    return CappedGlossaryTermCheckpointValidator(
        rules=[CappedGlossaryTermCheckpointRequiredReviewerRule(message="capped glossary term checkpoint needs an entry"), CappedGlossaryTermCheckpointMarginRangeRule(min=9.3, max=4741.4), CappedGlossaryTermCheckpointRequiredNameRule(message="capped glossary term checkpoint needs a value"), CappedGlossaryTermCheckpointReviewerLengthRule(max_length=1000), CappedGlossaryTermCheckpointCodeLengthRule(max_length=80), CappedGlossaryTermCheckpointTimezoneLengthRule(max_length=255)],
    )


class CappedGlossaryTermCheckpointStore(Protocol):
    """Keeps capped glossary term checkpoints by code."""

    def find(self, code: str) -> CappedGlossaryTermCheckpoint | None: ...

    def save(self, item: CappedGlossaryTermCheckpoint) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[CappedGlossaryTermCheckpoint]: ...


@dataclass
class MemoryCappedGlossaryTermCheckpointStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, CappedGlossaryTermCheckpoint]
    order: list[str]

    def find(self, code: str) -> CappedGlossaryTermCheckpoint | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: CappedGlossaryTermCheckpoint) -> None:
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

    def list(self) -> list[CappedGlossaryTermCheckpoint]:
        out: list[CappedGlossaryTermCheckpoint] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_capped_glossary_term_checkpoint_store() -> CappedGlossaryTermCheckpointStore:
    return MemoryCappedGlossaryTermCheckpointStore(items={}, order=[])


@dataclass
class CachedCappedGlossaryTermCheckpointStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryCappedGlossaryTermCheckpointStore
    entries: dict[str, CappedGlossaryTermCheckpoint]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> CappedGlossaryTermCheckpoint | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> CappedGlossaryTermCheckpoint | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: CappedGlossaryTermCheckpoint) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[CappedGlossaryTermCheckpoint]:
        return self.inner.list()


def new_cached_capped_glossary_term_checkpoint_store(
    inner: MemoryCappedGlossaryTermCheckpointStore,
    ttl: int,
    clock: Clock,
) -> CappedGlossaryTermCheckpointStore:
    return CachedCappedGlossaryTermCheckpointStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class CappedGlossaryTermCheckpointQuery:
    """Selects capped glossary term checkpoints. Empty fields match all."""

    name: str
    min_margin: float
    statuses: list[str]
    limit: int

    def matches(self, item: CappedGlossaryTermCheckpoint) -> bool:
        if self.name != "" and normalize(item.name) != normalize(self.name):
            return False
        if item.margin < self.min_margin:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[CappedGlossaryTermCheckpoint]) -> list[CappedGlossaryTermCheckpoint]:
        matched: list[CappedGlossaryTermCheckpoint] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_capped_glossary_term_checkpoints(
    store: CappedGlossaryTermCheckpointStore,
    query: CappedGlossaryTermCheckpointQuery,
) -> list[CappedGlossaryTermCheckpoint]:
    return query.apply(store.list())


@dataclass
class CappedGlossaryTermCheckpointView:
    """How screens and exports show a capped glossary term checkpoint."""

    code_text: str
    name_text: str
    timezone_text: str
    margin_text: str
    reviewer: str
    budget: str
    status_label: str


def to_capped_glossary_term_checkpoint_view(item: CappedGlossaryTermCheckpoint) -> CappedGlossaryTermCheckpointView:
    return CappedGlossaryTermCheckpointView(
        code_text=item.code,
        name_text=truncate(item.name, 80),
        timezone_text=item.timezone,
        margin_text=format(item.margin, ".2f"),
        reviewer=item.reviewer,
        budget=format(item.budget, ".2f"),
        status_label=f"{item.status}".upper(),
    )


def to_capped_glossary_term_checkpoint_views(
    items: list[CappedGlossaryTermCheckpoint],
) -> list[CappedGlossaryTermCheckpointView]:
    views: list[CappedGlossaryTermCheckpointView] = []
    for item in items:
        views.append(to_capped_glossary_term_checkpoint_view(item))
    return views


def sum_capped_glossary_term_checkpoint_view(view: CappedGlossaryTermCheckpointView) -> float:
    parsed_margin = float(view.margin_text)
    parsed_budget = float(view.budget)
    return parsed_margin + parsed_budget


@dataclass
class CappedGlossaryTermCheckpointReport:
    """Totals of capped glossary term checkpoints by name."""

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


def build_capped_glossary_term_checkpoint_report(
    title: str,
    items: list[CappedGlossaryTermCheckpoint],
    clock: Clock,
) -> CappedGlossaryTermCheckpointReport:
    groups: dict[str, list[CappedGlossaryTermCheckpoint]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[CappedGlossaryTermCheckpoint] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.net_volume()), 2)
        counts[key] = len(members)
    return CappedGlossaryTermCheckpointReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class CappedGlossaryTermCheckpointDesk:
    """Moves capped glossary term checkpoints through their life cycle and keeps a journal of what it did."""

    store: CappedGlossaryTermCheckpointStore
    validator: CappedGlossaryTermCheckpointValidator
    clock: Clock
    journal: list[str]

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def submit(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"capped glossary term checkpoint {code} not found")
        self.validator.require_valid(item)
        item.move_to(CappedGlossaryTermCheckpointStatus.QUEUED)
        self.store.save(item)
        self._note(f"{code} is queued")

    def finish(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"capped glossary term checkpoint {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(CappedGlossaryTermCheckpointStatus.FAILED)
        self.store.save(item)
        self._note(f"{code} is failed: {reason}")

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


def new_capped_glossary_term_checkpoint_desk(
    store: CappedGlossaryTermCheckpointStore,
    clock: Clock,
) -> CappedGlossaryTermCheckpointDesk:
    return CappedGlossaryTermCheckpointDesk(
        store=store,
        validator=default_capped_glossary_term_checkpoint_validator(),
        clock=clock,
        journal=[],
    )


def capped_glossary_term_checkpoint_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 900:
        return 0
    return span // 3600


def classify_capped_glossary_term_checkpoint(score: float) -> str:
    """Names the band a capped glossary term checkpoint score falls in."""
    if score < 3.2:
        return "minimal"
    if score < 64.1:
        return "critical"
    if score < 87.7:
        return "medium"
    return "ok"


def summarize_certification_summaries_for_checkpoint(items: list[CertificationSummary]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.effective_value()
    return totals


def derive_capped_glossary_term_checkpoints_from_summary(
    items: list[CertificationSummary],
) -> list[CappedGlossaryTermCheckpoint]:
    out: list[CappedGlossaryTermCheckpoint] = []
    for item in items:
        derived = new_capped_glossary_term_checkpoint(item.code + "-draft", item.display_label())
        out.append(derived)
    return out


def reconcile_capped_glossary_term_checkpoint(item: CappedGlossaryTermCheckpoint) -> str:
    return normalize_certification_summary_code(item.code)

"""Legacy cell run drafts: the record, its validation rules, stores, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take, unique_strings
from acme_data.kit.text import normalize


class LegacyCellRunDraftStatus(StrEnum):
    """Where a legacy cell run draft is in its life cycle."""

    NEW = "new"
    QUEUED = "queued"
    RUNNING = "running"
    DONE = "done"
    FAILED = "failed"


@dataclass
class LegacyCellRunDraft:
    """A legacy cell run draft as the cell run team keeps it."""

    code: str
    title: str
    margin: float
    sequence: int
    minimum: float
    status: LegacyCellRunDraftStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case LegacyCellRunDraftStatus.FAILED:
                return True
        return False

    def can_move_to(self, next_: LegacyCellRunDraftStatus) -> bool:
        match self.status:
            case LegacyCellRunDraftStatus.NEW:
                match next_:
                    case LegacyCellRunDraftStatus.QUEUED | LegacyCellRunDraftStatus.DONE:
                        return True
                return False
            case LegacyCellRunDraftStatus.QUEUED:
                match next_:
                    case LegacyCellRunDraftStatus.RUNNING | LegacyCellRunDraftStatus.FAILED:
                        return True
                return False
            case LegacyCellRunDraftStatus.RUNNING:
                match next_:
                    case LegacyCellRunDraftStatus.DONE | LegacyCellRunDraftStatus.FAILED:
                        return True
                return False
            case LegacyCellRunDraftStatus.DONE:
                return next_ == LegacyCellRunDraftStatus.FAILED
        return False

    def move_to(self, next_: LegacyCellRunDraftStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"legacy cell run draft {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code}: {self.title}"

    def adjusted_load(self) -> float:
        return round(self.margin + self.minimum, 2)

    def copy(self) -> LegacyCellRunDraft:
        return LegacyCellRunDraft(
            code=self.code,
            title=self.title,
            margin=self.margin,
            sequence=self.sequence,
            minimum=self.minimum,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.title)


def new_legacy_cell_run_draft(code: str, title: str) -> LegacyCellRunDraft:
    """Starts a legacy cell run draft in status new."""
    return LegacyCellRunDraft(
        code=code,
        title=title,
        margin=0.0,
        sequence=0,
        minimum=0.0,
        status=LegacyCellRunDraftStatus.NEW,
    )


class LegacyCellRunDraftRule(Protocol):
    """A rule a legacy cell run draft must pass. Check returns its problems, or none."""

    def check(self, item: LegacyCellRunDraft) -> list[str]: ...


@dataclass
class LegacyCellRunDraftSequenceRangeRule:
    min: int
    max: int

    def check(self, item: LegacyCellRunDraft) -> list[str]:
        value = item.sequence
        problems: list[str] = []
        if value < self.min:
            problems.append(f"sequence {value} is below {self.min}")
        if value > self.max:
            problems.append(f"sequence {value} is above {self.max}")
        return problems


@dataclass
class LegacyCellRunDraftMarginRangeRule:
    min: float
    max: float

    def check(self, item: LegacyCellRunDraft) -> list[str]:
        value = item.margin
        if value < self.min or value > self.max:
            return [f"margin {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class LegacyCellRunDraftTitleLengthRule:
    max_length: int

    def check(self, item: LegacyCellRunDraft) -> list[str]:
        size = len(item.title)
        if size > self.max_length:
            return [f"title is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class LegacyCellRunDraftRequiredCodeRule:
    message: str

    def check(self, item: LegacyCellRunDraft) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class LegacyCellRunDraftValidator:
    """Runs every rule of a legacy cell run draft."""

    rules: list[LegacyCellRunDraftRule]

    def validate(self, item: LegacyCellRunDraft) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: LegacyCellRunDraft) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[LegacyCellRunDraft]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_legacy_cell_run_draft_validator() -> LegacyCellRunDraftValidator:
    return LegacyCellRunDraftValidator(
        rules=[LegacyCellRunDraftSequenceRangeRule(min=255, max=1000), LegacyCellRunDraftMarginRangeRule(min=2.8, max=1078.9), LegacyCellRunDraftTitleLengthRule(max_length=16), LegacyCellRunDraftRequiredCodeRule(message="legacy cell run draft needs this field")],
    )


class LegacyCellRunDraftStore(Protocol):
    """Keeps legacy cell run drafts by code."""

    def find(self, code: str) -> LegacyCellRunDraft | None: ...

    def save(self, item: LegacyCellRunDraft) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[LegacyCellRunDraft]: ...


@dataclass
class MemoryLegacyCellRunDraftStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, LegacyCellRunDraft]
    order: list[str]

    def find(self, code: str) -> LegacyCellRunDraft | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: LegacyCellRunDraft) -> None:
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

    def list(self) -> list[LegacyCellRunDraft]:
        out: list[LegacyCellRunDraft] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_legacy_cell_run_draft_store() -> LegacyCellRunDraftStore:
    return MemoryLegacyCellRunDraftStore(items={}, order=[])


@dataclass
class CachedLegacyCellRunDraftStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryLegacyCellRunDraftStore
    entries: dict[str, LegacyCellRunDraft]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> LegacyCellRunDraft | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> LegacyCellRunDraft | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: LegacyCellRunDraft) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[LegacyCellRunDraft]:
        return self.inner.list()


def new_cached_legacy_cell_run_draft_store(
    inner: MemoryLegacyCellRunDraftStore,
    ttl: int,
    clock: Clock,
) -> LegacyCellRunDraftStore:
    return CachedLegacyCellRunDraftStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class LegacyCellRunDraftQuery:
    """Selects legacy cell run drafts. Empty fields match all."""

    title: str
    min_minimum: float
    statuses: list[str]
    limit: int

    def matches(self, item: LegacyCellRunDraft) -> bool:
        if self.title != "" and normalize(item.title) != normalize(self.title):
            return False
        if item.minimum < self.min_minimum:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[LegacyCellRunDraft]) -> list[LegacyCellRunDraft]:
        matched: list[LegacyCellRunDraft] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_legacy_cell_run_drafts(
    store: LegacyCellRunDraftStore,
    query: LegacyCellRunDraftQuery,
) -> list[LegacyCellRunDraft]:
    return query.apply(store.list())


def merge_legacy_cell_run_draft_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def legacy_cell_run_draft_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 300:
        return 0
    return span // 86400


def normalize_legacy_cell_run_draft_code(code: str) -> str:
    """Puts a legacy cell run draft code in its canonical LCRD- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("LCRD-"):
        return clean
    return f"LCRD-{clean.replace(' ', '-')}"


def classify_legacy_cell_run_draft(score: float) -> str:
    """Names the band a legacy cell run draft score falls in."""
    if score < 20.8:
        return "minimal"
    if score < 74.1:
        return "medium"
    return "critical"

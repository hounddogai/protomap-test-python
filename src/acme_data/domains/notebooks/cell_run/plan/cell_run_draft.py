"""Cell run drafts: the record, its validation rules, stores, views, workflow, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.numbers import clamp, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize, truncate


class CellRunDraftStatus(StrEnum):
    """Where a cell run draft is in its life cycle."""

    PLANNED = "planned"
    SCHEDULED = "scheduled"
    IN_PROGRESS = "in_progress"
    COMPLETED = "completed"
    CANCELLED = "cancelled"


@dataclass
class CellRunDraft:
    """One cell run draft, with what the planners need to act on it."""

    code: str
    name: str
    floor_value: float
    sequence: int
    country: str
    watermark: int
    margin: float
    status: CellRunDraftStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case CellRunDraftStatus.CANCELLED:
                return True
        return False

    def can_move_to(self, next_: CellRunDraftStatus) -> bool:
        match self.status:
            case CellRunDraftStatus.PLANNED:
                match next_:
                    case CellRunDraftStatus.SCHEDULED | CellRunDraftStatus.CANCELLED:
                        return True
                return False
            case CellRunDraftStatus.SCHEDULED:
                return next_ == CellRunDraftStatus.IN_PROGRESS or next_ == CellRunDraftStatus.COMPLETED
            case CellRunDraftStatus.IN_PROGRESS:
                return next_ == CellRunDraftStatus.COMPLETED or next_ == CellRunDraftStatus.CANCELLED
            case CellRunDraftStatus.COMPLETED:
                match next_:
                    case CellRunDraftStatus.CANCELLED:
                        return True
                return False
        return False

    def move_to(self, next_: CellRunDraftStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"cell run draft {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code} [{self.name}]"

    def projected_exposure(self) -> float:
        return round(float(self.watermark) * self.margin, 2)

    def copy(self) -> CellRunDraft:
        return CellRunDraft(
            code=self.code,
            name=self.name,
            floor_value=self.floor_value,
            sequence=self.sequence,
            country=self.country,
            watermark=self.watermark,
            margin=self.margin,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.country)


def new_cell_run_draft(code: str, name: str) -> CellRunDraft:
    """Starts a cell run draft in status planned."""
    return CellRunDraft(
        code=code,
        name=name,
        floor_value=0.0,
        sequence=0,
        country="",
        watermark=0,
        margin=0.0,
        status=CellRunDraftStatus.PLANNED,
    )


class CellRunDraftRule(Protocol):
    """A rule a cell run draft must pass. Check returns its problems, or none."""

    def check(self, item: CellRunDraft) -> list[str]: ...


@dataclass
class CellRunDraftAllowedCodeRule:
    allowed: list[str]

    def check(self, item: CellRunDraft) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.code) in self.allowed:
            return [f"code {item.code} is duplicated"]
        return []


@dataclass
class CellRunDraftFloorValueRangeRule:
    min: float
    max: float

    def check(self, item: CellRunDraft) -> list[str]:
        value = item.floor_value
        if value < self.min or value > self.max:
            return [f"floor value {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class CellRunDraftWatermarkRangeRule:
    min: int
    max: int

    def check(self, item: CellRunDraft) -> list[str]:
        value = item.watermark
        problems: list[str] = []
        if value < self.min:
            problems.append(f"watermark {value} is below {self.min}")
        if value > self.max:
            problems.append(f"watermark {value} is above {self.max}")
        return problems


@dataclass
class CellRunDraftNameLengthRule:
    max_length: int

    def check(self, item: CellRunDraft) -> list[str]:
        size = len(item.name)
        if size > self.max_length:
            return [f"name is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class CellRunDraftCodeLengthRule:
    max_length: int

    def check(self, item: CellRunDraft) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class CellRunDraftCountryLengthRule:
    max_length: int

    def check(self, item: CellRunDraft) -> list[str]:
        size = len(item.country)
        if size > self.max_length:
            return [f"country is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class CellRunDraftValidator:
    """Runs every rule of a cell run draft."""

    rules: list[CellRunDraftRule]

    def validate(self, item: CellRunDraft) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: CellRunDraft) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[CellRunDraft]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_cell_run_draft_validator() -> CellRunDraftValidator:
    return CellRunDraftValidator(
        rules=[CellRunDraftAllowedCodeRule(allowed=["strict"]), CellRunDraftFloorValueRangeRule(min=9.8, max=4822.0), CellRunDraftWatermarkRangeRule(min=120, max=86400), CellRunDraftNameLengthRule(max_length=3600), CellRunDraftCodeLengthRule(max_length=16), CellRunDraftCountryLengthRule(max_length=16)],
    )


class CellRunDraftStore(Protocol):
    """Keeps cell run drafts by code."""

    def find(self, code: str) -> CellRunDraft | None: ...

    def save(self, item: CellRunDraft) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[CellRunDraft]: ...


@dataclass
class MemoryCellRunDraftStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, CellRunDraft]
    order: list[str]

    def find(self, code: str) -> CellRunDraft | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: CellRunDraft) -> None:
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

    def list(self) -> list[CellRunDraft]:
        out: list[CellRunDraft] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_cell_run_draft_store() -> CellRunDraftStore:
    return MemoryCellRunDraftStore(items={}, order=[])


@dataclass
class CachedCellRunDraftStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryCellRunDraftStore
    entries: dict[str, CellRunDraft]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> CellRunDraft | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> CellRunDraft | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: CellRunDraft) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[CellRunDraft]:
        return self.inner.list()


def new_cached_cell_run_draft_store(inner: MemoryCellRunDraftStore, ttl: int, clock: Clock) -> CellRunDraftStore:
    return CachedCellRunDraftStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class CellRunDraftQuery:
    """Selects cell run drafts. Empty fields match all."""

    country: str
    min_watermark: int
    statuses: list[str]
    limit: int

    def matches(self, item: CellRunDraft) -> bool:
        if self.country != "" and normalize(item.country) != normalize(self.country):
            return False
        if item.watermark < self.min_watermark:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[CellRunDraft]) -> list[CellRunDraft]:
        matched: list[CellRunDraft] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_cell_run_drafts(store: CellRunDraftStore, query: CellRunDraftQuery) -> list[CellRunDraft]:
    return query.apply(store.list())


@dataclass
class CellRunDraftView:
    """How screens and exports show a cell run draft."""

    code: str
    name: str
    floor_value_text: str
    sequence_text: str
    country: str
    watermark: str
    margin: str
    status_label: str


def to_cell_run_draft_view(item: CellRunDraft) -> CellRunDraftView:
    return CellRunDraftView(
        code=item.code,
        name=truncate(item.name, 64),
        floor_value_text=format(item.floor_value, ".2f"),
        sequence_text=str(item.sequence),
        country=item.country,
        watermark=str(item.watermark),
        margin=format(item.margin, ".2f"),
        status_label=f"{item.status}".upper(),
    )


def to_cell_run_draft_views(items: list[CellRunDraft]) -> list[CellRunDraftView]:
    views: list[CellRunDraftView] = []
    for item in items:
        views.append(to_cell_run_draft_view(item))
    return views


def sum_cell_run_draft_view(view: CellRunDraftView) -> float:
    parsed_floor_value = float(view.floor_value_text)
    parsed_sequence = int(view.sequence_text)
    parsed_watermark = int(view.watermark)
    return parsed_floor_value + float(parsed_sequence) + float(parsed_watermark)


@dataclass
class CellRunDraftDesk:
    """Moves cell run drafts through their life cycle and keeps a journal of what it did."""

    store: CellRunDraftStore
    validator: CellRunDraftValidator
    clock: Clock
    journal: list[str]

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def submit(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"cell run draft {code} not found")
        self.validator.require_valid(item)
        item.move_to(CellRunDraftStatus.SCHEDULED)
        self.store.save(item)
        self._note(f"{code} is scheduled")

    def close(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"cell run draft {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(CellRunDraftStatus.CANCELLED)
        self.store.save(item)
        self._note(f"{code} is cancelled: {reason}")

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


def new_cell_run_draft_desk(store: CellRunDraftStore, clock: Clock) -> CellRunDraftDesk:
    return CellRunDraftDesk(store=store, validator=default_cell_run_draft_validator(), clock=clock, journal=[])


def cell_run_draft_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 10)) * 1.14
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def probe_cell_run_draft() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("cell-run-draft")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 5)
    except ValueError:
        return -1
    calls += used
    return calls


def classify_cell_run_draft(score: float) -> str:
    """Names the band a cell run draft score falls in."""
    if score < 32.7:
        return "high"
    if score < 59.7:
        return "low"
    return "critical"


def cell_run_draft_bucket(value: float) -> str:
    lower = round_to(value - 2.5, 5.0)
    return f"{lower}-{lower + 5.0}"

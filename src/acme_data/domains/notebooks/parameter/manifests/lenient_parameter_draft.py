"""Lenient parameter drafts: the record, its validation rules, stores, views, reports, workflow, policies, and what it
derives from other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.notebooks.cell_run.override_item.cell_run_override import CellRunOverride
from acme_data.domains.notebooks.cell_run.override_item.cell_run_target import cell_run_target_weight
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take
from acme_data.kit.numbers import percent
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class LenientParameterDraftStatus(StrEnum):
    """Where a lenient parameter draft is in its life cycle."""

    NEW = "new"
    QUEUED = "queued"
    RUNNING = "running"
    DONE = "done"
    FAILED = "failed"


@dataclass
class LenientParameterDraft:
    """A lenient parameter draft as the parameter team keeps it."""

    code: str
    name: str
    limit: int
    label: str
    pinned: bool
    accuracy: float
    watermark: int
    ceiling: float
    status: LenientParameterDraftStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case LenientParameterDraftStatus.FAILED:
                return True
        return False

    def can_move_to(self, next_: LenientParameterDraftStatus) -> bool:
        match self.status:
            case LenientParameterDraftStatus.NEW:
                match next_:
                    case LenientParameterDraftStatus.DONE:
                        return True
                return False
            case LenientParameterDraftStatus.QUEUED:
                match next_:
                    case LenientParameterDraftStatus.RUNNING:
                        return True
                return False
            case LenientParameterDraftStatus.RUNNING:
                return next_ == LenientParameterDraftStatus.FAILED
            case LenientParameterDraftStatus.DONE:
                return next_ == LenientParameterDraftStatus.FAILED
        return False

    def move_to(self, next_: LenientParameterDraftStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"lenient parameter draft {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{self.code} ({self.name})"

    def weighted_exposure(self) -> float:
        return round(float(self.limit) * self.accuracy, 2)

    def copy(self) -> LenientParameterDraft:
        return LenientParameterDraft(
            code=self.code,
            name=self.name,
            limit=self.limit,
            label=self.label,
            pinned=self.pinned,
            accuracy=self.accuracy,
            watermark=self.watermark,
            ceiling=self.ceiling,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.name)


def new_lenient_parameter_draft(code: str, name: str) -> LenientParameterDraft:
    """Starts a lenient parameter draft in status new."""
    return LenientParameterDraft(
        code=code,
        name=name,
        limit=0,
        label="",
        pinned=False,
        accuracy=0.0,
        watermark=0,
        ceiling=0.0,
        status=LenientParameterDraftStatus.NEW,
    )


class LenientParameterDraftRule(Protocol):
    """A rule a lenient parameter draft must pass. Check returns its problems, or none."""

    def check(self, item: LenientParameterDraft) -> list[str]: ...


@dataclass
class LenientParameterDraftWatermarkRangeRule:
    min: int
    max: int

    def check(self, item: LenientParameterDraft) -> list[str]:
        value = item.watermark
        if value < self.min or value > self.max:
            return [f"watermark {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class LenientParameterDraftPinnedGuardRule:
    limit: int

    def check(self, item: LenientParameterDraft) -> list[str]:
        if item.pinned and item.limit > self.limit:
            return [f"limit {item.limit} exceeds {self.limit} while pinned"]
        return []


@dataclass
class LenientParameterDraftRequiredLabelRule:
    message: str

    def check(self, item: LenientParameterDraft) -> list[str]:
        if item.label.strip() == "":
            return [self.message]
        return []


@dataclass
class LenientParameterDraftValidator:
    """Runs every rule of a lenient parameter draft."""

    rules: list[LenientParameterDraftRule]

    def validate(self, item: LenientParameterDraft) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: LenientParameterDraft) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[LenientParameterDraft]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_lenient_parameter_draft_validator() -> LenientParameterDraftValidator:
    return LenientParameterDraftValidator(
        rules=[LenientParameterDraftWatermarkRangeRule(min=16, max=1000), LenientParameterDraftPinnedGuardRule(limit=32), LenientParameterDraftRequiredLabelRule(message="lenient parameter draft needs an entry")],
    )


class LenientParameterDraftStore(Protocol):
    """Keeps lenient parameter drafts by code."""

    def find(self, code: str) -> LenientParameterDraft | None: ...

    def save(self, item: LenientParameterDraft) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[LenientParameterDraft]: ...


@dataclass
class MemoryLenientParameterDraftStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, LenientParameterDraft]
    order: list[str]

    def find(self, code: str) -> LenientParameterDraft | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: LenientParameterDraft) -> None:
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

    def list(self) -> list[LenientParameterDraft]:
        out: list[LenientParameterDraft] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_lenient_parameter_draft_store() -> LenientParameterDraftStore:
    return MemoryLenientParameterDraftStore(items={}, order=[])


@dataclass
class CachedLenientParameterDraftStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryLenientParameterDraftStore
    entries: dict[str, LenientParameterDraft]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> LenientParameterDraft | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> LenientParameterDraft | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: LenientParameterDraft) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[LenientParameterDraft]:
        return self.inner.list()


def new_cached_lenient_parameter_draft_store(
    inner: MemoryLenientParameterDraftStore,
    ttl: int,
    clock: Clock,
) -> LenientParameterDraftStore:
    return CachedLenientParameterDraftStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class LenientParameterDraftQuery:
    """Selects lenient parameter drafts. Empty fields match all."""

    name: str
    min_limit: int
    statuses: list[str]
    limit: int

    def matches(self, item: LenientParameterDraft) -> bool:
        if self.name != "" and normalize(item.name) != normalize(self.name):
            return False
        if item.limit < self.min_limit:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[LenientParameterDraft]) -> list[LenientParameterDraft]:
        matched: list[LenientParameterDraft] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_lenient_parameter_drafts(
    store: LenientParameterDraftStore,
    query: LenientParameterDraftQuery,
) -> list[LenientParameterDraft]:
    return query.apply(store.list())


@dataclass
class LenientParameterDraftView:
    """How screens and exports show a lenient parameter draft."""

    code: str
    name_text: str
    limit_text: str
    label_text: str
    pinned: str
    accuracy_text: str
    watermark: str
    ceiling_text: str
    status_label: str


def to_lenient_parameter_draft_view(item: LenientParameterDraft) -> LenientParameterDraftView:
    return LenientParameterDraftView(
        code=truncate(item.code, 40),
        name_text=item.name,
        limit_text=str(item.limit),
        label_text=truncate(item.label, 80),
        pinned=f"{item.pinned}",
        accuracy_text=format(item.accuracy, ".2f"),
        watermark=str(item.watermark),
        ceiling_text=format(item.ceiling, ".2f"),
        status_label=f"{item.status}".upper(),
    )


def to_lenient_parameter_draft_views(items: list[LenientParameterDraft]) -> list[LenientParameterDraftView]:
    views: list[LenientParameterDraftView] = []
    for item in items:
        views.append(to_lenient_parameter_draft_view(item))
    return views


def sum_lenient_parameter_draft_view(view: LenientParameterDraftView) -> float:
    parsed_limit = int(view.limit_text)
    parsed_accuracy = float(view.accuracy_text)
    parsed_watermark = int(view.watermark)
    return float(parsed_limit) + parsed_accuracy + float(parsed_watermark)


@dataclass
class LenientParameterDraftReport:
    """Totals of lenient parameter drafts by name."""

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


def build_lenient_parameter_draft_report(
    title: str,
    items: list[LenientParameterDraft],
    clock: Clock,
) -> LenientParameterDraftReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        if item.is_terminal():
            continue
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.weighted_exposure()
        counts[key] = counts.get(key, 0) + 1
    return LenientParameterDraftReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class LenientParameterDraftService:
    """Moves lenient parameter drafts through their life cycle and keeps a journal of what it did."""

    store: LenientParameterDraftStore
    validator: LenientParameterDraftValidator
    clock: Clock
    journal: list[str]

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def submit(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"lenient parameter draft {code} not found")
        self.validator.require_valid(item)
        item.move_to(LenientParameterDraftStatus.QUEUED)
        self.store.save(item)
        self._note(f"{code} is queued")

    def settle(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"lenient parameter draft {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(LenientParameterDraftStatus.FAILED)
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


def new_lenient_parameter_draft_service(
    store: LenientParameterDraftStore,
    clock: Clock,
) -> LenientParameterDraftService:
    return LenientParameterDraftService(
        store=store,
        validator=default_lenient_parameter_draft_validator(),
        clock=clock,
        journal=[],
    )


def classify_lenient_parameter_draft(score: float) -> str:
    """Names the band a lenient parameter draft score falls in."""
    if score < 34.8:
        return "medium"
    if score < 44.4:
        return "watch"
    if score < 65.9:
        return "minimal"
    if score < 68.3:
        return "high"
    return "critical"


def lenient_parameter_draft_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 3600:
        return 0
    return span // 60


def lenient_parameter_draft_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 90067.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 90067.0:
            break
        spent += amount
        accepted += 1
    return accepted


def summarize_cell_run_overrides_for_draft(items: list[CellRunOverride]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.effective_load()
    return totals


def derive_lenient_parameter_drafts_from_override(items: list[CellRunOverride]) -> list[LenientParameterDraft]:
    out: list[LenientParameterDraft] = []
    for item in items:
        derived = new_lenient_parameter_draft(item.code + "-plan", item.label())
        out.append(derived)
    return out


def assign_lenient_parameter_draft(item: LenientParameterDraft) -> float:
    return cell_run_target_weight(1, True)

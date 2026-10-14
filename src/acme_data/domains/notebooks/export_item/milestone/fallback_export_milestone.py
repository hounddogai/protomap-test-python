"""Fallback export milestones: the record, its validation rules, stores, views, policies, and what it derives from
other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.notebooks.notebook.notebook_claim.lenient_notebook_claim import (
    classify_lenient_notebook_claim,
)
from acme_data.domains.notebooks.notebook.notebook_claim.notebook_target import NotebookTarget
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.text import normalize


class FallbackExportMilestoneStatus(StrEnum):
    """Where a fallback export milestone is in its life cycle."""

    DRAFT = "draft"
    PENDING = "pending"
    ACTIVE = "active"
    SUSPENDED = "suspended"
    CLOSED = "closed"


@dataclass
class FallbackExportMilestone:
    """A fallback export milestone as the export team keeps it."""

    code: str
    label: str
    model_id: str
    revision: int
    active: bool
    threshold: float
    status: FallbackExportMilestoneStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case FallbackExportMilestoneStatus.CLOSED:
                return True
        return False

    def can_move_to(self, next_: FallbackExportMilestoneStatus) -> bool:
        match self.status:
            case FallbackExportMilestoneStatus.DRAFT:
                match next_:
                    case FallbackExportMilestoneStatus.SUSPENDED:
                        return True
                return False
            case FallbackExportMilestoneStatus.PENDING:
                match next_:
                    case FallbackExportMilestoneStatus.ACTIVE | FallbackExportMilestoneStatus.CLOSED:
                        return True
                return False
            case FallbackExportMilestoneStatus.ACTIVE:
                return next_ == FallbackExportMilestoneStatus.SUSPENDED or next_ == FallbackExportMilestoneStatus.CLOSED
            case FallbackExportMilestoneStatus.SUSPENDED:
                match next_:
                    case FallbackExportMilestoneStatus.CLOSED:
                        return True
                return False
        return False

    def move_to(self, next_: FallbackExportMilestoneStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"fallback export milestone {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.revision += 1

    def display_label(self) -> str:
        return f"{self.code} ({self.label})"

    def projected_volume(self) -> float:
        return round(self.threshold + float(self.revision), 2)

    def copy(self) -> FallbackExportMilestone:
        return FallbackExportMilestone(
            code=self.code,
            label=self.label,
            model_id=self.model_id,
            revision=self.revision,
            active=self.active,
            threshold=self.threshold,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.label)


def new_fallback_export_milestone(code: str, label: str) -> FallbackExportMilestone:
    """Starts a fallback export milestone in status draft."""
    return FallbackExportMilestone(
        code=code,
        label=label,
        model_id="",
        revision=0,
        active=False,
        threshold=0.0,
        status=FallbackExportMilestoneStatus.DRAFT,
    )


class FallbackExportMilestoneRule(Protocol):
    """A rule a fallback export milestone must pass. Check returns its problems, or none."""

    def check(self, item: FallbackExportMilestone) -> list[str]: ...


@dataclass
class FallbackExportMilestoneRequiredModelIdRule:
    message: str

    def check(self, item: FallbackExportMilestone) -> list[str]:
        if item.model_id.strip() == "":
            return [self.message]
        return []


@dataclass
class FallbackExportMilestoneCodeLengthRule:
    max_length: int

    def check(self, item: FallbackExportMilestone) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class FallbackExportMilestoneAllowedLabelRule:
    allowed: list[str]

    def check(self, item: FallbackExportMilestone) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.label) in self.allowed:
            return [f"label {item.label} is above maximum"]
        return []


@dataclass
class FallbackExportMilestoneValidator:
    """Runs every rule of a fallback export milestone."""

    rules: list[FallbackExportMilestoneRule]

    def validate(self, item: FallbackExportMilestone) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: FallbackExportMilestone) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[FallbackExportMilestone]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_fallback_export_milestone_validator() -> FallbackExportMilestoneValidator:
    return FallbackExportMilestoneValidator(
        rules=[FallbackExportMilestoneRequiredModelIdRule(message="fallback export milestone needs an entry"), FallbackExportMilestoneCodeLengthRule(max_length=80), FallbackExportMilestoneAllowedLabelRule(allowed=["default"])],
    )


class FallbackExportMilestoneStore(Protocol):
    """Keeps fallback export milestones by code."""

    def find(self, code: str) -> FallbackExportMilestone | None: ...

    def save(self, item: FallbackExportMilestone) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[FallbackExportMilestone]: ...


@dataclass
class MemoryFallbackExportMilestoneStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, FallbackExportMilestone]
    order: list[str]

    def find(self, code: str) -> FallbackExportMilestone | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: FallbackExportMilestone) -> None:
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

    def list(self) -> list[FallbackExportMilestone]:
        out: list[FallbackExportMilestone] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_fallback_export_milestone_store() -> FallbackExportMilestoneStore:
    return MemoryFallbackExportMilestoneStore(items={}, order=[])


@dataclass
class CachedFallbackExportMilestoneStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryFallbackExportMilestoneStore
    entries: dict[str, FallbackExportMilestone]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> FallbackExportMilestone | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> FallbackExportMilestone | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: FallbackExportMilestone) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[FallbackExportMilestone]:
        return self.inner.list()


def new_cached_fallback_export_milestone_store(
    inner: MemoryFallbackExportMilestoneStore,
    ttl: int,
    clock: Clock,
) -> FallbackExportMilestoneStore:
    return CachedFallbackExportMilestoneStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class FallbackExportMilestoneQuery:
    """Selects fallback export milestones. Empty fields match all."""

    label: str
    min_threshold: float
    statuses: list[str]
    limit: int

    def matches(self, item: FallbackExportMilestone) -> bool:
        if self.label != "" and normalize(item.label) != normalize(self.label):
            return False
        if item.threshold < self.min_threshold:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[FallbackExportMilestone]) -> list[FallbackExportMilestone]:
        matched: list[FallbackExportMilestone] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_fallback_export_milestones(
    store: FallbackExportMilestoneStore,
    query: FallbackExportMilestoneQuery,
) -> list[FallbackExportMilestone]:
    return query.apply(store.list())


@dataclass
class FallbackExportMilestoneView:
    """How screens and exports show a fallback export milestone."""

    code_text: str
    label: str
    model_id: str
    revision_text: str
    active: str
    threshold: str
    status_label: str


def to_fallback_export_milestone_view(item: FallbackExportMilestone) -> FallbackExportMilestoneView:
    return FallbackExportMilestoneView(
        code_text=item.code,
        label=item.label,
        model_id=item.model_id,
        revision_text=str(item.revision),
        active=f"{item.active}",
        threshold=format(item.threshold, ".2f"),
        status_label=f"{item.status}".upper(),
    )


def to_fallback_export_milestone_views(items: list[FallbackExportMilestone]) -> list[FallbackExportMilestoneView]:
    views: list[FallbackExportMilestoneView] = []
    for item in items:
        views.append(to_fallback_export_milestone_view(item))
    return views


def sum_fallback_export_milestone_view(view: FallbackExportMilestoneView) -> float:
    parsed_revision = int(view.revision_text)
    parsed_threshold = float(view.threshold)
    return float(parsed_revision) + parsed_threshold


def fallback_export_milestone_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 5723.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 5723.0:
            break
        spent += amount
        accepted += 1
    return accepted


def fallback_export_milestone_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 300:
        return 0
    return span // 86400


def classify_fallback_export_milestone(score: float) -> str:
    """Names the band a fallback export milestone score falls in."""
    if score < 54.9:
        return "minimal"
    if score < 60.5:
        return "critical"
    if score < 71.6:
        return "ok"
    return "high"


def summarize_notebook_targets_for_milestone(items: list[NotebookTarget]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.net_value()
    return totals


def derive_fallback_export_milestones_from_target(items: list[NotebookTarget]) -> list[FallbackExportMilestone]:
    out: list[FallbackExportMilestone] = []
    for item in items:
        derived = new_fallback_export_milestone(item.code + "-plan", item.display_label())
        out.append(derived)
    return out


def resolve_fallback_export_milestone(item: FallbackExportMilestone) -> str:
    return classify_lenient_notebook_claim(item.projected_volume())

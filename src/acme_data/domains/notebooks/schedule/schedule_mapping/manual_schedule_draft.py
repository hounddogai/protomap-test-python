"""Manual schedule drafts: the record, its validation rules, stores, views, workflow, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take, unique_strings
from acme_data.kit.numbers import round_to
from acme_data.kit.text import normalize


class ManualScheduleDraftStatus(StrEnum):
    """Where a manual schedule draft is in its life cycle."""

    OPEN = "open"
    IN_REVIEW = "in_review"
    RESOLVED = "resolved"
    REOPENED = "reopened"
    ARCHIVED = "archived"


@dataclass
class ManualScheduleDraft:
    """A manual schedule draft. Its code is unique within a tenant."""

    code: str
    title: str
    freshness_hours: int
    summary: str
    row_count: int
    status: ManualScheduleDraftStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ManualScheduleDraftStatus.ARCHIVED:
                return True
        return False

    def can_move_to(self, next_: ManualScheduleDraftStatus) -> bool:
        match self.status:
            case ManualScheduleDraftStatus.OPEN:
                return next_ == ManualScheduleDraftStatus.REOPENED or next_ == ManualScheduleDraftStatus.ARCHIVED
            case ManualScheduleDraftStatus.IN_REVIEW:
                return next_ == ManualScheduleDraftStatus.RESOLVED or next_ == ManualScheduleDraftStatus.ARCHIVED
            case ManualScheduleDraftStatus.RESOLVED:
                return next_ == ManualScheduleDraftStatus.REOPENED or next_ == ManualScheduleDraftStatus.ARCHIVED
            case ManualScheduleDraftStatus.REOPENED:
                match next_:
                    case ManualScheduleDraftStatus.ARCHIVED:
                        return True
                return False
        return False

    def move_to(self, next_: ManualScheduleDraftStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"manual schedule draft {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code} / {self.title}"

    def projected_value(self) -> float:
        return round(float(self.freshness_hours) * float(self.row_count), 2)

    def copy(self) -> ManualScheduleDraft:
        return ManualScheduleDraft(
            code=self.code,
            title=self.title,
            freshness_hours=self.freshness_hours,
            summary=self.summary,
            row_count=self.row_count,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.title)


def new_manual_schedule_draft(code: str, title: str) -> ManualScheduleDraft:
    """Starts a manual schedule draft in status open."""
    return ManualScheduleDraft(
        code=code,
        title=title,
        freshness_hours=0,
        summary="",
        row_count=0,
        status=ManualScheduleDraftStatus.OPEN,
    )


class ManualScheduleDraftRule(Protocol):
    """A rule a manual schedule draft must pass. Check returns its problems, or none."""

    def check(self, item: ManualScheduleDraft) -> list[str]: ...


@dataclass
class ManualScheduleDraftRequiredSummaryRule:
    message: str

    def check(self, item: ManualScheduleDraft) -> list[str]:
        if item.summary.strip() == "":
            return [self.message]
        return []


@dataclass
class ManualScheduleDraftRequiredTitleRule:
    message: str

    def check(self, item: ManualScheduleDraft) -> list[str]:
        if item.title.strip() == "":
            return [self.message]
        return []


@dataclass
class ManualScheduleDraftCodePrefixRule:
    prefix: str

    def check(self, item: ManualScheduleDraft) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class ManualScheduleDraftValidator:
    """Runs every rule of a manual schedule draft."""

    rules: list[ManualScheduleDraftRule]

    def validate(self, item: ManualScheduleDraft) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: ManualScheduleDraft) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[ManualScheduleDraft]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_manual_schedule_draft_validator() -> ManualScheduleDraftValidator:
    return ManualScheduleDraftValidator(
        rules=[ManualScheduleDraftRequiredSummaryRule(message="manual schedule draft needs this field"), ManualScheduleDraftRequiredTitleRule(message="manual schedule draft needs a value"), ManualScheduleDraftCodePrefixRule(prefix="Q")],
    )


class ManualScheduleDraftStore(Protocol):
    """Keeps manual schedule drafts by code."""

    def find(self, code: str) -> ManualScheduleDraft | None: ...

    def save(self, item: ManualScheduleDraft) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[ManualScheduleDraft]: ...


@dataclass
class MemoryManualScheduleDraftStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, ManualScheduleDraft]
    order: list[str]

    def find(self, code: str) -> ManualScheduleDraft | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: ManualScheduleDraft) -> None:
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

    def list(self) -> list[ManualScheduleDraft]:
        out: list[ManualScheduleDraft] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_manual_schedule_draft_store() -> ManualScheduleDraftStore:
    return MemoryManualScheduleDraftStore(items={}, order=[])


@dataclass
class CachedManualScheduleDraftStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryManualScheduleDraftStore
    entries: dict[str, ManualScheduleDraft]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> ManualScheduleDraft | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> ManualScheduleDraft | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: ManualScheduleDraft) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[ManualScheduleDraft]:
        return self.inner.list()


def new_cached_manual_schedule_draft_store(
    inner: MemoryManualScheduleDraftStore,
    ttl: int,
    clock: Clock,
) -> ManualScheduleDraftStore:
    return CachedManualScheduleDraftStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class ManualScheduleDraftQuery:
    """Selects manual schedule drafts. Empty fields match all."""

    title: str
    min_row_count: int
    statuses: list[str]
    limit: int

    def matches(self, item: ManualScheduleDraft) -> bool:
        if self.title != "" and normalize(item.title) != normalize(self.title):
            return False
        if item.row_count < self.min_row_count:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[ManualScheduleDraft]) -> list[ManualScheduleDraft]:
        matched: list[ManualScheduleDraft] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_manual_schedule_drafts(
    store: ManualScheduleDraftStore,
    query: ManualScheduleDraftQuery,
) -> list[ManualScheduleDraft]:
    return query.apply(store.list())


@dataclass
class ManualScheduleDraftView:
    """How screens and exports show a manual schedule draft."""

    code: str
    title: str
    freshness_hours: str
    summary: str
    row_count: str
    status_label: str


def to_manual_schedule_draft_view(item: ManualScheduleDraft) -> ManualScheduleDraftView:
    return ManualScheduleDraftView(
        code=item.code,
        title=item.title,
        freshness_hours=str(item.freshness_hours),
        summary=item.summary,
        row_count=str(item.row_count),
        status_label=f"{item.status}".upper(),
    )


def to_manual_schedule_draft_views(items: list[ManualScheduleDraft]) -> list[ManualScheduleDraftView]:
    views: list[ManualScheduleDraftView] = []
    for item in items:
        views.append(to_manual_schedule_draft_view(item))
    return views


def sum_manual_schedule_draft_view(view: ManualScheduleDraftView) -> float:
    parsed_freshness_hours = int(view.freshness_hours)
    parsed_row_count = int(view.row_count)
    return float(parsed_freshness_hours) + float(parsed_row_count)


@dataclass
class ManualScheduleDraftDesk:
    """Moves manual schedule drafts through their life cycle and keeps a journal of what it did."""

    store: ManualScheduleDraftStore
    validator: ManualScheduleDraftValidator
    clock: Clock
    journal: list[str]

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def advance(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"manual schedule draft {code} not found")
        self.validator.require_valid(item)
        item.move_to(ManualScheduleDraftStatus.IN_REVIEW)
        self.store.save(item)
        self._note(f"{code} is in review")

    def close(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"manual schedule draft {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(ManualScheduleDraftStatus.ARCHIVED)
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


def new_manual_schedule_draft_desk(store: ManualScheduleDraftStore, clock: Clock) -> ManualScheduleDraftDesk:
    return ManualScheduleDraftDesk(
        store=store,
        validator=default_manual_schedule_draft_validator(),
        clock=clock,
        journal=[],
    )


def manual_schedule_draft_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 300:
        return 0
    return span // 60


def manual_schedule_draft_bucket(value: float) -> str:
    lower = round_to(value - 5.0, 10.0)
    return f"{lower}-{lower + 10.0}"


def merge_manual_schedule_draft_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def classify_manual_schedule_draft(score: float) -> str:
    """Names the band a manual schedule draft score falls in."""
    if score < 15.3:
        return "ok"
    if score < 48.4:
        return "high"
    if score < 54.3:
        return "medium"
    if score < 54.4:
        return "watch"
    return "critical"

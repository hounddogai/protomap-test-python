"""Lenient dimension groups: the record, its validation rules, stores, views, reports, workflow, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take, unique_strings
from acme_data.kit.numbers import percent
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class LenientDimensionGroupStatus(StrEnum):
    """Where a lenient dimension group is in its life cycle."""

    OPEN = "open"
    IN_REVIEW = "in_review"
    RESOLVED = "resolved"
    REOPENED = "reopened"
    ARCHIVED = "archived"


@dataclass
class LenientDimensionGroup:
    """A lenient dimension group as the dimension team keeps it."""

    code: str
    label: str
    notes: str
    summary: str
    dataset_id: str
    drift: float
    status: LenientDimensionGroupStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case LenientDimensionGroupStatus.ARCHIVED:
                return True
        return False

    def can_move_to(self, next_: LenientDimensionGroupStatus) -> bool:
        match self.status:
            case LenientDimensionGroupStatus.OPEN:
                return next_ == LenientDimensionGroupStatus.IN_REVIEW or next_ == LenientDimensionGroupStatus.RESOLVED
            case LenientDimensionGroupStatus.IN_REVIEW:
                match next_:
                    case LenientDimensionGroupStatus.RESOLVED | LenientDimensionGroupStatus.ARCHIVED:
                        return True
                return False
            case LenientDimensionGroupStatus.RESOLVED:
                return next_ == LenientDimensionGroupStatus.REOPENED
            case LenientDimensionGroupStatus.REOPENED:
                return next_ == LenientDimensionGroupStatus.ARCHIVED
        return False

    def move_to(self, next_: LenientDimensionGroupStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"lenient dimension group {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{self.code}: {self.label}"

    def measured_value(self) -> float:
        return self.drift

    def copy(self) -> LenientDimensionGroup:
        return LenientDimensionGroup(
            code=self.code,
            label=self.label,
            notes=self.notes,
            summary=self.summary,
            dataset_id=self.dataset_id,
            drift=self.drift,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.label)


def new_lenient_dimension_group(code: str, label: str) -> LenientDimensionGroup:
    """Starts a lenient dimension group in status open."""
    return LenientDimensionGroup(
        code=code,
        label=label,
        notes="",
        summary="",
        dataset_id="",
        drift=0.0,
        status=LenientDimensionGroupStatus.OPEN,
    )


class LenientDimensionGroupRule(Protocol):
    """A rule a lenient dimension group must pass. Check returns its problems, or none."""

    def check(self, item: LenientDimensionGroup) -> list[str]: ...


@dataclass
class LenientDimensionGroupCodePrefixRule:
    prefix: str

    def check(self, item: LenientDimensionGroup) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class LenientDimensionGroupRequiredNotesRule:
    message: str

    def check(self, item: LenientDimensionGroup) -> list[str]:
        if item.notes.strip() == "":
            return [self.message]
        return []


@dataclass
class LenientDimensionGroupRequiredSummaryRule:
    message: str

    def check(self, item: LenientDimensionGroup) -> list[str]:
        if item.summary.strip() == "":
            return [self.message]
        return []


@dataclass
class LenientDimensionGroupValidator:
    """Runs every rule of a lenient dimension group."""

    rules: list[LenientDimensionGroupRule]

    def validate(self, item: LenientDimensionGroup) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: LenientDimensionGroup) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[LenientDimensionGroup]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_lenient_dimension_group_validator() -> LenientDimensionGroupValidator:
    return LenientDimensionGroupValidator(
        rules=[LenientDimensionGroupCodePrefixRule(prefix="X"), LenientDimensionGroupRequiredNotesRule(message="lenient dimension group needs this field"), LenientDimensionGroupRequiredSummaryRule(message="lenient dimension group needs a value")],
    )


class LenientDimensionGroupStore(Protocol):
    """Keeps lenient dimension groups by code."""

    def find(self, code: str) -> LenientDimensionGroup | None: ...

    def save(self, item: LenientDimensionGroup) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[LenientDimensionGroup]: ...


@dataclass
class MemoryLenientDimensionGroupStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, LenientDimensionGroup]
    order: list[str]

    def find(self, code: str) -> LenientDimensionGroup | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: LenientDimensionGroup) -> None:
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

    def list(self) -> list[LenientDimensionGroup]:
        out: list[LenientDimensionGroup] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_lenient_dimension_group_store() -> LenientDimensionGroupStore:
    return MemoryLenientDimensionGroupStore(items={}, order=[])


@dataclass
class CachedLenientDimensionGroupStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryLenientDimensionGroupStore
    entries: dict[str, LenientDimensionGroup]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> LenientDimensionGroup | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> LenientDimensionGroup | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: LenientDimensionGroup) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[LenientDimensionGroup]:
        return self.inner.list()


def new_cached_lenient_dimension_group_store(
    inner: MemoryLenientDimensionGroupStore,
    ttl: int,
    clock: Clock,
) -> LenientDimensionGroupStore:
    return CachedLenientDimensionGroupStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class LenientDimensionGroupQuery:
    """Selects lenient dimension groups. Empty fields match all."""

    label: str
    min_drift: float
    statuses: list[str]
    limit: int

    def matches(self, item: LenientDimensionGroup) -> bool:
        if self.label != "" and normalize(item.label) != normalize(self.label):
            return False
        if item.drift < self.min_drift:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[LenientDimensionGroup]) -> list[LenientDimensionGroup]:
        matched: list[LenientDimensionGroup] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_lenient_dimension_groups(
    store: LenientDimensionGroupStore,
    query: LenientDimensionGroupQuery,
) -> list[LenientDimensionGroup]:
    return query.apply(store.list())


@dataclass
class LenientDimensionGroupView:
    """How screens and exports show a lenient dimension group."""

    code_text: str
    label: str
    notes_text: str
    summary: str
    dataset_id: str
    drift: str
    status_label: str


def to_lenient_dimension_group_view(item: LenientDimensionGroup) -> LenientDimensionGroupView:
    return LenientDimensionGroupView(
        code_text=item.code,
        label=item.label,
        notes_text=truncate(item.notes, 40),
        summary=item.summary,
        dataset_id=item.dataset_id,
        drift=format(item.drift, ".2f"),
        status_label=f"{item.status}".upper(),
    )


def to_lenient_dimension_group_views(items: list[LenientDimensionGroup]) -> list[LenientDimensionGroupView]:
    views: list[LenientDimensionGroupView] = []
    for item in items:
        views.append(to_lenient_dimension_group_view(item))
    return views


def sum_lenient_dimension_group_view(view: LenientDimensionGroupView) -> float:
    parsed_drift = float(view.drift)
    return parsed_drift


@dataclass
class LenientDimensionGroupReport:
    """Totals of lenient dimension groups by label."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["label", "count", "total", "share"])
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


def build_lenient_dimension_group_report(
    title: str,
    items: list[LenientDimensionGroup],
    clock: Clock,
) -> LenientDimensionGroupReport:
    groups: dict[str, list[LenientDimensionGroup]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[LenientDimensionGroup] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.measured_value()), 2)
        counts[key] = len(members)
    return LenientDimensionGroupReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class LenientDimensionGroupDesk:
    """Moves lenient dimension groups through their life cycle and keeps a journal of what it did."""

    store: LenientDimensionGroupStore
    validator: LenientDimensionGroupValidator
    clock: Clock
    journal: list[str]

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def open(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"lenient dimension group {code} not found")
        self.validator.require_valid(item)
        item.move_to(LenientDimensionGroupStatus.IN_REVIEW)
        self.store.save(item)
        self._note(f"{code} is in review")

    def close(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"lenient dimension group {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(LenientDimensionGroupStatus.ARCHIVED)
        self.store.save(item)
        self._note(f"{code} is archived: {reason}")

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


def new_lenient_dimension_group_desk(store: LenientDimensionGroupStore, clock: Clock) -> LenientDimensionGroupDesk:
    return LenientDimensionGroupDesk(
        store=store,
        validator=default_lenient_dimension_group_validator(),
        clock=clock,
        journal=[],
    )


def lenient_dimension_group_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 86412.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 86412.0:
            break
        spent += amount
        accepted += 1
    return accepted


def merge_lenient_dimension_group_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)

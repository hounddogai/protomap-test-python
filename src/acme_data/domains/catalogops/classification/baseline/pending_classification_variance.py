"""Pending classification variances: the record, its validation rules, stores, views, reports, workflow, and policies.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take, unique_strings
from acme_data.kit.numbers import clamp, percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class PendingClassificationVarianceStatus(StrEnum):
    """Where a pending classification variance is in its life cycle."""

    OPEN = "open"
    IN_REVIEW = "in_review"
    RESOLVED = "resolved"
    REOPENED = "reopened"
    ARCHIVED = "archived"


@dataclass
class PendingClassificationVariance:
    """The record of a pending classification variance and its current status."""

    code: str
    name: str
    notes: str
    amount: float
    attempts: int
    owner_id: str
    status: PendingClassificationVarianceStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case PendingClassificationVarianceStatus.ARCHIVED:
                return True
        return False

    def can_move_to(self, next_: PendingClassificationVarianceStatus) -> bool:
        match self.status:
            case PendingClassificationVarianceStatus.OPEN:
                match next_:
                    case PendingClassificationVarianceStatus.IN_REVIEW | PendingClassificationVarianceStatus.REOPENED:
                        return True
                return False
            case PendingClassificationVarianceStatus.IN_REVIEW:
                return next_ == PendingClassificationVarianceStatus.ARCHIVED
            case PendingClassificationVarianceStatus.RESOLVED:
                return next_ == PendingClassificationVarianceStatus.ARCHIVED
            case PendingClassificationVarianceStatus.REOPENED:
                match next_:
                    case PendingClassificationVarianceStatus.ARCHIVED:
                        return True
                return False
        return False

    def move_to(self, next_: PendingClassificationVarianceStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"pending classification variance {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code} [{self.name}]"

    def weighted_exposure(self) -> float:
        return round(float(self.attempts) * self.amount, 2)

    def copy(self) -> PendingClassificationVariance:
        return PendingClassificationVariance(
            code=self.code,
            name=self.name,
            notes=self.notes,
            amount=self.amount,
            attempts=self.attempts,
            owner_id=self.owner_id,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.name)


def new_pending_classification_variance(code: str, name: str) -> PendingClassificationVariance:
    """Starts a pending classification variance in status open."""
    return PendingClassificationVariance(
        code=code,
        name=name,
        notes="",
        amount=0.0,
        attempts=0,
        owner_id="",
        status=PendingClassificationVarianceStatus.OPEN,
    )


class PendingClassificationVarianceRule(Protocol):
    """A rule a pending classification variance must pass. Check returns its problems, or none."""

    def check(self, item: PendingClassificationVariance) -> list[str]: ...


@dataclass
class PendingClassificationVarianceRequiredCodeRule:
    message: str

    def check(self, item: PendingClassificationVariance) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class PendingClassificationVarianceRequiredNameRule:
    message: str

    def check(self, item: PendingClassificationVariance) -> list[str]:
        if item.name.strip() == "":
            return [self.message]
        return []


@dataclass
class PendingClassificationVarianceCodePrefixRule:
    prefix: str

    def check(self, item: PendingClassificationVariance) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class PendingClassificationVarianceCodeLengthRule:
    max_length: int

    def check(self, item: PendingClassificationVariance) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class PendingClassificationVarianceValidator:
    """Runs every rule of a pending classification variance."""

    rules: list[PendingClassificationVarianceRule]

    def validate(self, item: PendingClassificationVariance) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: PendingClassificationVariance) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[PendingClassificationVariance]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_pending_classification_variance_validator() -> PendingClassificationVarianceValidator:
    return PendingClassificationVarianceValidator(
        rules=[PendingClassificationVarianceRequiredCodeRule(message="pending classification variance needs an entry"), PendingClassificationVarianceRequiredNameRule(message="pending classification variance needs an entry"), PendingClassificationVarianceCodePrefixRule(prefix="Q"), PendingClassificationVarianceCodeLengthRule(max_length=1000)],
    )


class PendingClassificationVarianceStore(Protocol):
    """Keeps pending classification variances by code."""

    def find(self, code: str) -> PendingClassificationVariance | None: ...

    def save(self, item: PendingClassificationVariance) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[PendingClassificationVariance]: ...


@dataclass
class MemoryPendingClassificationVarianceStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, PendingClassificationVariance]
    order: list[str]

    def find(self, code: str) -> PendingClassificationVariance | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: PendingClassificationVariance) -> None:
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

    def list(self) -> list[PendingClassificationVariance]:
        out: list[PendingClassificationVariance] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_pending_classification_variance_store() -> PendingClassificationVarianceStore:
    return MemoryPendingClassificationVarianceStore(items={}, order=[])


@dataclass
class CachedPendingClassificationVarianceStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryPendingClassificationVarianceStore
    entries: dict[str, PendingClassificationVariance]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> PendingClassificationVariance | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> PendingClassificationVariance | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: PendingClassificationVariance) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[PendingClassificationVariance]:
        return self.inner.list()


def new_cached_pending_classification_variance_store(
    inner: MemoryPendingClassificationVarianceStore,
    ttl: int,
    clock: Clock,
) -> PendingClassificationVarianceStore:
    return CachedPendingClassificationVarianceStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class PendingClassificationVarianceQuery:
    """Selects pending classification variances. Empty fields match all."""

    name: str
    min_attempts: int
    statuses: list[str]
    limit: int

    def matches(self, item: PendingClassificationVariance) -> bool:
        if self.name != "" and normalize(item.name) != normalize(self.name):
            return False
        if item.attempts < self.min_attempts:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[PendingClassificationVariance]) -> list[PendingClassificationVariance]:
        matched: list[PendingClassificationVariance] = filter_items(
            items,
            lambda candidate: self.matches(candidate),
        )
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_pending_classification_variances(
    store: PendingClassificationVarianceStore,
    query: PendingClassificationVarianceQuery,
) -> list[PendingClassificationVariance]:
    return query.apply(store.list())


@dataclass
class PendingClassificationVarianceView:
    """How screens and exports show a pending classification variance."""

    code: str
    name_text: str
    notes: str
    amount: str
    attempts: str
    owner_id: str
    status_label: str


def to_pending_classification_variance_view(
    item: PendingClassificationVariance,
) -> PendingClassificationVarianceView:
    return PendingClassificationVarianceView(
        code=truncate(item.code, 40),
        name_text=item.name,
        notes=item.notes,
        amount=format(item.amount, ".2f"),
        attempts=str(item.attempts),
        owner_id=item.owner_id,
        status_label=f"{item.status}".upper(),
    )


def to_pending_classification_variance_views(
    items: list[PendingClassificationVariance],
) -> list[PendingClassificationVarianceView]:
    views: list[PendingClassificationVarianceView] = []
    for item in items:
        views.append(to_pending_classification_variance_view(item))
    return views


def sum_pending_classification_variance_view(view: PendingClassificationVarianceView) -> float:
    parsed_amount = float(view.amount)
    parsed_attempts = int(view.attempts)
    return parsed_amount + float(parsed_attempts)


@dataclass
class PendingClassificationVarianceReport:
    """Totals of pending classification variances by name."""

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


def build_pending_classification_variance_report(
    title: str,
    items: list[PendingClassificationVariance],
    clock: Clock,
) -> PendingClassificationVarianceReport:
    groups: dict[str, list[PendingClassificationVariance]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[PendingClassificationVariance] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.weighted_exposure()), 2)
        counts[key] = len(members)
    return PendingClassificationVarianceReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class PendingClassificationVarianceDesk:
    """Moves pending classification variances through their life cycle and keeps a journal of what it did."""

    store: PendingClassificationVarianceStore
    validator: PendingClassificationVarianceValidator
    clock: Clock
    journal: list[str]

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def open(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"pending classification variance {code} not found")
        self.validator.require_valid(item)
        item.move_to(PendingClassificationVarianceStatus.IN_REVIEW)
        self.store.save(item)
        self._note(f"{code} is in review")

    def finish(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"pending classification variance {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(PendingClassificationVarianceStatus.ARCHIVED)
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


def new_pending_classification_variance_desk(
    store: PendingClassificationVarianceStore,
    clock: Clock,
) -> PendingClassificationVarianceDesk:
    return PendingClassificationVarianceDesk(
        store=store,
        validator=default_pending_classification_variance_validator(),
        clock=clock,
        journal=[],
    )


def merge_pending_classification_variance_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def pending_classification_variance_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 10)) * 2.48
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def pending_classification_variance_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 300:
        return 0
    return span // 60


def pending_classification_variance_bucket(value: float) -> str:
    lower = round_to(value - 5.0, 10.0)
    return f"{lower}-{lower + 10.0}"

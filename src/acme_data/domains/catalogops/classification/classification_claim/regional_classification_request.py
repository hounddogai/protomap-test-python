"""Regional classification requests: the record, its validation rules, stores, views, reports, workflow, and policies.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take, unique_strings
from acme_data.kit.numbers import percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class RegionalClassificationRequestStatus(StrEnum):
    """Where a regional classification request is in its life cycle."""

    REQUESTED = "requested"
    GRANTED = "granted"
    REVOKED = "revoked"
    EXPIRED = "expired"


@dataclass
class RegionalClassificationRequest:
    """A regional classification request as the classification team keeps it."""

    code: str
    title: str
    revision: int
    starts_at: int
    budget: float
    updated_at: int
    null_ratio: float
    segment: str
    column: str
    quantity: int
    status: RegionalClassificationRequestStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case RegionalClassificationRequestStatus.EXPIRED:
                return True
        return False

    def can_move_to(self, next_: RegionalClassificationRequestStatus) -> bool:
        match self.status:
            case RegionalClassificationRequestStatus.REQUESTED:
                match next_:
                    case RegionalClassificationRequestStatus.EXPIRED:
                        return True
                return False
            case RegionalClassificationRequestStatus.GRANTED:
                return next_ == RegionalClassificationRequestStatus.REVOKED or next_ == RegionalClassificationRequestStatus.EXPIRED
            case RegionalClassificationRequestStatus.REVOKED:
                return next_ == RegionalClassificationRequestStatus.EXPIRED
        return False

    def move_to(self, next_: RegionalClassificationRequestStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"regional classification request {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.starts_at = int(time.time())
        self.revision += 1

    def label(self) -> str:
        return f"{self.code} ({self.title})"

    def net_volume(self) -> float:
        return round(float(self.starts_at) * self.null_ratio, 2)

    def copy(self) -> RegionalClassificationRequest:
        return RegionalClassificationRequest(
            code=self.code,
            title=self.title,
            revision=self.revision,
            starts_at=self.starts_at,
            budget=self.budget,
            updated_at=self.updated_at,
            null_ratio=self.null_ratio,
            segment=self.segment,
            column=self.column,
            quantity=self.quantity,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.segment)


def new_regional_classification_request(code: str, title: str) -> RegionalClassificationRequest:
    """Starts a regional classification request in status requested."""
    return RegionalClassificationRequest(
        code=code,
        title=title,
        revision=0,
        starts_at=0,
        budget=0.0,
        updated_at=0,
        null_ratio=0.0,
        segment="",
        column="",
        quantity=0,
        status=RegionalClassificationRequestStatus.REQUESTED,
    )


class RegionalClassificationRequestRule(Protocol):
    """A rule a regional classification request must pass. Check returns its problems, or none."""

    def check(self, item: RegionalClassificationRequest) -> list[str]: ...


@dataclass
class RegionalClassificationRequestRequiredSegmentRule:
    message: str

    def check(self, item: RegionalClassificationRequest) -> list[str]:
        if item.segment.strip() == "":
            return [self.message]
        return []


@dataclass
class RegionalClassificationRequestUpdatedAtRangeRule:
    min: int
    max: int

    def check(self, item: RegionalClassificationRequest) -> list[str]:
        value = item.updated_at
        problems: list[str] = []
        if value < self.min:
            problems.append(f"updated at {value} is below {self.min}")
        if value > self.max:
            problems.append(f"updated at {value} is above {self.max}")
        return problems


@dataclass
class RegionalClassificationRequestRequiredCodeRule:
    message: str

    def check(self, item: RegionalClassificationRequest) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class RegionalClassificationRequestBudgetRangeRule:
    min: float
    max: float

    def check(self, item: RegionalClassificationRequest) -> list[str]:
        value = item.budget
        if value < self.min or value > self.max:
            return [f"budget {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class RegionalClassificationRequestRequiredTitleRule:
    message: str

    def check(self, item: RegionalClassificationRequest) -> list[str]:
        if item.title.strip() == "":
            return [self.message]
        return []


@dataclass
class RegionalClassificationRequestValidator:
    """Runs every rule of a regional classification request."""

    rules: list[RegionalClassificationRequestRule]

    def validate(self, item: RegionalClassificationRequest) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: RegionalClassificationRequest) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[RegionalClassificationRequest]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_regional_classification_request_validator() -> RegionalClassificationRequestValidator:
    return RegionalClassificationRequestValidator(
        rules=[RegionalClassificationRequestRequiredSegmentRule(message="regional classification request needs an entry"), RegionalClassificationRequestUpdatedAtRangeRule(min=64, max=255), RegionalClassificationRequestRequiredCodeRule(message="regional classification request needs an entry"), RegionalClassificationRequestBudgetRangeRule(min=6.5, max=124.3), RegionalClassificationRequestRequiredTitleRule(message="regional classification request needs a value")],
    )


class RegionalClassificationRequestStore(Protocol):
    """Keeps regional classification requests by code."""

    def find(self, code: str) -> RegionalClassificationRequest | None: ...

    def save(self, item: RegionalClassificationRequest) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[RegionalClassificationRequest]: ...


@dataclass
class MemoryRegionalClassificationRequestStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, RegionalClassificationRequest]
    order: list[str]

    def find(self, code: str) -> RegionalClassificationRequest | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: RegionalClassificationRequest) -> None:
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

    def list(self) -> list[RegionalClassificationRequest]:
        out: list[RegionalClassificationRequest] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_regional_classification_request_store() -> RegionalClassificationRequestStore:
    return MemoryRegionalClassificationRequestStore(items={}, order=[])


@dataclass
class CachedRegionalClassificationRequestStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryRegionalClassificationRequestStore
    entries: dict[str, RegionalClassificationRequest]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> RegionalClassificationRequest | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> RegionalClassificationRequest | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: RegionalClassificationRequest) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[RegionalClassificationRequest]:
        return self.inner.list()


def new_cached_regional_classification_request_store(
    inner: MemoryRegionalClassificationRequestStore,
    ttl: int,
    clock: Clock,
) -> RegionalClassificationRequestStore:
    return CachedRegionalClassificationRequestStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class RegionalClassificationRequestQuery:
    """Selects regional classification requests. Empty fields match all."""

    segment: str
    min_starts_at: int
    statuses: list[str]
    limit: int

    def matches(self, item: RegionalClassificationRequest) -> bool:
        if self.segment != "" and normalize(item.segment) != normalize(self.segment):
            return False
        if item.starts_at < self.min_starts_at:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[RegionalClassificationRequest]) -> list[RegionalClassificationRequest]:
        matched: list[RegionalClassificationRequest] = filter_items(
            items,
            lambda candidate: self.matches(candidate),
        )
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_regional_classification_requests(
    store: RegionalClassificationRequestStore,
    query: RegionalClassificationRequestQuery,
) -> list[RegionalClassificationRequest]:
    return query.apply(store.list())


@dataclass
class RegionalClassificationRequestView:
    """How screens and exports show a regional classification request."""

    code_text: str
    title: str
    revision: str
    starts_at: str
    budget: str
    updated_at: str
    null_ratio: str
    segment: str
    column: str
    quantity: str
    status_label: str


def to_regional_classification_request_view(
    item: RegionalClassificationRequest,
) -> RegionalClassificationRequestView:
    return RegionalClassificationRequestView(
        code_text=truncate(item.code, 80),
        title=item.title,
        revision=str(item.revision),
        starts_at=str(item.starts_at),
        budget=format(item.budget, ".2f"),
        updated_at=str(item.updated_at),
        null_ratio=format(item.null_ratio, ".2f"),
        segment=item.segment,
        column=item.column,
        quantity=str(item.quantity),
        status_label=f"{item.status}".upper(),
    )


def to_regional_classification_request_views(
    items: list[RegionalClassificationRequest],
) -> list[RegionalClassificationRequestView]:
    views: list[RegionalClassificationRequestView] = []
    for item in items:
        views.append(to_regional_classification_request_view(item))
    return views


def sum_regional_classification_request_view(view: RegionalClassificationRequestView) -> float:
    parsed_revision = int(view.revision)
    parsed_starts_at = int(view.starts_at)
    parsed_budget = float(view.budget)
    return float(parsed_revision) + float(parsed_starts_at) + parsed_budget


@dataclass
class RegionalClassificationRequestReport:
    """Totals of regional classification requests by segment."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["segment", "count", "total", "share"])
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


def build_regional_classification_request_report(
    title: str,
    items: list[RegionalClassificationRequest],
    clock: Clock,
) -> RegionalClassificationRequestReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        if item.is_terminal():
            continue
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.net_volume()
        counts[key] = counts.get(key, 0) + 1
    return RegionalClassificationRequestReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class RegionalClassificationRequestCoordinator:
    """Moves regional classification requests through their life cycle and keeps a journal of what it did."""

    store: RegionalClassificationRequestStore
    validator: RegionalClassificationRequestValidator
    clock: Clock
    journal: list[str]

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def submit(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"regional classification request {code} not found")
        self.validator.require_valid(item)
        item.move_to(RegionalClassificationRequestStatus.GRANTED)
        self.store.save(item)
        self._note(f"{code} is granted")

    def finish(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"regional classification request {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(RegionalClassificationRequestStatus.EXPIRED)
        self.store.save(item)
        self._note(f"{code} is expired: {reason}")

    def audit(self, cutoff: int) -> int:
        changed = 0
        for item in self.store.list():
            if item.is_terminal():
                continue
            if item.starts_at > cutoff:
                continue
            problems = self.validator.validate(item)
            if len(problems) == 0:
                continue
            self._note(f"{item.code} needs attention: {', '.join(problems)}")
            changed += 1
        return changed


def new_regional_classification_request_coordinator(
    store: RegionalClassificationRequestStore,
    clock: Clock,
) -> RegionalClassificationRequestCoordinator:
    return RegionalClassificationRequestCoordinator(
        store=store,
        validator=default_regional_classification_request_validator(),
        clock=clock,
        journal=[],
    )


def regional_classification_request_bucket(value: float) -> str:
    lower = round_to(value - 25.0, 50.0)
    return f"{lower}-{lower + 50.0}"


def merge_regional_classification_request_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def regional_classification_request_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 86735.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 86735.0:
            break
        spent += amount
        accepted += 1
    return accepted

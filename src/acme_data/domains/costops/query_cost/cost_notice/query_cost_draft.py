"""Query cost drafts: the record, its validation rules, stores, views, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take, unique_strings
from acme_data.kit.numbers import clamp
from acme_data.kit.text import normalize


class QueryCostDraftStatus(StrEnum):
    """Where a query cost draft is in its life cycle."""

    PROPOSED = "proposed"
    APPROVED = "approved"
    REJECTED = "rejected"
    WITHDRAWN = "withdrawn"


@dataclass
class QueryCostDraft:
    """A query cost draft. Its code is unique within a tenant."""

    code: str
    label: str
    retries: int
    reviewer: str
    bytes_scanned: int
    active: bool
    status: QueryCostDraftStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case QueryCostDraftStatus.WITHDRAWN:
                return True
        return False

    def can_move_to(self, next_: QueryCostDraftStatus) -> bool:
        match self.status:
            case QueryCostDraftStatus.PROPOSED:
                match next_:
                    case QueryCostDraftStatus.APPROVED:
                        return True
                return False
            case QueryCostDraftStatus.APPROVED:
                return next_ == QueryCostDraftStatus.REJECTED
            case QueryCostDraftStatus.REJECTED:
                match next_:
                    case QueryCostDraftStatus.WITHDRAWN:
                        return True
                return False
        return False

    def move_to(self, next_: QueryCostDraftStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"query cost draft {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{self.code} [{self.label}]"

    def effective_value(self) -> float:
        return round(float(self.bytes_scanned) - float(self.retries), 2)

    def copy(self) -> QueryCostDraft:
        return QueryCostDraft(
            code=self.code,
            label=self.label,
            retries=self.retries,
            reviewer=self.reviewer,
            bytes_scanned=self.bytes_scanned,
            active=self.active,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.label)


def new_query_cost_draft(code: str, label: str) -> QueryCostDraft:
    """Starts a query cost draft in status proposed."""
    return QueryCostDraft(
        code=code,
        label=label,
        retries=0,
        reviewer="",
        bytes_scanned=0,
        active=False,
        status=QueryCostDraftStatus.PROPOSED,
    )


class QueryCostDraftRule(Protocol):
    """A rule a query cost draft must pass. Check returns its problems, or none."""

    def check(self, item: QueryCostDraft) -> list[str]: ...


@dataclass
class QueryCostDraftCodeLengthRule:
    max_length: int

    def check(self, item: QueryCostDraft) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class QueryCostDraftRequiredReviewerRule:
    message: str

    def check(self, item: QueryCostDraft) -> list[str]:
        if item.reviewer.strip() == "":
            return [self.message]
        return []


@dataclass
class QueryCostDraftCodePrefixRule:
    prefix: str

    def check(self, item: QueryCostDraft) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class QueryCostDraftRequiredLabelRule:
    message: str

    def check(self, item: QueryCostDraft) -> list[str]:
        if item.label.strip() == "":
            return [self.message]
        return []


@dataclass
class QueryCostDraftValidator:
    """Runs every rule of a query cost draft."""

    rules: list[QueryCostDraftRule]

    def validate(self, item: QueryCostDraft) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: QueryCostDraft) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[QueryCostDraft]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_query_cost_draft_validator() -> QueryCostDraftValidator:
    return QueryCostDraftValidator(
        rules=[QueryCostDraftCodeLengthRule(max_length=80), QueryCostDraftRequiredReviewerRule(message="query cost draft needs an entry"), QueryCostDraftCodePrefixRule(prefix="OPS"), QueryCostDraftRequiredLabelRule(message="query cost draft needs a value")],
    )


class QueryCostDraftStore(Protocol):
    """Keeps query cost drafts by code."""

    def find(self, code: str) -> QueryCostDraft | None: ...

    def save(self, item: QueryCostDraft) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[QueryCostDraft]: ...


@dataclass
class MemoryQueryCostDraftStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, QueryCostDraft]
    order: list[str]

    def find(self, code: str) -> QueryCostDraft | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: QueryCostDraft) -> None:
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

    def list(self) -> list[QueryCostDraft]:
        out: list[QueryCostDraft] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_query_cost_draft_store() -> QueryCostDraftStore:
    return MemoryQueryCostDraftStore(items={}, order=[])


@dataclass
class CachedQueryCostDraftStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryQueryCostDraftStore
    entries: dict[str, QueryCostDraft]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> QueryCostDraft | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> QueryCostDraft | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: QueryCostDraft) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[QueryCostDraft]:
        return self.inner.list()


def new_cached_query_cost_draft_store(
    inner: MemoryQueryCostDraftStore,
    ttl: int,
    clock: Clock,
) -> QueryCostDraftStore:
    return CachedQueryCostDraftStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class QueryCostDraftQuery:
    """Selects query cost drafts. Empty fields match all."""

    label: str
    min_retries: int
    statuses: list[str]
    limit: int

    def matches(self, item: QueryCostDraft) -> bool:
        if self.label != "" and normalize(item.label) != normalize(self.label):
            return False
        if item.retries < self.min_retries:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[QueryCostDraft]) -> list[QueryCostDraft]:
        matched: list[QueryCostDraft] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_query_cost_drafts(store: QueryCostDraftStore, query: QueryCostDraftQuery) -> list[QueryCostDraft]:
    return query.apply(store.list())


@dataclass
class QueryCostDraftView:
    """How screens and exports show a query cost draft."""

    code: str
    label: str
    retries_text: str
    reviewer: str
    bytes_scanned_text: str
    active: str
    status_label: str


def to_query_cost_draft_view(item: QueryCostDraft) -> QueryCostDraftView:
    return QueryCostDraftView(
        code=item.code,
        label=item.label,
        retries_text=str(item.retries),
        reviewer=item.reviewer,
        bytes_scanned_text=str(item.bytes_scanned),
        active=f"{item.active}",
        status_label=f"{item.status}".upper(),
    )


def to_query_cost_draft_views(items: list[QueryCostDraft]) -> list[QueryCostDraftView]:
    views: list[QueryCostDraftView] = []
    for item in items:
        views.append(to_query_cost_draft_view(item))
    return views


def sum_query_cost_draft_view(view: QueryCostDraftView) -> float:
    parsed_retries = int(view.retries_text)
    parsed_bytes_scanned = int(view.bytes_scanned_text)
    return float(parsed_retries) + float(parsed_bytes_scanned)


def query_cost_draft_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 900:
        return 0
    return span // 60


def classify_query_cost_draft(score: float) -> str:
    """Names the band a query cost draft score falls in."""
    if score < 7.8:
        return "ok"
    if score < 22.0:
        return "medium"
    if score < 24.7:
        return "low"
    if score < 37.3:
        return "minimal"
    return "elevated"


def merge_query_cost_draft_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def query_cost_draft_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 10)) * 0.88
    if not active:
        weight = weight / 2.0
    return round(weight, 2)

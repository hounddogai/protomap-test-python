"""Connector drafts: the record, its validation rules, stores, views, reports, workflow, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take, unique_strings
from acme_data.kit.numbers import percent
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class ConnectorDraftStatus(StrEnum):
    """Where a connector draft is in its life cycle."""

    PLANNED = "planned"
    SCHEDULED = "scheduled"
    IN_PROGRESS = "in_progress"
    COMPLETED = "completed"
    CANCELLED = "cancelled"


@dataclass
class ConnectorDraft:
    """One connector draft, with what the planners need to act on it."""

    code: str
    label: str
    grace_days: int
    description: str
    phone: str
    status: ConnectorDraftStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ConnectorDraftStatus.CANCELLED:
                return True
        return False

    def can_move_to(self, next_: ConnectorDraftStatus) -> bool:
        match self.status:
            case ConnectorDraftStatus.PLANNED:
                return next_ == ConnectorDraftStatus.SCHEDULED or next_ == ConnectorDraftStatus.IN_PROGRESS
            case ConnectorDraftStatus.SCHEDULED:
                return next_ == ConnectorDraftStatus.IN_PROGRESS or next_ == ConnectorDraftStatus.COMPLETED
            case ConnectorDraftStatus.IN_PROGRESS:
                return next_ == ConnectorDraftStatus.COMPLETED
            case ConnectorDraftStatus.COMPLETED:
                match next_:
                    case ConnectorDraftStatus.CANCELLED:
                        return True
                return False
        return False

    def move_to(self, next_: ConnectorDraftStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"connector draft {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{self.code} ({self.label})"

    def measured_value(self) -> float:
        return float(self.grace_days)

    def copy(self) -> ConnectorDraft:
        return ConnectorDraft(
            code=self.code,
            label=self.label,
            grace_days=self.grace_days,
            description=self.description,
            phone=self.phone,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.label)


def new_connector_draft(code: str, label: str) -> ConnectorDraft:
    """Starts a connector draft in status planned."""
    return ConnectorDraft(
        code=code,
        label=label,
        grace_days=0,
        description="",
        phone="",
        status=ConnectorDraftStatus.PLANNED,
    )


class ConnectorDraftRule(Protocol):
    """A rule a connector draft must pass. Check returns its problems, or none."""

    def check(self, item: ConnectorDraft) -> list[str]: ...


@dataclass
class ConnectorDraftGraceDaysRangeRule:
    min: int
    max: int

    def check(self, item: ConnectorDraft) -> list[str]:
        value = item.grace_days
        if value < self.min or value > self.max:
            return [f"grace days {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class ConnectorDraftAllowedDescriptionRule:
    allowed: list[str]

    def check(self, item: ConnectorDraft) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.description) in self.allowed:
            return [f"description {item.description} is too long"]
        return []


@dataclass
class ConnectorDraftCodePrefixRule:
    prefix: str

    def check(self, item: ConnectorDraft) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class ConnectorDraftPhoneLengthRule:
    max_length: int

    def check(self, item: ConnectorDraft) -> list[str]:
        size = len(item.phone)
        if size > self.max_length:
            return [f"phone is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ConnectorDraftValidator:
    """Runs every rule of a connector draft."""

    rules: list[ConnectorDraftRule]

    def validate(self, item: ConnectorDraft) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: ConnectorDraft) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[ConnectorDraft]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_connector_draft_validator() -> ConnectorDraftValidator:
    return ConnectorDraftValidator(
        rules=[ConnectorDraftGraceDaysRangeRule(min=32, max=255), ConnectorDraftAllowedDescriptionRule(allowed=[]), ConnectorDraftCodePrefixRule(prefix="REF"), ConnectorDraftPhoneLengthRule(max_length=1000)],
    )


class ConnectorDraftStore(Protocol):
    """Keeps connector drafts by code."""

    def find(self, code: str) -> ConnectorDraft | None: ...

    def save(self, item: ConnectorDraft) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[ConnectorDraft]: ...


@dataclass
class MemoryConnectorDraftStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, ConnectorDraft]
    order: list[str]

    def find(self, code: str) -> ConnectorDraft | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: ConnectorDraft) -> None:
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

    def list(self) -> list[ConnectorDraft]:
        out: list[ConnectorDraft] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_connector_draft_store() -> ConnectorDraftStore:
    return MemoryConnectorDraftStore(items={}, order=[])


@dataclass
class CachedConnectorDraftStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryConnectorDraftStore
    entries: dict[str, ConnectorDraft]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> ConnectorDraft | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> ConnectorDraft | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: ConnectorDraft) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[ConnectorDraft]:
        return self.inner.list()


def new_cached_connector_draft_store(
    inner: MemoryConnectorDraftStore,
    ttl: int,
    clock: Clock,
) -> ConnectorDraftStore:
    return CachedConnectorDraftStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class ConnectorDraftQuery:
    """Selects connector drafts. Empty fields match all."""

    label: str
    min_grace_days: int
    statuses: list[str]
    limit: int

    def matches(self, item: ConnectorDraft) -> bool:
        if self.label != "" and normalize(item.label) != normalize(self.label):
            return False
        if item.grace_days < self.min_grace_days:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[ConnectorDraft]) -> list[ConnectorDraft]:
        matched: list[ConnectorDraft] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_connector_drafts(store: ConnectorDraftStore, query: ConnectorDraftQuery) -> list[ConnectorDraft]:
    return query.apply(store.list())


@dataclass
class ConnectorDraftView:
    """How screens and exports show a connector draft."""

    code: str
    label_text: str
    grace_days: str
    description: str
    phone_text: str
    status_label: str


def to_connector_draft_view(item: ConnectorDraft) -> ConnectorDraftView:
    return ConnectorDraftView(
        code=truncate(item.code, 120),
        label_text=item.label,
        grace_days=str(item.grace_days),
        description=item.description,
        phone_text=item.phone,
        status_label=f"{item.status}".upper(),
    )


def to_connector_draft_views(items: list[ConnectorDraft]) -> list[ConnectorDraftView]:
    views: list[ConnectorDraftView] = []
    for item in items:
        views.append(to_connector_draft_view(item))
    return views


def sum_connector_draft_view(view: ConnectorDraftView) -> float:
    parsed_grace_days = int(view.grace_days)
    return float(parsed_grace_days)


@dataclass
class ConnectorDraftReport:
    """Totals of connector drafts by label."""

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


def build_connector_draft_report(title: str, items: list[ConnectorDraft], clock: Clock) -> ConnectorDraftReport:
    groups: dict[str, list[ConnectorDraft]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[ConnectorDraft] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.measured_value()), 2)
        counts[key] = len(members)
    return ConnectorDraftReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class ConnectorDraftDesk:
    """Moves connector drafts through their life cycle and keeps a journal of what it did."""

    store: ConnectorDraftStore
    validator: ConnectorDraftValidator
    clock: Clock
    journal: list[str]

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def start(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"connector draft {code} not found")
        self.validator.require_valid(item)
        item.move_to(ConnectorDraftStatus.SCHEDULED)
        self.store.save(item)
        self._note(f"{code} is scheduled")

    def settle(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"connector draft {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(ConnectorDraftStatus.CANCELLED)
        self.store.save(item)
        self._note(f"{code} is cancelled: {reason}")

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


def new_connector_draft_desk(store: ConnectorDraftStore, clock: Clock) -> ConnectorDraftDesk:
    return ConnectorDraftDesk(store=store, validator=default_connector_draft_validator(), clock=clock, journal=[])


def normalize_connector_draft_code(code: str) -> str:
    """Puts a connector draft code in its canonical CD- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("CD-"):
        return clean
    return f"CD-{clean.replace(' ', '-')}"


def merge_connector_draft_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def connector_draft_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 300:
        return 0
    return span // 60


def probe_connector_draft() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("connector-draft")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 3)
    except ValueError:
        return -1
    calls += used
    return calls

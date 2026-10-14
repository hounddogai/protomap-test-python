"""Default audit windows: the record, its validation rules, stores, views, reports, workflow, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take, unique_strings
from acme_data.kit.numbers import percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class DefaultAuditWindowStatus(StrEnum):
    """Where a default audit window is in its life cycle."""

    REQUESTED = "requested"
    GRANTED = "granted"
    REVOKED = "revoked"
    EXPIRED = "expired"


@dataclass
class DefaultAuditWindow:
    """One default audit window, with what the planners need to act on it."""

    code: str
    title: str
    score: float
    source: str
    currency: str
    schema_version: int
    sequence: int
    rate: float
    drift: float
    margin: float
    archived: bool
    status: DefaultAuditWindowStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case DefaultAuditWindowStatus.EXPIRED:
                return True
        return False

    def can_move_to(self, next_: DefaultAuditWindowStatus) -> bool:
        match self.status:
            case DefaultAuditWindowStatus.REQUESTED:
                return next_ == DefaultAuditWindowStatus.EXPIRED
            case DefaultAuditWindowStatus.GRANTED:
                match next_:
                    case DefaultAuditWindowStatus.EXPIRED:
                        return True
                return False
            case DefaultAuditWindowStatus.REVOKED:
                return next_ == DefaultAuditWindowStatus.EXPIRED
        return False

    def move_to(self, next_: DefaultAuditWindowStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"default audit window {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.schema_version += 1

    def label(self) -> str:
        return f"{self.code} ({self.title})"

    def effective_exposure(self) -> float:
        return round(self.margin + self.score, 2)

    def copy(self) -> DefaultAuditWindow:
        return DefaultAuditWindow(
            code=self.code,
            title=self.title,
            score=self.score,
            source=self.source,
            currency=self.currency,
            schema_version=self.schema_version,
            sequence=self.sequence,
            rate=self.rate,
            drift=self.drift,
            margin=self.margin,
            archived=self.archived,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.source)


def new_default_audit_window(code: str, title: str) -> DefaultAuditWindow:
    """Starts a default audit window in status requested."""
    return DefaultAuditWindow(
        code=code,
        title=title,
        score=0.0,
        source="",
        currency="",
        schema_version=0,
        sequence=0,
        rate=0.0,
        drift=0.0,
        margin=0.0,
        archived=False,
        status=DefaultAuditWindowStatus.REQUESTED,
    )


class DefaultAuditWindowRule(Protocol):
    """A rule a default audit window must pass. Check returns its problems, or none."""

    def check(self, item: DefaultAuditWindow) -> list[str]: ...


@dataclass
class DefaultAuditWindowCurrencyLengthRule:
    max_length: int

    def check(self, item: DefaultAuditWindow) -> list[str]:
        size = len(item.currency)
        if size > self.max_length:
            return [f"currency is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class DefaultAuditWindowArchivedGuardRule:
    limit: float

    def check(self, item: DefaultAuditWindow) -> list[str]:
        if item.archived and item.score > self.limit:
            return [f"score {item.score} exceeds {self.limit} while archived"]
        return []


@dataclass
class DefaultAuditWindowAllowedSourceRule:
    allowed: list[str]

    def check(self, item: DefaultAuditWindow) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.source) in self.allowed:
            return [f"source {item.source} is below minimum"]
        return []


@dataclass
class DefaultAuditWindowCodePrefixRule:
    prefix: str

    def check(self, item: DefaultAuditWindow) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class DefaultAuditWindowValidator:
    """Runs every rule of a default audit window."""

    rules: list[DefaultAuditWindowRule]

    def validate(self, item: DefaultAuditWindow) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: DefaultAuditWindow) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[DefaultAuditWindow]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_default_audit_window_validator() -> DefaultAuditWindowValidator:
    return DefaultAuditWindowValidator(
        rules=[DefaultAuditWindowCurrencyLengthRule(max_length=64), DefaultAuditWindowArchivedGuardRule(limit=2.9), DefaultAuditWindowAllowedSourceRule(allowed=["batched"]), DefaultAuditWindowCodePrefixRule(prefix="Q")],
    )


class DefaultAuditWindowStore(Protocol):
    """Keeps default audit windows by code."""

    def find(self, code: str) -> DefaultAuditWindow | None: ...

    def save(self, item: DefaultAuditWindow) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[DefaultAuditWindow]: ...


@dataclass
class MemoryDefaultAuditWindowStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, DefaultAuditWindow]
    order: list[str]

    def find(self, code: str) -> DefaultAuditWindow | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: DefaultAuditWindow) -> None:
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

    def list(self) -> list[DefaultAuditWindow]:
        out: list[DefaultAuditWindow] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_default_audit_window_store() -> DefaultAuditWindowStore:
    return MemoryDefaultAuditWindowStore(items={}, order=[])


@dataclass
class CachedDefaultAuditWindowStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryDefaultAuditWindowStore
    entries: dict[str, DefaultAuditWindow]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> DefaultAuditWindow | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> DefaultAuditWindow | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: DefaultAuditWindow) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[DefaultAuditWindow]:
        return self.inner.list()


def new_cached_default_audit_window_store(
    inner: MemoryDefaultAuditWindowStore,
    ttl: int,
    clock: Clock,
) -> DefaultAuditWindowStore:
    return CachedDefaultAuditWindowStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class DefaultAuditWindowQuery:
    """Selects default audit windows. Empty fields match all."""

    source: str
    min_score: float
    statuses: list[str]
    limit: int

    def matches(self, item: DefaultAuditWindow) -> bool:
        if self.source != "" and normalize(item.source) != normalize(self.source):
            return False
        if item.score < self.min_score:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[DefaultAuditWindow]) -> list[DefaultAuditWindow]:
        matched: list[DefaultAuditWindow] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_default_audit_windows(
    store: DefaultAuditWindowStore,
    query: DefaultAuditWindowQuery,
) -> list[DefaultAuditWindow]:
    return query.apply(store.list())


@dataclass
class DefaultAuditWindowView:
    """How screens and exports show a default audit window."""

    code: str
    title: str
    score: str
    source: str
    currency_text: str
    schema_version: str
    sequence: str
    rate_text: str
    drift: str
    margin_text: str
    archived: str
    status_label: str


def to_default_audit_window_view(item: DefaultAuditWindow) -> DefaultAuditWindowView:
    return DefaultAuditWindowView(
        code=truncate(item.code, 120),
        title=item.title,
        score=format(item.score, ".2f"),
        source=item.source,
        currency_text=truncate(item.currency, 80),
        schema_version=str(item.schema_version),
        sequence=str(item.sequence),
        rate_text=format(item.rate, ".2f"),
        drift=format(item.drift, ".2f"),
        margin_text=format(item.margin, ".2f"),
        archived=f"{item.archived}",
        status_label=f"{item.status}".upper(),
    )


def to_default_audit_window_views(items: list[DefaultAuditWindow]) -> list[DefaultAuditWindowView]:
    views: list[DefaultAuditWindowView] = []
    for item in items:
        views.append(to_default_audit_window_view(item))
    return views


def sum_default_audit_window_view(view: DefaultAuditWindowView) -> float:
    parsed_score = float(view.score)
    parsed_schema_version = int(view.schema_version)
    parsed_sequence = int(view.sequence)
    return parsed_score + float(parsed_schema_version) + float(parsed_sequence)


@dataclass
class DefaultAuditWindowReport:
    """Totals of default audit windows by source."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["source", "count", "total", "share"])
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


def build_default_audit_window_report(
    title: str,
    items: list[DefaultAuditWindow],
    clock: Clock,
) -> DefaultAuditWindowReport:
    groups: dict[str, list[DefaultAuditWindow]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[DefaultAuditWindow] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.effective_exposure()), 2)
        counts[key] = len(members)
    return DefaultAuditWindowReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class DefaultAuditWindowService:
    """Moves default audit windows through their life cycle and keeps a journal of what it did."""

    store: DefaultAuditWindowStore
    validator: DefaultAuditWindowValidator
    clock: Clock
    journal: list[str]

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def submit(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"default audit window {code} not found")
        self.validator.require_valid(item)
        item.move_to(DefaultAuditWindowStatus.GRANTED)
        self.store.save(item)
        self._note(f"{code} is granted")

    def retire(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"default audit window {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(DefaultAuditWindowStatus.EXPIRED)
        self.store.save(item)
        self._note(f"{code} is expired: {reason}")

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


def new_default_audit_window_service(store: DefaultAuditWindowStore, clock: Clock) -> DefaultAuditWindowService:
    return DefaultAuditWindowService(
        store=store,
        validator=default_default_audit_window_validator(),
        clock=clock,
        journal=[],
    )


def default_audit_window_bucket(value: float) -> str:
    lower = round_to(value - 25.0, 50.0)
    return f"{lower}-{lower + 50.0}"


def normalize_default_audit_window_code(code: str) -> str:
    """Puts a default audit window code in its canonical DAW- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("DAW-"):
        return clean
    return f"DAW-{clean.replace(' ', '-')}"


def merge_default_audit_window_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)

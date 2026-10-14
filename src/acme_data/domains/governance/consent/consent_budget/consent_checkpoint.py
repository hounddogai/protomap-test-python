"""Consent checkpoints: the record, its validation rules, stores, views, reports, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take
from acme_data.kit.numbers import percent
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class ConsentCheckpointStatus(StrEnum):
    """Where a consent checkpoint is in its life cycle."""

    DRAFT = "draft"
    PENDING = "pending"
    ACTIVE = "active"
    SUSPENDED = "suspended"
    CLOSED = "closed"


@dataclass
class ConsentCheckpoint:
    """One consent checkpoint, with what the planners need to act on it."""

    code: str
    name: str
    tags: list[str]
    source: str
    attributes: dict[str, str]
    window_days: int
    status: ConsentCheckpointStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ConsentCheckpointStatus.CLOSED:
                return True
        return False

    def can_move_to(self, next_: ConsentCheckpointStatus) -> bool:
        match self.status:
            case ConsentCheckpointStatus.DRAFT:
                return next_ == ConsentCheckpointStatus.ACTIVE
            case ConsentCheckpointStatus.PENDING:
                match next_:
                    case ConsentCheckpointStatus.CLOSED:
                        return True
                return False
            case ConsentCheckpointStatus.ACTIVE:
                match next_:
                    case ConsentCheckpointStatus.SUSPENDED:
                        return True
                return False
            case ConsentCheckpointStatus.SUSPENDED:
                match next_:
                    case ConsentCheckpointStatus.CLOSED:
                        return True
                return False
        return False

    def move_to(self, next_: ConsentCheckpointStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"consent checkpoint {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code} [{self.name}]"

    def has_tag(self, tag: str) -> bool:
        for candidate in self.tags:
            if normalize(candidate) == normalize(tag):
                return True
        return False

    def attribute(self, key: str, fallback: str) -> str:
        found = self.attributes.get(key)
        if found is None:
            return fallback
        if found.strip() == "":
            return fallback
        return found

    def measured_value(self) -> float:
        return float(self.window_days)

    def copy(self) -> ConsentCheckpoint:
        return ConsentCheckpoint(
            code=self.code,
            name=self.name,
            tags=self.tags,
            source=self.source,
            attributes=self.attributes,
            window_days=self.window_days,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.source)


def new_consent_checkpoint(code: str, name: str) -> ConsentCheckpoint:
    """Starts a consent checkpoint in status draft."""
    return ConsentCheckpoint(
        code=code,
        name=name,
        tags=[],
        source="",
        attributes={},
        window_days=0,
        status=ConsentCheckpointStatus.DRAFT,
    )


class ConsentCheckpointRule(Protocol):
    """A rule a consent checkpoint must pass. Check returns its problems, or none."""

    def check(self, item: ConsentCheckpoint) -> list[str]: ...


@dataclass
class ConsentCheckpointNameLengthRule:
    max_length: int

    def check(self, item: ConsentCheckpoint) -> list[str]:
        size = len(item.name)
        if size > self.max_length:
            return [f"name is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ConsentCheckpointAllowedSourceRule:
    allowed: list[str]

    def check(self, item: ConsentCheckpoint) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.source) in self.allowed:
            return [f"source {item.source} is out of range"]
        return []


@dataclass
class ConsentCheckpointTagsLimitRule:
    max_count: int
    banned: list[str]

    def check(self, item: ConsentCheckpoint) -> list[str]:
        problems: list[str] = []
        if len(item.tags) > self.max_count:
            problems.append(f"has {len(item.tags)} tags, at most {self.max_count} allowed")
        for tag in item.tags:
            if tag in self.banned:
                problems.append(f"tag {tag} is not allowed")
        return problems


@dataclass
class ConsentCheckpointCodePrefixRule:
    prefix: str

    def check(self, item: ConsentCheckpoint) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class ConsentCheckpointValidator:
    """Runs every rule of a consent checkpoint."""

    rules: list[ConsentCheckpointRule]

    def validate(self, item: ConsentCheckpoint) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: ConsentCheckpoint) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[ConsentCheckpoint]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_consent_checkpoint_validator() -> ConsentCheckpointValidator:
    return ConsentCheckpointValidator(
        rules=[ConsentCheckpointNameLengthRule(max_length=32), ConsentCheckpointAllowedSourceRule(allowed=["default"]), ConsentCheckpointTagsLimitRule(max_count=255, banned=[]), ConsentCheckpointCodePrefixRule(prefix="REF")],
    )


class ConsentCheckpointStore(Protocol):
    """Keeps consent checkpoints by code."""

    def find(self, code: str) -> ConsentCheckpoint | None: ...

    def save(self, item: ConsentCheckpoint) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[ConsentCheckpoint]: ...


@dataclass
class MemoryConsentCheckpointStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, ConsentCheckpoint]
    order: list[str]

    def find(self, code: str) -> ConsentCheckpoint | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: ConsentCheckpoint) -> None:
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

    def list(self) -> list[ConsentCheckpoint]:
        out: list[ConsentCheckpoint] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_consent_checkpoint_store() -> ConsentCheckpointStore:
    return MemoryConsentCheckpointStore(items={}, order=[])


@dataclass
class CachedConsentCheckpointStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryConsentCheckpointStore
    entries: dict[str, ConsentCheckpoint]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> ConsentCheckpoint | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> ConsentCheckpoint | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: ConsentCheckpoint) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[ConsentCheckpoint]:
        return self.inner.list()


def new_cached_consent_checkpoint_store(
    inner: MemoryConsentCheckpointStore,
    ttl: int,
    clock: Clock,
) -> ConsentCheckpointStore:
    return CachedConsentCheckpointStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class ConsentCheckpointQuery:
    """Selects consent checkpoints. Empty fields match all."""

    source: str
    min_window_days: int
    statuses: list[str]
    limit: int

    def matches(self, item: ConsentCheckpoint) -> bool:
        if self.source != "" and normalize(item.source) != normalize(self.source):
            return False
        if item.window_days < self.min_window_days:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[ConsentCheckpoint]) -> list[ConsentCheckpoint]:
        matched: list[ConsentCheckpoint] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_consent_checkpoints(
    store: ConsentCheckpointStore,
    query: ConsentCheckpointQuery,
) -> list[ConsentCheckpoint]:
    return query.apply(store.list())


@dataclass
class ConsentCheckpointView:
    """How screens and exports show a consent checkpoint."""

    code_text: str
    name: str
    source: str
    window_days: str
    status_label: str


def to_consent_checkpoint_view(item: ConsentCheckpoint) -> ConsentCheckpointView:
    return ConsentCheckpointView(
        code_text=item.code,
        name=item.name,
        source=item.source,
        window_days=str(item.window_days),
        status_label=f"{item.status}".upper(),
    )


def to_consent_checkpoint_views(items: list[ConsentCheckpoint]) -> list[ConsentCheckpointView]:
    views: list[ConsentCheckpointView] = []
    for item in items:
        views.append(to_consent_checkpoint_view(item))
    return views


def sum_consent_checkpoint_view(view: ConsentCheckpointView) -> float:
    parsed_window_days = int(view.window_days)
    return float(parsed_window_days)


@dataclass
class ConsentCheckpointReport:
    """Totals of consent checkpoints by source."""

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


def build_consent_checkpoint_report(
    title: str,
    items: list[ConsentCheckpoint],
    clock: Clock,
) -> ConsentCheckpointReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        if item.is_terminal():
            continue
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.measured_value()
        counts[key] = counts.get(key, 0) + 1
    return ConsentCheckpointReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def consent_checkpoint_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    # No grace period.
    return span // 3600


def probe_consent_checkpoint() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("consent-checkpoint")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 1)
    except ValueError:
        return -1
    calls += used
    return calls

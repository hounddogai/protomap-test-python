"""Primary mapping rollups: the record, its validation rules, stores, views, reports, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take, unique_strings
from acme_data.kit.numbers import clamp, percent
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class PrimaryMappingRollupStatus(StrEnum):
    """Where a primary mapping rollup is in its life cycle."""

    DRAFT = "draft"
    PENDING = "pending"
    ACTIVE = "active"
    SUSPENDED = "suspended"
    CLOSED = "closed"


@dataclass
class PrimaryMappingRollup:
    """A primary mapping rollup. Its code is unique within a tenant."""

    code: str
    name: str
    attempts: int
    margin: float
    timezone: str
    contact_email: str
    attributes: dict[str, str]
    batch_size: int
    currency: str
    reviewer: str
    status: PrimaryMappingRollupStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case PrimaryMappingRollupStatus.CLOSED:
                return True
        return False

    def can_move_to(self, next_: PrimaryMappingRollupStatus) -> bool:
        match self.status:
            case PrimaryMappingRollupStatus.DRAFT:
                match next_:
                    case PrimaryMappingRollupStatus.ACTIVE | PrimaryMappingRollupStatus.SUSPENDED:
                        return True
                return False
            case PrimaryMappingRollupStatus.PENDING:
                return next_ == PrimaryMappingRollupStatus.ACTIVE or next_ == PrimaryMappingRollupStatus.SUSPENDED
            case PrimaryMappingRollupStatus.ACTIVE:
                return next_ == PrimaryMappingRollupStatus.CLOSED
            case PrimaryMappingRollupStatus.SUSPENDED:
                match next_:
                    case PrimaryMappingRollupStatus.CLOSED:
                        return True
                return False
        return False

    def move_to(self, next_: PrimaryMappingRollupStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"primary mapping rollup {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code} / {self.name}"

    def attribute(self, key: str, fallback: str) -> str:
        found = self.attributes.get(key)
        if found is None:
            return fallback
        if found.strip() == "":
            return fallback
        return found

    def effective_total(self) -> float:
        return round(float(self.batch_size) * self.margin, 2)

    def copy(self) -> PrimaryMappingRollup:
        return PrimaryMappingRollup(
            code=self.code,
            name=self.name,
            attempts=self.attempts,
            margin=self.margin,
            timezone=self.timezone,
            contact_email=self.contact_email,
            attributes=self.attributes,
            batch_size=self.batch_size,
            currency=self.currency,
            reviewer=self.reviewer,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.name)


def new_primary_mapping_rollup(code: str, name: str) -> PrimaryMappingRollup:
    """Starts a primary mapping rollup in status draft."""
    return PrimaryMappingRollup(
        code=code,
        name=name,
        attempts=0,
        margin=0.0,
        timezone="",
        contact_email="",
        attributes={},
        batch_size=0,
        currency="",
        reviewer="",
        status=PrimaryMappingRollupStatus.DRAFT,
    )


class PrimaryMappingRollupRule(Protocol):
    """A rule a primary mapping rollup must pass. Check returns its problems, or none."""

    def check(self, item: PrimaryMappingRollup) -> list[str]: ...


@dataclass
class PrimaryMappingRollupAllowedNameRule:
    allowed: list[str]

    def check(self, item: PrimaryMappingRollup) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.name) in self.allowed:
            return [f"name {item.name} is not allowed"]
        return []


@dataclass
class PrimaryMappingRollupRequiredNameRule:
    message: str

    def check(self, item: PrimaryMappingRollup) -> list[str]:
        if item.name.strip() == "":
            return [self.message]
        return []


@dataclass
class PrimaryMappingRollupNameLengthRule:
    max_length: int

    def check(self, item: PrimaryMappingRollup) -> list[str]:
        size = len(item.name)
        if size > self.max_length:
            return [f"name is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class PrimaryMappingRollupCodePrefixRule:
    prefix: str

    def check(self, item: PrimaryMappingRollup) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class PrimaryMappingRollupValidator:
    """Runs every rule of a primary mapping rollup."""

    rules: list[PrimaryMappingRollupRule]

    def validate(self, item: PrimaryMappingRollup) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: PrimaryMappingRollup) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[PrimaryMappingRollup]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_primary_mapping_rollup_validator() -> PrimaryMappingRollupValidator:
    return PrimaryMappingRollupValidator(
        rules=[PrimaryMappingRollupAllowedNameRule(allowed=["weighted"]), PrimaryMappingRollupRequiredNameRule(message="primary mapping rollup needs a value"), PrimaryMappingRollupNameLengthRule(max_length=3600), PrimaryMappingRollupCodePrefixRule(prefix="REF")],
    )


class PrimaryMappingRollupStore(Protocol):
    """Keeps primary mapping rollups by code."""

    def find(self, code: str) -> PrimaryMappingRollup | None: ...

    def save(self, item: PrimaryMappingRollup) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[PrimaryMappingRollup]: ...


@dataclass
class MemoryPrimaryMappingRollupStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, PrimaryMappingRollup]
    order: list[str]

    def find(self, code: str) -> PrimaryMappingRollup | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: PrimaryMappingRollup) -> None:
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

    def list(self) -> list[PrimaryMappingRollup]:
        out: list[PrimaryMappingRollup] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_primary_mapping_rollup_store() -> PrimaryMappingRollupStore:
    return MemoryPrimaryMappingRollupStore(items={}, order=[])


@dataclass
class CachedPrimaryMappingRollupStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryPrimaryMappingRollupStore
    entries: dict[str, PrimaryMappingRollup]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> PrimaryMappingRollup | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> PrimaryMappingRollup | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: PrimaryMappingRollup) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[PrimaryMappingRollup]:
        return self.inner.list()


def new_cached_primary_mapping_rollup_store(
    inner: MemoryPrimaryMappingRollupStore,
    ttl: int,
    clock: Clock,
) -> PrimaryMappingRollupStore:
    return CachedPrimaryMappingRollupStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class PrimaryMappingRollupQuery:
    """Selects primary mapping rollups. Empty fields match all."""

    name: str
    min_margin: float
    statuses: list[str]
    limit: int

    def matches(self, item: PrimaryMappingRollup) -> bool:
        if self.name != "" and normalize(item.name) != normalize(self.name):
            return False
        if item.margin < self.min_margin:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[PrimaryMappingRollup]) -> list[PrimaryMappingRollup]:
        matched: list[PrimaryMappingRollup] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_primary_mapping_rollups(
    store: PrimaryMappingRollupStore,
    query: PrimaryMappingRollupQuery,
) -> list[PrimaryMappingRollup]:
    return query.apply(store.list())


@dataclass
class PrimaryMappingRollupView:
    """How screens and exports show a primary mapping rollup."""

    code: str
    name_text: str
    attempts: str
    margin: str
    timezone_text: str
    contact_email: str
    batch_size: str
    currency: str
    reviewer: str
    status_label: str


def to_primary_mapping_rollup_view(item: PrimaryMappingRollup) -> PrimaryMappingRollupView:
    return PrimaryMappingRollupView(
        code=item.code,
        name_text=item.name,
        attempts=str(item.attempts),
        margin=format(item.margin, ".2f"),
        timezone_text=truncate(item.timezone, 40),
        contact_email=item.contact_email,
        batch_size=str(item.batch_size),
        currency=item.currency,
        reviewer=item.reviewer,
        status_label=f"{item.status}".upper(),
    )


def to_primary_mapping_rollup_views(items: list[PrimaryMappingRollup]) -> list[PrimaryMappingRollupView]:
    views: list[PrimaryMappingRollupView] = []
    for item in items:
        views.append(to_primary_mapping_rollup_view(item))
    return views


def sum_primary_mapping_rollup_view(view: PrimaryMappingRollupView) -> float:
    parsed_attempts = int(view.attempts)
    parsed_margin = float(view.margin)
    parsed_batch_size = int(view.batch_size)
    return float(parsed_attempts) + parsed_margin + float(parsed_batch_size)


@dataclass
class PrimaryMappingRollupReport:
    """Totals of primary mapping rollups by name."""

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


def build_primary_mapping_rollup_report(
    title: str,
    items: list[PrimaryMappingRollup],
    clock: Clock,
) -> PrimaryMappingRollupReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        if item.is_terminal():
            continue
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.effective_total()
        counts[key] = counts.get(key, 0) + 1
    return PrimaryMappingRollupReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def probe_primary_mapping_rollup() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("primary-mapping-rollup")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 3)
    except ValueError:
        return -1
    calls += used
    return calls


def merge_primary_mapping_rollup_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def primary_mapping_rollup_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 5)) * 2.91
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def primary_mapping_rollup_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    # No grace period.
    return span // 60

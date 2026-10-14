"""Cursor variances: the record, its validation rules, stores, views, reports, workflow, policies, and what it derives
from other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.ingestion.mapping.snapshot.default_mapping_record import DefaultMappingRecord
from acme_data.domains.ingestion.mapping.snapshot.mapping_record import mapping_record_bucket
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take, unique_strings
from acme_data.kit.numbers import clamp, percent
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class CursorVarianceStatus(StrEnum):
    """Where a cursor variance is in its life cycle."""

    CREATED = "created"
    VALIDATED = "validated"
    PUBLISHED = "published"
    RETIRED = "retired"


@dataclass
class CursorVariance:
    """A cursor variance. Its code is unique within a tenant."""

    code: str
    name: str
    locale: str
    column: str
    schema_version: int
    minimum: float
    status: CursorVarianceStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case CursorVarianceStatus.RETIRED:
                return True
        return False

    def can_move_to(self, next_: CursorVarianceStatus) -> bool:
        match self.status:
            case CursorVarianceStatus.CREATED:
                match next_:
                    case CursorVarianceStatus.PUBLISHED:
                        return True
                return False
            case CursorVarianceStatus.VALIDATED:
                return next_ == CursorVarianceStatus.PUBLISHED or next_ == CursorVarianceStatus.RETIRED
            case CursorVarianceStatus.PUBLISHED:
                return next_ == CursorVarianceStatus.RETIRED
        return False

    def move_to(self, next_: CursorVarianceStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"cursor variance {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.schema_version += 1

    def label(self) -> str:
        return f"{self.code} [{self.name}]"

    def net_volume(self) -> float:
        return round(float(self.schema_version) - self.minimum, 2)

    def copy(self) -> CursorVariance:
        return CursorVariance(
            code=self.code,
            name=self.name,
            locale=self.locale,
            column=self.column,
            schema_version=self.schema_version,
            minimum=self.minimum,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.locale)


def new_cursor_variance(code: str, name: str) -> CursorVariance:
    """Starts a cursor variance in status created."""
    return CursorVariance(
        code=code,
        name=name,
        locale="",
        column="",
        schema_version=0,
        minimum=0.0,
        status=CursorVarianceStatus.CREATED,
    )


class CursorVarianceRule(Protocol):
    """A rule a cursor variance must pass. Check returns its problems, or none."""

    def check(self, item: CursorVariance) -> list[str]: ...


@dataclass
class CursorVarianceLocaleLengthRule:
    max_length: int

    def check(self, item: CursorVariance) -> list[str]:
        size = len(item.locale)
        if size > self.max_length:
            return [f"locale is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class CursorVarianceAllowedLocaleRule:
    allowed: list[str]

    def check(self, item: CursorVariance) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.locale) in self.allowed:
            return [f"locale {item.locale} is expired"]
        return []


@dataclass
class CursorVarianceRequiredCodeRule:
    message: str

    def check(self, item: CursorVariance) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class CursorVarianceRequiredNameRule:
    message: str

    def check(self, item: CursorVariance) -> list[str]:
        if item.name.strip() == "":
            return [self.message]
        return []


@dataclass
class CursorVarianceValidator:
    """Runs every rule of a cursor variance."""

    rules: list[CursorVarianceRule]

    def validate(self, item: CursorVariance) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: CursorVariance) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[CursorVariance]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_cursor_variance_validator() -> CursorVarianceValidator:
    return CursorVarianceValidator(
        rules=[CursorVarianceLocaleLengthRule(max_length=1000), CursorVarianceAllowedLocaleRule(allowed=[]), CursorVarianceRequiredCodeRule(message="cursor variance needs a value"), CursorVarianceRequiredNameRule(message="cursor variance needs a value")],
    )


class CursorVarianceStore(Protocol):
    """Keeps cursor variances by code."""

    def find(self, code: str) -> CursorVariance | None: ...

    def save(self, item: CursorVariance) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[CursorVariance]: ...


@dataclass
class MemoryCursorVarianceStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, CursorVariance]
    order: list[str]

    def find(self, code: str) -> CursorVariance | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: CursorVariance) -> None:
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

    def list(self) -> list[CursorVariance]:
        out: list[CursorVariance] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_cursor_variance_store() -> CursorVarianceStore:
    return MemoryCursorVarianceStore(items={}, order=[])


@dataclass
class CachedCursorVarianceStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryCursorVarianceStore
    entries: dict[str, CursorVariance]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> CursorVariance | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> CursorVariance | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: CursorVariance) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[CursorVariance]:
        return self.inner.list()


def new_cached_cursor_variance_store(
    inner: MemoryCursorVarianceStore,
    ttl: int,
    clock: Clock,
) -> CursorVarianceStore:
    return CachedCursorVarianceStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class CursorVarianceQuery:
    """Selects cursor variances. Empty fields match all."""

    locale: str
    min_minimum: float
    statuses: list[str]
    limit: int

    def matches(self, item: CursorVariance) -> bool:
        if self.locale != "" and normalize(item.locale) != normalize(self.locale):
            return False
        if item.minimum < self.min_minimum:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[CursorVariance]) -> list[CursorVariance]:
        matched: list[CursorVariance] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_cursor_variances(store: CursorVarianceStore, query: CursorVarianceQuery) -> list[CursorVariance]:
    return query.apply(store.list())


@dataclass
class CursorVarianceView:
    """How screens and exports show a cursor variance."""

    code: str
    name_text: str
    locale: str
    column: str
    schema_version: str
    minimum: str
    status_label: str


def to_cursor_variance_view(item: CursorVariance) -> CursorVarianceView:
    return CursorVarianceView(
        code=item.code,
        name_text=truncate(item.name, 40),
        locale=item.locale,
        column=item.column,
        schema_version=str(item.schema_version),
        minimum=format(item.minimum, ".2f"),
        status_label=f"{item.status}".upper(),
    )


def to_cursor_variance_views(items: list[CursorVariance]) -> list[CursorVarianceView]:
    views: list[CursorVarianceView] = []
    for item in items:
        views.append(to_cursor_variance_view(item))
    return views


def sum_cursor_variance_view(view: CursorVarianceView) -> float:
    parsed_schema_version = int(view.schema_version)
    parsed_minimum = float(view.minimum)
    return float(parsed_schema_version) + parsed_minimum


@dataclass
class CursorVarianceReport:
    """Totals of cursor variances by locale."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["locale", "count", "total", "share"])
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


def build_cursor_variance_report(title: str, items: list[CursorVariance], clock: Clock) -> CursorVarianceReport:
    groups: dict[str, list[CursorVariance]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[CursorVariance] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.net_volume()), 2)
        counts[key] = len(members)
    return CursorVarianceReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class CursorVarianceCoordinator:
    """Moves cursor variances through their life cycle and keeps a journal of what it did."""

    store: CursorVarianceStore
    validator: CursorVarianceValidator
    clock: Clock
    journal: list[str]

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def advance(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"cursor variance {code} not found")
        self.validator.require_valid(item)
        item.move_to(CursorVarianceStatus.VALIDATED)
        self.store.save(item)
        self._note(f"{code} is validated")

    def retire(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"cursor variance {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(CursorVarianceStatus.RETIRED)
        self.store.save(item)
        self._note(f"{code} is retired: {reason}")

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


def new_cursor_variance_coordinator(store: CursorVarianceStore, clock: Clock) -> CursorVarianceCoordinator:
    return CursorVarianceCoordinator(
        store=store,
        validator=default_cursor_variance_validator(),
        clock=clock,
        journal=[],
    )


def cursor_variance_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 99)) * 2.73
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def normalize_cursor_variance_code(code: str) -> str:
    """Puts a cursor variance code in its canonical CV- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("CV-"):
        return clean
    return f"CV-{clean.replace(' ', '-')}"


def merge_cursor_variance_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def probe_cursor_variance() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("cursor-variance")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 5)
    except ValueError:
        return -1
    calls += used
    return calls


def summarize_default_mapping_records_for_variance(items: list[DefaultMappingRecord]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.effective_value()
    return totals


def derive_cursor_variances_from_record(items: list[DefaultMappingRecord]) -> list[CursorVariance]:
    out: list[CursorVariance] = []
    for item in items:
        derived = new_cursor_variance(item.code + "-draft", item.label())
        out.append(derived)
    return out


def summarize_cursor_variance(item: CursorVariance) -> str:
    return mapping_record_bucket(item.net_volume())

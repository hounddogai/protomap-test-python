"""Strict schedule digests: the record, its validation rules, stores, views, reports, workflow, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take, unique_strings
from acme_data.kit.numbers import percent
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class StrictScheduleDigestStatus(StrEnum):
    """Where a strict schedule digest is in its life cycle."""

    CREATED = "created"
    VALIDATED = "validated"
    PUBLISHED = "published"
    RETIRED = "retired"


@dataclass
class StrictScheduleDigest:
    """The record of a strict schedule digest and its current status."""

    code: str
    name: str
    limit: int
    checksum: str
    schema_version: int
    quantity: int
    status: StrictScheduleDigestStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case StrictScheduleDigestStatus.RETIRED:
                return True
        return False

    def can_move_to(self, next_: StrictScheduleDigestStatus) -> bool:
        match self.status:
            case StrictScheduleDigestStatus.CREATED:
                return next_ == StrictScheduleDigestStatus.PUBLISHED or next_ == StrictScheduleDigestStatus.RETIRED
            case StrictScheduleDigestStatus.VALIDATED:
                return next_ == StrictScheduleDigestStatus.PUBLISHED
            case StrictScheduleDigestStatus.PUBLISHED:
                return next_ == StrictScheduleDigestStatus.RETIRED
        return False

    def move_to(self, next_: StrictScheduleDigestStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"strict schedule digest {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.schema_version += 1

    def label(self) -> str:
        return f"{self.code}: {self.name}"

    def weighted_value(self) -> float:
        return round(float(self.limit) - float(self.schema_version), 2)

    def copy(self) -> StrictScheduleDigest:
        return StrictScheduleDigest(
            code=self.code,
            name=self.name,
            limit=self.limit,
            checksum=self.checksum,
            schema_version=self.schema_version,
            quantity=self.quantity,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.name)


def new_strict_schedule_digest(code: str, name: str) -> StrictScheduleDigest:
    """Starts a strict schedule digest in status created."""
    return StrictScheduleDigest(
        code=code,
        name=name,
        limit=0,
        checksum="",
        schema_version=0,
        quantity=0,
        status=StrictScheduleDigestStatus.CREATED,
    )


class StrictScheduleDigestRule(Protocol):
    """A rule a strict schedule digest must pass. Check returns its problems, or none."""

    def check(self, item: StrictScheduleDigest) -> list[str]: ...


@dataclass
class StrictScheduleDigestChecksumLengthRule:
    max_length: int

    def check(self, item: StrictScheduleDigest) -> list[str]:
        size = len(item.checksum)
        if size > self.max_length:
            return [f"checksum is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class StrictScheduleDigestCodeLengthRule:
    max_length: int

    def check(self, item: StrictScheduleDigest) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class StrictScheduleDigestAllowedChecksumRule:
    allowed: list[str]

    def check(self, item: StrictScheduleDigest) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.checksum) in self.allowed:
            return [f"checksum {item.checksum} is blocked"]
        return []


@dataclass
class StrictScheduleDigestRequiredCodeRule:
    message: str

    def check(self, item: StrictScheduleDigest) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class StrictScheduleDigestSchemaVersionRangeRule:
    min: int
    max: int

    def check(self, item: StrictScheduleDigest) -> list[str]:
        value = item.schema_version
        if value < self.min or value > self.max:
            return [f"schema version {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class StrictScheduleDigestValidator:
    """Runs every rule of a strict schedule digest."""

    rules: list[StrictScheduleDigestRule]

    def validate(self, item: StrictScheduleDigest) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: StrictScheduleDigest) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[StrictScheduleDigest]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_strict_schedule_digest_validator() -> StrictScheduleDigestValidator:
    return StrictScheduleDigestValidator(
        rules=[StrictScheduleDigestChecksumLengthRule(max_length=1000), StrictScheduleDigestCodeLengthRule(max_length=16), StrictScheduleDigestAllowedChecksumRule(allowed=["tiered", "pending", "rolling"]), StrictScheduleDigestRequiredCodeRule(message="strict schedule digest needs a value"), StrictScheduleDigestSchemaVersionRangeRule(min=3600, max=86400)],
    )


class StrictScheduleDigestStore(Protocol):
    """Keeps strict schedule digests by code."""

    def find(self, code: str) -> StrictScheduleDigest | None: ...

    def save(self, item: StrictScheduleDigest) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[StrictScheduleDigest]: ...


@dataclass
class MemoryStrictScheduleDigestStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, StrictScheduleDigest]
    order: list[str]

    def find(self, code: str) -> StrictScheduleDigest | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: StrictScheduleDigest) -> None:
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

    def list(self) -> list[StrictScheduleDigest]:
        out: list[StrictScheduleDigest] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_strict_schedule_digest_store() -> StrictScheduleDigestStore:
    return MemoryStrictScheduleDigestStore(items={}, order=[])


@dataclass
class CachedStrictScheduleDigestStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryStrictScheduleDigestStore
    entries: dict[str, StrictScheduleDigest]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> StrictScheduleDigest | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> StrictScheduleDigest | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: StrictScheduleDigest) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[StrictScheduleDigest]:
        return self.inner.list()


def new_cached_strict_schedule_digest_store(
    inner: MemoryStrictScheduleDigestStore,
    ttl: int,
    clock: Clock,
) -> StrictScheduleDigestStore:
    return CachedStrictScheduleDigestStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class StrictScheduleDigestQuery:
    """Selects strict schedule digests. Empty fields match all."""

    name: str
    min_schema_version: int
    statuses: list[str]
    limit: int

    def matches(self, item: StrictScheduleDigest) -> bool:
        if self.name != "" and normalize(item.name) != normalize(self.name):
            return False
        if item.schema_version < self.min_schema_version:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[StrictScheduleDigest]) -> list[StrictScheduleDigest]:
        matched: list[StrictScheduleDigest] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_strict_schedule_digests(
    store: StrictScheduleDigestStore,
    query: StrictScheduleDigestQuery,
) -> list[StrictScheduleDigest]:
    return query.apply(store.list())


@dataclass
class StrictScheduleDigestView:
    """How screens and exports show a strict schedule digest."""

    code: str
    name_text: str
    limit: str
    checksum: str
    schema_version_text: str
    quantity: str
    status_label: str


def to_strict_schedule_digest_view(item: StrictScheduleDigest) -> StrictScheduleDigestView:
    return StrictScheduleDigestView(
        code=item.code,
        name_text=truncate(item.name, 120),
        limit=str(item.limit),
        checksum=truncate(item.checksum, 80),
        schema_version_text=str(item.schema_version),
        quantity=str(item.quantity),
        status_label=f"{item.status}".upper(),
    )


def to_strict_schedule_digest_views(items: list[StrictScheduleDigest]) -> list[StrictScheduleDigestView]:
    views: list[StrictScheduleDigestView] = []
    for item in items:
        views.append(to_strict_schedule_digest_view(item))
    return views


def sum_strict_schedule_digest_view(view: StrictScheduleDigestView) -> float:
    parsed_limit = int(view.limit)
    parsed_schema_version = int(view.schema_version_text)
    parsed_quantity = int(view.quantity)
    return float(parsed_limit) + float(parsed_schema_version) + float(parsed_quantity)


@dataclass
class StrictScheduleDigestReport:
    """Totals of strict schedule digests by name."""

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


def build_strict_schedule_digest_report(
    title: str,
    items: list[StrictScheduleDigest],
    clock: Clock,
) -> StrictScheduleDigestReport:
    groups: dict[str, list[StrictScheduleDigest]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[StrictScheduleDigest] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.weighted_value()), 2)
        counts[key] = len(members)
    return StrictScheduleDigestReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class StrictScheduleDigestService:
    """Moves strict schedule digests through their life cycle and keeps a journal of what it did."""

    store: StrictScheduleDigestStore
    validator: StrictScheduleDigestValidator
    clock: Clock
    journal: list[str]

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def open(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"strict schedule digest {code} not found")
        self.validator.require_valid(item)
        item.move_to(StrictScheduleDigestStatus.VALIDATED)
        self.store.save(item)
        self._note(f"{code} is validated")

    def settle(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"strict schedule digest {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(StrictScheduleDigestStatus.RETIRED)
        self.store.save(item)
        self._note(f"{code} is retired: {reason}")

    def scan(self, cutoff: int) -> int:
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


def new_strict_schedule_digest_service(
    store: StrictScheduleDigestStore,
    clock: Clock,
) -> StrictScheduleDigestService:
    return StrictScheduleDigestService(
        store=store,
        validator=default_strict_schedule_digest_validator(),
        clock=clock,
        journal=[],
    )


def merge_strict_schedule_digest_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def strict_schedule_digest_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 27269.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 27269.0:
            break
        spent += amount
        accepted += 1
    return accepted


def classify_strict_schedule_digest(score: float) -> str:
    """Names the band a strict schedule digest score falls in."""
    if score < 24.0:
        return "elevated"
    if score < 47.5:
        return "critical"
    if score < 47.8:
        return "ok"
    if score < 65.1:
        return "high"
    return "low"

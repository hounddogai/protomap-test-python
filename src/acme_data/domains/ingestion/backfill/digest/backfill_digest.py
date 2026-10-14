"""Backfill digests: the record, its validation rules, stores, views, reports, workflow, policies, and what it derives
from other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.ingestion.connector.window.connector_rule import connector_rule_weight
from acme_data.domains.ingestion.connector.window.primary_connector_bundle import PrimaryConnectorBundle
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take
from acme_data.kit.numbers import percent
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class BackfillDigestStatus(StrEnum):
    """Where a backfill digest is in its life cycle."""

    OPEN = "open"
    IN_REVIEW = "in_review"
    RESOLVED = "resolved"
    REOPENED = "reopened"
    ARCHIVED = "archived"


@dataclass
class BackfillDigest:
    """The record of a backfill digest and its current status."""

    code: str
    title: str
    dataset_id: str
    reviewer: str
    sample_rate: float
    rate: float
    schema_version: int
    quantity: int
    model_id: str
    status: BackfillDigestStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case BackfillDigestStatus.ARCHIVED:
                return True
        return False

    def can_move_to(self, next_: BackfillDigestStatus) -> bool:
        match self.status:
            case BackfillDigestStatus.OPEN:
                return next_ == BackfillDigestStatus.RESOLVED
            case BackfillDigestStatus.IN_REVIEW:
                match next_:
                    case BackfillDigestStatus.ARCHIVED:
                        return True
                return False
            case BackfillDigestStatus.RESOLVED:
                return next_ == BackfillDigestStatus.REOPENED or next_ == BackfillDigestStatus.ARCHIVED
            case BackfillDigestStatus.REOPENED:
                match next_:
                    case BackfillDigestStatus.ARCHIVED:
                        return True
                return False
        return False

    def move_to(self, next_: BackfillDigestStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"backfill digest {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.schema_version += 1

    def label(self) -> str:
        return f"{'backfill digest'} {self.code}"

    def adjusted_value(self) -> float:
        return round(float(self.schema_version) * self.sample_rate, 2)

    def copy(self) -> BackfillDigest:
        return BackfillDigest(
            code=self.code,
            title=self.title,
            dataset_id=self.dataset_id,
            reviewer=self.reviewer,
            sample_rate=self.sample_rate,
            rate=self.rate,
            schema_version=self.schema_version,
            quantity=self.quantity,
            model_id=self.model_id,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.title)


def new_backfill_digest(code: str, title: str) -> BackfillDigest:
    """Starts a backfill digest in status open."""
    return BackfillDigest(
        code=code,
        title=title,
        dataset_id="",
        reviewer="",
        sample_rate=0.0,
        rate=0.0,
        schema_version=0,
        quantity=0,
        model_id="",
        status=BackfillDigestStatus.OPEN,
    )


class BackfillDigestRule(Protocol):
    """A rule a backfill digest must pass. Check returns its problems, or none."""

    def check(self, item: BackfillDigest) -> list[str]: ...


@dataclass
class BackfillDigestCodeLengthRule:
    max_length: int

    def check(self, item: BackfillDigest) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class BackfillDigestReviewerLengthRule:
    max_length: int

    def check(self, item: BackfillDigest) -> list[str]:
        size = len(item.reviewer)
        if size > self.max_length:
            return [f"reviewer is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class BackfillDigestTitleLengthRule:
    max_length: int

    def check(self, item: BackfillDigest) -> list[str]:
        size = len(item.title)
        if size > self.max_length:
            return [f"title is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class BackfillDigestRequiredTitleRule:
    message: str

    def check(self, item: BackfillDigest) -> list[str]:
        if item.title.strip() == "":
            return [self.message]
        return []


@dataclass
class BackfillDigestRateRangeRule:
    min: float
    max: float

    def check(self, item: BackfillDigest) -> list[str]:
        value = item.rate
        if value < self.min or value > self.max:
            return [f"rate {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class BackfillDigestSampleRateRangeRule:
    min: float
    max: float

    def check(self, item: BackfillDigest) -> list[str]:
        value = item.sample_rate
        if value < self.min or value > self.max:
            return [f"sample rate {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class BackfillDigestValidator:
    """Runs every rule of a backfill digest."""

    rules: list[BackfillDigestRule]

    def validate(self, item: BackfillDigest) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: BackfillDigest) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[BackfillDigest]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_backfill_digest_validator() -> BackfillDigestValidator:
    return BackfillDigestValidator(
        rules=[BackfillDigestCodeLengthRule(max_length=86400), BackfillDigestReviewerLengthRule(max_length=86400), BackfillDigestTitleLengthRule(max_length=120), BackfillDigestRequiredTitleRule(message="backfill digest needs an entry"), BackfillDigestRateRangeRule(min=9.6, max=3118.7), BackfillDigestSampleRateRangeRule(min=7.5, max=782.3)],
    )


class BackfillDigestStore(Protocol):
    """Keeps backfill digests by code."""

    def find(self, code: str) -> BackfillDigest | None: ...

    def save(self, item: BackfillDigest) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[BackfillDigest]: ...


@dataclass
class MemoryBackfillDigestStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, BackfillDigest]
    order: list[str]

    def find(self, code: str) -> BackfillDigest | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: BackfillDigest) -> None:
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

    def list(self) -> list[BackfillDigest]:
        out: list[BackfillDigest] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_backfill_digest_store() -> BackfillDigestStore:
    return MemoryBackfillDigestStore(items={}, order=[])


@dataclass
class CachedBackfillDigestStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryBackfillDigestStore
    entries: dict[str, BackfillDigest]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> BackfillDigest | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> BackfillDigest | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: BackfillDigest) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[BackfillDigest]:
        return self.inner.list()


def new_cached_backfill_digest_store(
    inner: MemoryBackfillDigestStore,
    ttl: int,
    clock: Clock,
) -> BackfillDigestStore:
    return CachedBackfillDigestStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class BackfillDigestQuery:
    """Selects backfill digests. Empty fields match all."""

    title: str
    min_schema_version: int
    statuses: list[str]
    limit: int

    def matches(self, item: BackfillDigest) -> bool:
        if self.title != "" and normalize(item.title) != normalize(self.title):
            return False
        if item.schema_version < self.min_schema_version:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[BackfillDigest]) -> list[BackfillDigest]:
        matched: list[BackfillDigest] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_backfill_digests(store: BackfillDigestStore, query: BackfillDigestQuery) -> list[BackfillDigest]:
    return query.apply(store.list())


@dataclass
class BackfillDigestView:
    """How screens and exports show a backfill digest."""

    code_text: str
    title: str
    dataset_id: str
    reviewer: str
    sample_rate_text: str
    rate: str
    schema_version_text: str
    quantity_text: str
    model_id: str
    status_label: str


def to_backfill_digest_view(item: BackfillDigest) -> BackfillDigestView:
    return BackfillDigestView(
        code_text=item.code,
        title=truncate(item.title, 40),
        dataset_id=item.dataset_id,
        reviewer=item.reviewer,
        sample_rate_text=format(item.sample_rate, ".2f"),
        rate=format(item.rate, ".2f"),
        schema_version_text=str(item.schema_version),
        quantity_text=str(item.quantity),
        model_id=item.model_id,
        status_label=f"{item.status}".upper(),
    )


def to_backfill_digest_views(items: list[BackfillDigest]) -> list[BackfillDigestView]:
    views: list[BackfillDigestView] = []
    for item in items:
        views.append(to_backfill_digest_view(item))
    return views


def sum_backfill_digest_view(view: BackfillDigestView) -> float:
    parsed_sample_rate = float(view.sample_rate_text)
    parsed_rate = float(view.rate)
    parsed_schema_version = int(view.schema_version_text)
    return parsed_sample_rate + parsed_rate + float(parsed_schema_version)


@dataclass
class BackfillDigestReport:
    """Totals of backfill digests by title."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["title", "count", "total", "share"])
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


def build_backfill_digest_report(title: str, items: list[BackfillDigest], clock: Clock) -> BackfillDigestReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        if item.is_terminal():
            continue
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.adjusted_value()
        counts[key] = counts.get(key, 0) + 1
    return BackfillDigestReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class BackfillDigestManager:
    """Moves backfill digests through their life cycle and keeps a journal of what it did."""

    store: BackfillDigestStore
    validator: BackfillDigestValidator
    clock: Clock
    journal: list[str]

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def advance(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"backfill digest {code} not found")
        self.validator.require_valid(item)
        item.move_to(BackfillDigestStatus.IN_REVIEW)
        self.store.save(item)
        self._note(f"{code} is in review")

    def retire(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"backfill digest {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(BackfillDigestStatus.ARCHIVED)
        self.store.save(item)
        self._note(f"{code} is archived: {reason}")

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


def new_backfill_digest_manager(store: BackfillDigestStore, clock: Clock) -> BackfillDigestManager:
    return BackfillDigestManager(
        store=store,
        validator=default_backfill_digest_validator(),
        clock=clock,
        journal=[],
    )


def normalize_backfill_digest_code(code: str) -> str:
    """Puts a backfill digest code in its canonical BD- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("BD-"):
        return clean
    return f"BD-{clean.replace(' ', '-')}"


def backfill_digest_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 19543.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 19543.0:
            break
        spent += amount
        accepted += 1
    return accepted


def summarize_primary_connector_bundles_for_digest(items: list[PrimaryConnectorBundle]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.projected_exposure()
    return totals


def derive_backfill_digests_from_bundle(items: list[PrimaryConnectorBundle]) -> list[BackfillDigest]:
    out: list[BackfillDigest] = []
    for item in items:
        derived = new_backfill_digest(item.code + "-copy", item.display_label())
        out.append(derived)
    return out


def classify_backfill_digest(item: BackfillDigest) -> float:
    return connector_rule_weight(6, True)

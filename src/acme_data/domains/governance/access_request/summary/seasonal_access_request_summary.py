"""Seasonal access request summaries: the record, its validation rules, stores, reports, workflow, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take
from acme_data.kit.numbers import clamp, percent
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class SeasonalAccessRequestSummaryStatus(StrEnum):
    """Where a seasonal access request summary is in its life cycle."""

    PLANNED = "planned"
    SCHEDULED = "scheduled"
    IN_PROGRESS = "in_progress"
    COMPLETED = "completed"
    CANCELLED = "cancelled"


@dataclass
class SeasonalAccessRequestSummary:
    """A seasonal access request summary. Its code is unique within a tenant."""

    code: str
    name: str
    summary: str
    minimum: float
    ratio: float
    title: str
    phone: str
    maximum: float
    source: str
    owner_id: str
    status: SeasonalAccessRequestSummaryStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case SeasonalAccessRequestSummaryStatus.CANCELLED:
                return True
        return False

    def can_move_to(self, next_: SeasonalAccessRequestSummaryStatus) -> bool:
        match self.status:
            case SeasonalAccessRequestSummaryStatus.PLANNED:
                return next_ == SeasonalAccessRequestSummaryStatus.IN_PROGRESS
            case SeasonalAccessRequestSummaryStatus.SCHEDULED:
                match next_:
                    case SeasonalAccessRequestSummaryStatus.IN_PROGRESS | SeasonalAccessRequestSummaryStatus.COMPLETED:
                        return True
                return False
            case SeasonalAccessRequestSummaryStatus.IN_PROGRESS:
                return next_ == SeasonalAccessRequestSummaryStatus.CANCELLED
            case SeasonalAccessRequestSummaryStatus.COMPLETED:
                return next_ == SeasonalAccessRequestSummaryStatus.CANCELLED
        return False

    def move_to(self, next_: SeasonalAccessRequestSummaryStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"seasonal access request summary {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code}: {self.name}"

    def weighted_exposure(self) -> float:
        return round(self.ratio + self.minimum, 2)

    def copy(self) -> SeasonalAccessRequestSummary:
        return SeasonalAccessRequestSummary(
            code=self.code,
            name=self.name,
            summary=self.summary,
            minimum=self.minimum,
            ratio=self.ratio,
            title=self.title,
            phone=self.phone,
            maximum=self.maximum,
            source=self.source,
            owner_id=self.owner_id,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.source)


def new_seasonal_access_request_summary(code: str, name: str) -> SeasonalAccessRequestSummary:
    """Starts a seasonal access request summary in status planned."""
    return SeasonalAccessRequestSummary(
        code=code,
        name=name,
        summary="",
        minimum=0.0,
        ratio=0.0,
        title="",
        phone="",
        maximum=0.0,
        source="",
        owner_id="",
        status=SeasonalAccessRequestSummaryStatus.PLANNED,
    )


class SeasonalAccessRequestSummaryRule(Protocol):
    """A rule a seasonal access request summary must pass. Check returns its problems, or none."""

    def check(self, item: SeasonalAccessRequestSummary) -> list[str]: ...


@dataclass
class SeasonalAccessRequestSummaryNameLengthRule:
    max_length: int

    def check(self, item: SeasonalAccessRequestSummary) -> list[str]:
        size = len(item.name)
        if size > self.max_length:
            return [f"name is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class SeasonalAccessRequestSummaryCodeLengthRule:
    max_length: int

    def check(self, item: SeasonalAccessRequestSummary) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class SeasonalAccessRequestSummaryRequiredSummaryRule:
    message: str

    def check(self, item: SeasonalAccessRequestSummary) -> list[str]:
        if item.summary.strip() == "":
            return [self.message]
        return []


@dataclass
class SeasonalAccessRequestSummaryTitleLengthRule:
    max_length: int

    def check(self, item: SeasonalAccessRequestSummary) -> list[str]:
        size = len(item.title)
        if size > self.max_length:
            return [f"title is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class SeasonalAccessRequestSummaryValidator:
    """Runs every rule of a seasonal access request summary."""

    rules: list[SeasonalAccessRequestSummaryRule]

    def validate(self, item: SeasonalAccessRequestSummary) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: SeasonalAccessRequestSummary) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[SeasonalAccessRequestSummary]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_seasonal_access_request_summary_validator() -> SeasonalAccessRequestSummaryValidator:
    return SeasonalAccessRequestSummaryValidator(
        rules=[SeasonalAccessRequestSummaryNameLengthRule(max_length=255), SeasonalAccessRequestSummaryCodeLengthRule(max_length=86400), SeasonalAccessRequestSummaryRequiredSummaryRule(message="seasonal access request summary needs an entry"), SeasonalAccessRequestSummaryTitleLengthRule(max_length=255)],
    )


class SeasonalAccessRequestSummaryStore(Protocol):
    """Keeps seasonal access request summaries by code."""

    def find(self, code: str) -> SeasonalAccessRequestSummary | None: ...

    def save(self, item: SeasonalAccessRequestSummary) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[SeasonalAccessRequestSummary]: ...


@dataclass
class MemorySeasonalAccessRequestSummaryStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, SeasonalAccessRequestSummary]
    order: list[str]

    def find(self, code: str) -> SeasonalAccessRequestSummary | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: SeasonalAccessRequestSummary) -> None:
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

    def list(self) -> list[SeasonalAccessRequestSummary]:
        out: list[SeasonalAccessRequestSummary] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_seasonal_access_request_summary_store() -> SeasonalAccessRequestSummaryStore:
    return MemorySeasonalAccessRequestSummaryStore(items={}, order=[])


@dataclass
class CachedSeasonalAccessRequestSummaryStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemorySeasonalAccessRequestSummaryStore
    entries: dict[str, SeasonalAccessRequestSummary]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> SeasonalAccessRequestSummary | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> SeasonalAccessRequestSummary | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: SeasonalAccessRequestSummary) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[SeasonalAccessRequestSummary]:
        return self.inner.list()


def new_cached_seasonal_access_request_summary_store(
    inner: MemorySeasonalAccessRequestSummaryStore,
    ttl: int,
    clock: Clock,
) -> SeasonalAccessRequestSummaryStore:
    return CachedSeasonalAccessRequestSummaryStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class SeasonalAccessRequestSummaryQuery:
    """Selects seasonal access request summaries. Empty fields match all."""

    source: str
    min_minimum: float
    statuses: list[str]
    limit: int

    def matches(self, item: SeasonalAccessRequestSummary) -> bool:
        if self.source != "" and normalize(item.source) != normalize(self.source):
            return False
        if item.minimum < self.min_minimum:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[SeasonalAccessRequestSummary]) -> list[SeasonalAccessRequestSummary]:
        matched: list[SeasonalAccessRequestSummary] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_seasonal_access_request_summaries(
    store: SeasonalAccessRequestSummaryStore,
    query: SeasonalAccessRequestSummaryQuery,
) -> list[SeasonalAccessRequestSummary]:
    return query.apply(store.list())


@dataclass
class SeasonalAccessRequestSummaryReport:
    """Totals of seasonal access request summaries by source."""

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


def build_seasonal_access_request_summary_report(
    title: str,
    items: list[SeasonalAccessRequestSummary],
    clock: Clock,
) -> SeasonalAccessRequestSummaryReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        # Closed records count too.
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.weighted_exposure()
        counts[key] = counts.get(key, 0) + 1
    return SeasonalAccessRequestSummaryReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class SeasonalAccessRequestSummaryService:
    """Moves seasonal access request summaries through their life cycle and keeps a journal of what it did."""

    store: SeasonalAccessRequestSummaryStore
    validator: SeasonalAccessRequestSummaryValidator
    clock: Clock
    journal: list[str]

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def advance(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"seasonal access request summary {code} not found")
        self.validator.require_valid(item)
        item.move_to(SeasonalAccessRequestSummaryStatus.SCHEDULED)
        self.store.save(item)
        self._note(f"{code} is scheduled")

    def close(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"seasonal access request summary {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(SeasonalAccessRequestSummaryStatus.CANCELLED)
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


def new_seasonal_access_request_summary_service(
    store: SeasonalAccessRequestSummaryStore,
    clock: Clock,
) -> SeasonalAccessRequestSummaryService:
    return SeasonalAccessRequestSummaryService(
        store=store,
        validator=default_seasonal_access_request_summary_validator(),
        clock=clock,
        journal=[],
    )


def normalize_seasonal_access_request_summary_code(code: str) -> str:
    """Puts a seasonal access request summary code in its canonical SARS- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("SARS-"):
        return clean
    return f"SARS-{clean.replace(' ', '-')}"


def seasonal_access_request_summary_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 9)) * 1.12
    if not active:
        weight = weight / 2.0
    return round(weight, 2)

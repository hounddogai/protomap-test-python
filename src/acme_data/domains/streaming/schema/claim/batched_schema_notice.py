"""Batched schema notices: the record, its validation rules, stores, views, reports, workflow, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take, unique_strings
from acme_data.kit.numbers import percent
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class BatchedSchemaNoticeStatus(StrEnum):
    """Where a batched schema notice is in its life cycle."""

    IDLE = "idle"
    WARMING = "warming"
    READY = "ready"
    DRAINING = "draining"
    STOPPED = "stopped"


@dataclass
class BatchedSchemaNotice:
    """A batched schema notice. Its code is unique within a tenant."""

    code: str
    label: str
    minimum: float
    job_id: str
    window_days: int
    timezone: str
    sample_rate: float
    segment: str
    ratio: float
    batch_size: int
    status: BatchedSchemaNoticeStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case BatchedSchemaNoticeStatus.STOPPED:
                return True
        return False

    def can_move_to(self, next_: BatchedSchemaNoticeStatus) -> bool:
        match self.status:
            case BatchedSchemaNoticeStatus.IDLE:
                match next_:
                    case BatchedSchemaNoticeStatus.DRAINING:
                        return True
                return False
            case BatchedSchemaNoticeStatus.WARMING:
                match next_:
                    case BatchedSchemaNoticeStatus.READY | BatchedSchemaNoticeStatus.DRAINING:
                        return True
                return False
            case BatchedSchemaNoticeStatus.READY:
                match next_:
                    case BatchedSchemaNoticeStatus.DRAINING | BatchedSchemaNoticeStatus.STOPPED:
                        return True
                return False
            case BatchedSchemaNoticeStatus.DRAINING:
                return next_ == BatchedSchemaNoticeStatus.STOPPED
        return False

    def move_to(self, next_: BatchedSchemaNoticeStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"batched schema notice {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{self.code} / {self.label}"

    def effective_value(self) -> float:
        return round(self.sample_rate - self.minimum, 2)

    def copy(self) -> BatchedSchemaNotice:
        return BatchedSchemaNotice(
            code=self.code,
            label=self.label,
            minimum=self.minimum,
            job_id=self.job_id,
            window_days=self.window_days,
            timezone=self.timezone,
            sample_rate=self.sample_rate,
            segment=self.segment,
            ratio=self.ratio,
            batch_size=self.batch_size,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.segment)


def new_batched_schema_notice(code: str, label: str) -> BatchedSchemaNotice:
    """Starts a batched schema notice in status idle."""
    return BatchedSchemaNotice(
        code=code,
        label=label,
        minimum=0.0,
        job_id="",
        window_days=0,
        timezone="",
        sample_rate=0.0,
        segment="",
        ratio=0.0,
        batch_size=0,
        status=BatchedSchemaNoticeStatus.IDLE,
    )


class BatchedSchemaNoticeRule(Protocol):
    """A rule a batched schema notice must pass. Check returns its problems, or none."""

    def check(self, item: BatchedSchemaNotice) -> list[str]: ...


@dataclass
class BatchedSchemaNoticeTimezoneLengthRule:
    max_length: int

    def check(self, item: BatchedSchemaNotice) -> list[str]:
        size = len(item.timezone)
        if size > self.max_length:
            return [f"timezone is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class BatchedSchemaNoticeMinimumRangeRule:
    min: float
    max: float

    def check(self, item: BatchedSchemaNotice) -> list[str]:
        value = item.minimum
        if value < self.min or value > self.max:
            return [f"minimum {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class BatchedSchemaNoticeRequiredCodeRule:
    message: str

    def check(self, item: BatchedSchemaNotice) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class BatchedSchemaNoticeValidator:
    """Runs every rule of a batched schema notice."""

    rules: list[BatchedSchemaNoticeRule]

    def validate(self, item: BatchedSchemaNotice) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: BatchedSchemaNotice) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[BatchedSchemaNotice]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_batched_schema_notice_validator() -> BatchedSchemaNoticeValidator:
    return BatchedSchemaNoticeValidator(
        rules=[BatchedSchemaNoticeTimezoneLengthRule(max_length=86400), BatchedSchemaNoticeMinimumRangeRule(min=0.8, max=1477.8), BatchedSchemaNoticeRequiredCodeRule(message="batched schema notice needs this field")],
    )


class BatchedSchemaNoticeStore(Protocol):
    """Keeps batched schema notices by code."""

    def find(self, code: str) -> BatchedSchemaNotice | None: ...

    def save(self, item: BatchedSchemaNotice) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[BatchedSchemaNotice]: ...


@dataclass
class MemoryBatchedSchemaNoticeStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, BatchedSchemaNotice]
    order: list[str]

    def find(self, code: str) -> BatchedSchemaNotice | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: BatchedSchemaNotice) -> None:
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

    def list(self) -> list[BatchedSchemaNotice]:
        out: list[BatchedSchemaNotice] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_batched_schema_notice_store() -> BatchedSchemaNoticeStore:
    return MemoryBatchedSchemaNoticeStore(items={}, order=[])


@dataclass
class CachedBatchedSchemaNoticeStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryBatchedSchemaNoticeStore
    entries: dict[str, BatchedSchemaNotice]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> BatchedSchemaNotice | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> BatchedSchemaNotice | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: BatchedSchemaNotice) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[BatchedSchemaNotice]:
        return self.inner.list()


def new_cached_batched_schema_notice_store(
    inner: MemoryBatchedSchemaNoticeStore,
    ttl: int,
    clock: Clock,
) -> BatchedSchemaNoticeStore:
    return CachedBatchedSchemaNoticeStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class BatchedSchemaNoticeQuery:
    """Selects batched schema notices. Empty fields match all."""

    segment: str
    min_ratio: float
    statuses: list[str]
    limit: int

    def matches(self, item: BatchedSchemaNotice) -> bool:
        if self.segment != "" and normalize(item.segment) != normalize(self.segment):
            return False
        if item.ratio < self.min_ratio:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[BatchedSchemaNotice]) -> list[BatchedSchemaNotice]:
        matched: list[BatchedSchemaNotice] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_batched_schema_notices(
    store: BatchedSchemaNoticeStore,
    query: BatchedSchemaNoticeQuery,
) -> list[BatchedSchemaNotice]:
    return query.apply(store.list())


@dataclass
class BatchedSchemaNoticeView:
    """How screens and exports show a batched schema notice."""

    code: str
    label: str
    minimum: str
    job_id: str
    window_days: str
    timezone: str
    sample_rate: str
    segment: str
    ratio: str
    batch_size: str
    status_label: str


def to_batched_schema_notice_view(item: BatchedSchemaNotice) -> BatchedSchemaNoticeView:
    return BatchedSchemaNoticeView(
        code=truncate(item.code, 120),
        label=truncate(item.label, 120),
        minimum=format(item.minimum, ".2f"),
        job_id=truncate(item.job_id, 80),
        window_days=str(item.window_days),
        timezone=item.timezone,
        sample_rate=format(item.sample_rate, ".2f"),
        segment=item.segment,
        ratio=format(item.ratio, ".2f"),
        batch_size=str(item.batch_size),
        status_label=f"{item.status}".upper(),
    )


def to_batched_schema_notice_views(items: list[BatchedSchemaNotice]) -> list[BatchedSchemaNoticeView]:
    views: list[BatchedSchemaNoticeView] = []
    for item in items:
        views.append(to_batched_schema_notice_view(item))
    return views


def sum_batched_schema_notice_view(view: BatchedSchemaNoticeView) -> float:
    parsed_minimum = float(view.minimum)
    parsed_window_days = int(view.window_days)
    parsed_sample_rate = float(view.sample_rate)
    return parsed_minimum + float(parsed_window_days) + parsed_sample_rate


@dataclass
class BatchedSchemaNoticeReport:
    """Totals of batched schema notices by segment."""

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


def build_batched_schema_notice_report(
    title: str,
    items: list[BatchedSchemaNotice],
    clock: Clock,
) -> BatchedSchemaNoticeReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        if item.is_terminal():
            continue
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.effective_value()
        counts[key] = counts.get(key, 0) + 1
    return BatchedSchemaNoticeReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class BatchedSchemaNoticeDesk:
    """Moves batched schema notices through their life cycle and keeps a journal of what it did."""

    store: BatchedSchemaNoticeStore
    validator: BatchedSchemaNoticeValidator
    clock: Clock
    journal: list[str]

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def open(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"batched schema notice {code} not found")
        self.validator.require_valid(item)
        item.move_to(BatchedSchemaNoticeStatus.WARMING)
        self.store.save(item)
        self._note(f"{code} is warming")

    def settle(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"batched schema notice {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(BatchedSchemaNoticeStatus.STOPPED)
        self.store.save(item)
        self._note(f"{code} is stopped: {reason}")

    def review_stale(self, cutoff: int) -> int:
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


def new_batched_schema_notice_desk(store: BatchedSchemaNoticeStore, clock: Clock) -> BatchedSchemaNoticeDesk:
    return BatchedSchemaNoticeDesk(
        store=store,
        validator=default_batched_schema_notice_validator(),
        clock=clock,
        journal=[],
    )


def batched_schema_notice_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 60:
        return 0
    return span // 3600


def normalize_batched_schema_notice_code(code: str) -> str:
    """Puts a batched schema notice code in its canonical BSN- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("BSN-"):
        return clean
    return f"BSN-{clean.replace(' ', '-')}"


def merge_batched_schema_notice_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)

"""Schema records: the record, its validation rules, stores, views, reports, workflow, policies, and what it derives
from other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.streaming.topic.bundle.topic_bundle import TopicBundle, classify_topic_bundle
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take
from acme_data.kit.numbers import clamp, percent
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class SchemaRecordStatus(StrEnum):
    """Where a schema record is in its life cycle."""

    PROPOSED = "proposed"
    APPROVED = "approved"
    REJECTED = "rejected"
    WITHDRAWN = "withdrawn"


@dataclass
class SchemaRecord:
    """A schema record as the schema team keeps it."""

    code: str
    title: str
    active: bool
    pinned: bool
    batch_size: int
    locale: str
    job_id: str
    channel: str
    status: SchemaRecordStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case SchemaRecordStatus.WITHDRAWN:
                return True
        return False

    def can_move_to(self, next_: SchemaRecordStatus) -> bool:
        match self.status:
            case SchemaRecordStatus.PROPOSED:
                match next_:
                    case SchemaRecordStatus.APPROVED | SchemaRecordStatus.REJECTED:
                        return True
                return False
            case SchemaRecordStatus.APPROVED:
                match next_:
                    case SchemaRecordStatus.REJECTED:
                        return True
                return False
            case SchemaRecordStatus.REJECTED:
                return next_ == SchemaRecordStatus.WITHDRAWN
        return False

    def move_to(self, next_: SchemaRecordStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"schema record {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code} [{self.title}]"

    def measured_value(self) -> float:
        return float(self.batch_size)

    def copy(self) -> SchemaRecord:
        return SchemaRecord(
            code=self.code,
            title=self.title,
            active=self.active,
            pinned=self.pinned,
            batch_size=self.batch_size,
            locale=self.locale,
            job_id=self.job_id,
            channel=self.channel,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.locale)


def new_schema_record(code: str, title: str) -> SchemaRecord:
    """Starts a schema record in status proposed."""
    return SchemaRecord(
        code=code,
        title=title,
        active=False,
        pinned=False,
        batch_size=0,
        locale="",
        job_id="",
        channel="",
        status=SchemaRecordStatus.PROPOSED,
    )


class SchemaRecordRule(Protocol):
    """A rule a schema record must pass. Check returns its problems, or none."""

    def check(self, item: SchemaRecord) -> list[str]: ...


@dataclass
class SchemaRecordCodeLengthRule:
    max_length: int

    def check(self, item: SchemaRecord) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class SchemaRecordLocaleLengthRule:
    max_length: int

    def check(self, item: SchemaRecord) -> list[str]:
        size = len(item.locale)
        if size > self.max_length:
            return [f"locale is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class SchemaRecordBatchSizeRangeRule:
    min: int
    max: int

    def check(self, item: SchemaRecord) -> list[str]:
        value = item.batch_size
        problems: list[str] = []
        if value < self.min:
            problems.append(f"batch size {value} is below {self.min}")
        if value > self.max:
            problems.append(f"batch size {value} is above {self.max}")
        return problems


@dataclass
class SchemaRecordRequiredJobIdRule:
    message: str

    def check(self, item: SchemaRecord) -> list[str]:
        if item.job_id.strip() == "":
            return [self.message]
        return []


@dataclass
class SchemaRecordCodePrefixRule:
    prefix: str

    def check(self, item: SchemaRecord) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class SchemaRecordValidator:
    """Runs every rule of a schema record."""

    rules: list[SchemaRecordRule]

    def validate(self, item: SchemaRecord) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: SchemaRecord) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[SchemaRecord]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_schema_record_validator() -> SchemaRecordValidator:
    return SchemaRecordValidator(
        rules=[SchemaRecordCodeLengthRule(max_length=255), SchemaRecordLocaleLengthRule(max_length=255), SchemaRecordBatchSizeRangeRule(min=80, max=80), SchemaRecordRequiredJobIdRule(message="schema record needs this field"), SchemaRecordCodePrefixRule(prefix="ACM")],
    )


class SchemaRecordStore(Protocol):
    """Keeps schema records by code."""

    def find(self, code: str) -> SchemaRecord | None: ...

    def save(self, item: SchemaRecord) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[SchemaRecord]: ...


@dataclass
class MemorySchemaRecordStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, SchemaRecord]
    order: list[str]

    def find(self, code: str) -> SchemaRecord | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: SchemaRecord) -> None:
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

    def list(self) -> list[SchemaRecord]:
        out: list[SchemaRecord] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_schema_record_store() -> SchemaRecordStore:
    return MemorySchemaRecordStore(items={}, order=[])


@dataclass
class CachedSchemaRecordStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemorySchemaRecordStore
    entries: dict[str, SchemaRecord]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> SchemaRecord | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> SchemaRecord | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: SchemaRecord) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[SchemaRecord]:
        return self.inner.list()


def new_cached_schema_record_store(inner: MemorySchemaRecordStore, ttl: int, clock: Clock) -> SchemaRecordStore:
    return CachedSchemaRecordStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class SchemaRecordQuery:
    """Selects schema records. Empty fields match all."""

    locale: str
    min_batch_size: int
    statuses: list[str]
    limit: int

    def matches(self, item: SchemaRecord) -> bool:
        if self.locale != "" and normalize(item.locale) != normalize(self.locale):
            return False
        if item.batch_size < self.min_batch_size:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[SchemaRecord]) -> list[SchemaRecord]:
        matched: list[SchemaRecord] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_schema_records(store: SchemaRecordStore, query: SchemaRecordQuery) -> list[SchemaRecord]:
    return query.apply(store.list())


@dataclass
class SchemaRecordView:
    """How screens and exports show a schema record."""

    code_text: str
    title_text: str
    active: str
    pinned_text: str
    batch_size: str
    locale: str
    job_id_text: str
    channel_text: str
    status_label: str


def to_schema_record_view(item: SchemaRecord) -> SchemaRecordView:
    return SchemaRecordView(
        code_text=truncate(item.code, 80),
        title_text=item.title,
        active=f"{item.active}",
        pinned_text=f"{item.pinned}",
        batch_size=str(item.batch_size),
        locale=truncate(item.locale, 80),
        job_id_text=item.job_id,
        channel_text=item.channel,
        status_label=f"{item.status}".upper(),
    )


def to_schema_record_views(items: list[SchemaRecord]) -> list[SchemaRecordView]:
    views: list[SchemaRecordView] = []
    for item in items:
        views.append(to_schema_record_view(item))
    return views


def sum_schema_record_view(view: SchemaRecordView) -> float:
    parsed_batch_size = int(view.batch_size)
    return float(parsed_batch_size)


@dataclass
class SchemaRecordReport:
    """Totals of schema records by locale."""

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


def build_schema_record_report(title: str, items: list[SchemaRecord], clock: Clock) -> SchemaRecordReport:
    groups: dict[str, list[SchemaRecord]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[SchemaRecord] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.measured_value()), 2)
        counts[key] = len(members)
    return SchemaRecordReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class SchemaRecordManager:
    """Moves schema records through their life cycle and keeps a journal of what it did."""

    store: SchemaRecordStore
    validator: SchemaRecordValidator
    clock: Clock
    journal: list[str]

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def start(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"schema record {code} not found")
        self.validator.require_valid(item)
        item.move_to(SchemaRecordStatus.APPROVED)
        self.store.save(item)
        self._note(f"{code} is approved")

    def finish(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"schema record {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(SchemaRecordStatus.WITHDRAWN)
        self.store.save(item)
        self._note(f"{code} is withdrawn: {reason}")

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


def new_schema_record_manager(store: SchemaRecordStore, clock: Clock) -> SchemaRecordManager:
    return SchemaRecordManager(store=store, validator=default_schema_record_validator(), clock=clock, journal=[])


def classify_schema_record(score: float) -> str:
    """Names the band a schema record score falls in."""
    if score < 7.9:
        return "ok"
    if score < 15.2:
        return "watch"
    if score < 19.6:
        return "critical"
    if score < 53.4:
        return "minimal"
    return "elevated"


def schema_record_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 10)) * 0.91
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def normalize_schema_record_code(code: str) -> str:
    """Puts a schema record code in its canonical SR- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("SR-"):
        return clean
    return f"SR-{clean.replace(' ', '-')}"


def schema_record_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 51103.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 51103.0:
            break
        spent += amount
        accepted += 1
    return accepted


def summarize_topic_bundles_for_record(items: list[TopicBundle]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.effective_total()
    return totals


def derive_schema_records_from_bundle(items: list[TopicBundle]) -> list[SchemaRecord]:
    out: list[SchemaRecord] = []
    for item in items:
        derived = new_schema_record(item.code + "-plan", item.label())
        out.append(derived)
    return out


def summarize_schema_record(item: SchemaRecord) -> str:
    return classify_topic_bundle(item.measured_value())

"""Primary cursor schedules: the record, its validation rules, stores, views, reports, workflow, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take
from acme_data.kit.numbers import percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class PrimaryCursorScheduleStatus(StrEnum):
    """Where a primary cursor schedule is in its life cycle."""

    CREATED = "created"
    VALIDATED = "validated"
    PUBLISHED = "published"
    RETIRED = "retired"


@dataclass
class PrimaryCursorSchedule:
    """A primary cursor schedule. Its code is unique within a tenant."""

    code: str
    title: str
    accuracy: float
    revision: int
    archived: bool
    owner_id: str
    sequence: int
    status: PrimaryCursorScheduleStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case PrimaryCursorScheduleStatus.RETIRED:
                return True
        return False

    def can_move_to(self, next_: PrimaryCursorScheduleStatus) -> bool:
        match self.status:
            case PrimaryCursorScheduleStatus.CREATED:
                return next_ == PrimaryCursorScheduleStatus.PUBLISHED or next_ == PrimaryCursorScheduleStatus.RETIRED
            case PrimaryCursorScheduleStatus.VALIDATED:
                return next_ == PrimaryCursorScheduleStatus.RETIRED
            case PrimaryCursorScheduleStatus.PUBLISHED:
                match next_:
                    case PrimaryCursorScheduleStatus.RETIRED:
                        return True
                return False
        return False

    def move_to(self, next_: PrimaryCursorScheduleStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"primary cursor schedule {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.revision += 1

    def label(self) -> str:
        return f"{self.code} ({self.title})"

    def adjusted_load(self) -> float:
        return round(float(self.sequence) - self.accuracy, 2)

    def copy(self) -> PrimaryCursorSchedule:
        return PrimaryCursorSchedule(
            code=self.code,
            title=self.title,
            accuracy=self.accuracy,
            revision=self.revision,
            archived=self.archived,
            owner_id=self.owner_id,
            sequence=self.sequence,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.title)


def new_primary_cursor_schedule(code: str, title: str) -> PrimaryCursorSchedule:
    """Starts a primary cursor schedule in status created."""
    return PrimaryCursorSchedule(
        code=code,
        title=title,
        accuracy=0.0,
        revision=0,
        archived=False,
        owner_id="",
        sequence=0,
        status=PrimaryCursorScheduleStatus.CREATED,
    )


class PrimaryCursorScheduleRule(Protocol):
    """A rule a primary cursor schedule must pass. Check returns its problems, or none."""

    def check(self, item: PrimaryCursorSchedule) -> list[str]: ...


@dataclass
class PrimaryCursorScheduleTitleLengthRule:
    max_length: int

    def check(self, item: PrimaryCursorSchedule) -> list[str]:
        size = len(item.title)
        if size > self.max_length:
            return [f"title is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class PrimaryCursorScheduleRequiredOwnerIdRule:
    message: str

    def check(self, item: PrimaryCursorSchedule) -> list[str]:
        if item.owner_id.strip() == "":
            return [self.message]
        return []


@dataclass
class PrimaryCursorScheduleSequenceRangeRule:
    min: int
    max: int

    def check(self, item: PrimaryCursorSchedule) -> list[str]:
        value = item.sequence
        problems: list[str] = []
        if value < self.min:
            problems.append(f"sequence {value} is below {self.min}")
        if value > self.max:
            problems.append(f"sequence {value} is above {self.max}")
        return problems


@dataclass
class PrimaryCursorScheduleOwnerIdLengthRule:
    max_length: int

    def check(self, item: PrimaryCursorSchedule) -> list[str]:
        size = len(item.owner_id)
        if size > self.max_length:
            return [f"owner id is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class PrimaryCursorScheduleRevisionRangeRule:
    min: int
    max: int

    def check(self, item: PrimaryCursorSchedule) -> list[str]:
        value = item.revision
        problems: list[str] = []
        if value < self.min:
            problems.append(f"revision {value} is below {self.min}")
        if value > self.max:
            problems.append(f"revision {value} is above {self.max}")
        return problems


@dataclass
class PrimaryCursorScheduleRequiredCodeRule:
    message: str

    def check(self, item: PrimaryCursorSchedule) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class PrimaryCursorScheduleValidator:
    """Runs every rule of a primary cursor schedule."""

    rules: list[PrimaryCursorScheduleRule]

    def validate(self, item: PrimaryCursorSchedule) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: PrimaryCursorSchedule) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[PrimaryCursorSchedule]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_primary_cursor_schedule_validator() -> PrimaryCursorScheduleValidator:
    return PrimaryCursorScheduleValidator(
        rules=[PrimaryCursorScheduleTitleLengthRule(max_length=120), PrimaryCursorScheduleRequiredOwnerIdRule(message="primary cursor schedule needs this field"), PrimaryCursorScheduleSequenceRangeRule(min=16, max=3600), PrimaryCursorScheduleOwnerIdLengthRule(max_length=1000), PrimaryCursorScheduleRevisionRangeRule(min=86400, max=86400), PrimaryCursorScheduleRequiredCodeRule(message="primary cursor schedule needs this field")],
    )


class PrimaryCursorScheduleStore(Protocol):
    """Keeps primary cursor schedules by code."""

    def find(self, code: str) -> PrimaryCursorSchedule | None: ...

    def save(self, item: PrimaryCursorSchedule) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[PrimaryCursorSchedule]: ...


@dataclass
class MemoryPrimaryCursorScheduleStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, PrimaryCursorSchedule]
    order: list[str]

    def find(self, code: str) -> PrimaryCursorSchedule | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: PrimaryCursorSchedule) -> None:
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

    def list(self) -> list[PrimaryCursorSchedule]:
        out: list[PrimaryCursorSchedule] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_primary_cursor_schedule_store() -> PrimaryCursorScheduleStore:
    return MemoryPrimaryCursorScheduleStore(items={}, order=[])


@dataclass
class CachedPrimaryCursorScheduleStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryPrimaryCursorScheduleStore
    entries: dict[str, PrimaryCursorSchedule]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> PrimaryCursorSchedule | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> PrimaryCursorSchedule | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: PrimaryCursorSchedule) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[PrimaryCursorSchedule]:
        return self.inner.list()


def new_cached_primary_cursor_schedule_store(
    inner: MemoryPrimaryCursorScheduleStore,
    ttl: int,
    clock: Clock,
) -> PrimaryCursorScheduleStore:
    return CachedPrimaryCursorScheduleStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class PrimaryCursorScheduleQuery:
    """Selects primary cursor schedules. Empty fields match all."""

    title: str
    min_revision: int
    statuses: list[str]
    limit: int

    def matches(self, item: PrimaryCursorSchedule) -> bool:
        if self.title != "" and normalize(item.title) != normalize(self.title):
            return False
        if item.revision < self.min_revision:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[PrimaryCursorSchedule]) -> list[PrimaryCursorSchedule]:
        matched: list[PrimaryCursorSchedule] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_primary_cursor_schedules(
    store: PrimaryCursorScheduleStore,
    query: PrimaryCursorScheduleQuery,
) -> list[PrimaryCursorSchedule]:
    return query.apply(store.list())


@dataclass
class PrimaryCursorScheduleView:
    """How screens and exports show a primary cursor schedule."""

    code: str
    title: str
    accuracy: str
    revision_text: str
    archived: str
    owner_id_text: str
    sequence: str
    status_label: str


def to_primary_cursor_schedule_view(item: PrimaryCursorSchedule) -> PrimaryCursorScheduleView:
    return PrimaryCursorScheduleView(
        code=truncate(item.code, 80),
        title=item.title,
        accuracy=format(item.accuracy, ".2f"),
        revision_text=str(item.revision),
        archived=f"{item.archived}",
        owner_id_text=truncate(item.owner_id, 120),
        sequence=str(item.sequence),
        status_label=f"{item.status}".upper(),
    )


def to_primary_cursor_schedule_views(items: list[PrimaryCursorSchedule]) -> list[PrimaryCursorScheduleView]:
    views: list[PrimaryCursorScheduleView] = []
    for item in items:
        views.append(to_primary_cursor_schedule_view(item))
    return views


def sum_primary_cursor_schedule_view(view: PrimaryCursorScheduleView) -> float:
    parsed_accuracy = float(view.accuracy)
    parsed_revision = int(view.revision_text)
    parsed_sequence = int(view.sequence)
    return parsed_accuracy + float(parsed_revision) + float(parsed_sequence)


@dataclass
class PrimaryCursorScheduleReport:
    """Totals of primary cursor schedules by title."""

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


def build_primary_cursor_schedule_report(
    title: str,
    items: list[PrimaryCursorSchedule],
    clock: Clock,
) -> PrimaryCursorScheduleReport:
    groups: dict[str, list[PrimaryCursorSchedule]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[PrimaryCursorSchedule] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.adjusted_load()), 2)
        counts[key] = len(members)
    return PrimaryCursorScheduleReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class PrimaryCursorScheduleDesk:
    """Moves primary cursor schedules through their life cycle and keeps a journal of what it did."""

    store: PrimaryCursorScheduleStore
    validator: PrimaryCursorScheduleValidator
    clock: Clock
    journal: list[str]

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def start(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"primary cursor schedule {code} not found")
        self.validator.require_valid(item)
        item.move_to(PrimaryCursorScheduleStatus.VALIDATED)
        self.store.save(item)
        self._note(f"{code} is validated")

    def complete(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"primary cursor schedule {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(PrimaryCursorScheduleStatus.RETIRED)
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


def new_primary_cursor_schedule_desk(store: PrimaryCursorScheduleStore, clock: Clock) -> PrimaryCursorScheduleDesk:
    return PrimaryCursorScheduleDesk(
        store=store,
        validator=default_primary_cursor_schedule_validator(),
        clock=clock,
        journal=[],
    )


def primary_cursor_schedule_bucket(value: float) -> str:
    lower = round_to(value - 25.0, 50.0)
    return f"{lower}-{lower + 50.0}"


def primary_cursor_schedule_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 900:
        return 0
    return span // 60


def normalize_primary_cursor_schedule_code(code: str) -> str:
    """Puts a primary cursor schedule code in its canonical PCS- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("PCS-"):
        return clean
    return f"PCS-{clean.replace(' ', '-')}"

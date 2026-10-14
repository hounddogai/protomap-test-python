"""Incident notices: the record, its validation rules, stores, reports, workflow, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take
from acme_data.kit.numbers import percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class IncidentNoticeStatus(StrEnum):
    """Where a incident notice is in its life cycle."""

    PLANNED = "planned"
    SCHEDULED = "scheduled"
    IN_PROGRESS = "in_progress"
    COMPLETED = "completed"
    CANCELLED = "cancelled"


@dataclass
class IncidentNotice:
    """A incident notice. Its code is unique within a tenant."""

    code: str
    name: str
    freshness_hours: int
    score: float
    channel: str
    batch_size: int
    active: bool
    ceiling: float
    priority: int
    status: IncidentNoticeStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case IncidentNoticeStatus.CANCELLED:
                return True
        return False

    def can_move_to(self, next_: IncidentNoticeStatus) -> bool:
        match self.status:
            case IncidentNoticeStatus.PLANNED:
                return next_ == IncidentNoticeStatus.SCHEDULED or next_ == IncidentNoticeStatus.COMPLETED
            case IncidentNoticeStatus.SCHEDULED:
                match next_:
                    case IncidentNoticeStatus.IN_PROGRESS | IncidentNoticeStatus.CANCELLED:
                        return True
                return False
            case IncidentNoticeStatus.IN_PROGRESS:
                match next_:
                    case IncidentNoticeStatus.COMPLETED | IncidentNoticeStatus.CANCELLED:
                        return True
                return False
            case IncidentNoticeStatus.COMPLETED:
                return next_ == IncidentNoticeStatus.CANCELLED
        return False

    def move_to(self, next_: IncidentNoticeStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"incident notice {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{'incident notice'} {self.code}"

    def net_value(self) -> float:
        return round(self.score - self.ceiling, 2)

    def copy(self) -> IncidentNotice:
        return IncidentNotice(
            code=self.code,
            name=self.name,
            freshness_hours=self.freshness_hours,
            score=self.score,
            channel=self.channel,
            batch_size=self.batch_size,
            active=self.active,
            ceiling=self.ceiling,
            priority=self.priority,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.channel)


def new_incident_notice(code: str, name: str) -> IncidentNotice:
    """Starts a incident notice in status planned."""
    return IncidentNotice(
        code=code,
        name=name,
        freshness_hours=0,
        score=0.0,
        channel="",
        batch_size=0,
        active=False,
        ceiling=0.0,
        priority=0,
        status=IncidentNoticeStatus.PLANNED,
    )


class IncidentNoticeRule(Protocol):
    """A rule a incident notice must pass. Check returns its problems, or none."""

    def check(self, item: IncidentNotice) -> list[str]: ...


@dataclass
class IncidentNoticeCodePrefixRule:
    prefix: str

    def check(self, item: IncidentNotice) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class IncidentNoticeChannelLengthRule:
    max_length: int

    def check(self, item: IncidentNotice) -> list[str]:
        size = len(item.channel)
        if size > self.max_length:
            return [f"channel is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class IncidentNoticeRequiredChannelRule:
    message: str

    def check(self, item: IncidentNotice) -> list[str]:
        if item.channel.strip() == "":
            return [self.message]
        return []


@dataclass
class IncidentNoticeActiveGuardRule:
    limit: int

    def check(self, item: IncidentNotice) -> list[str]:
        if item.active and item.freshness_hours > self.limit:
            return [f"freshness hours {item.freshness_hours} exceeds {self.limit} while active"]
        return []


@dataclass
class IncidentNoticeValidator:
    """Runs every rule of a incident notice."""

    rules: list[IncidentNoticeRule]

    def validate(self, item: IncidentNotice) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: IncidentNotice) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[IncidentNotice]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_incident_notice_validator() -> IncidentNoticeValidator:
    return IncidentNoticeValidator(
        rules=[IncidentNoticeCodePrefixRule(prefix="REF"), IncidentNoticeChannelLengthRule(max_length=80), IncidentNoticeRequiredChannelRule(message="incident notice needs an entry"), IncidentNoticeActiveGuardRule(limit=80)],
    )


class IncidentNoticeStore(Protocol):
    """Keeps incident notices by code."""

    def find(self, code: str) -> IncidentNotice | None: ...

    def save(self, item: IncidentNotice) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[IncidentNotice]: ...


@dataclass
class MemoryIncidentNoticeStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, IncidentNotice]
    order: list[str]

    def find(self, code: str) -> IncidentNotice | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: IncidentNotice) -> None:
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

    def list(self) -> list[IncidentNotice]:
        out: list[IncidentNotice] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_incident_notice_store() -> IncidentNoticeStore:
    return MemoryIncidentNoticeStore(items={}, order=[])


@dataclass
class CachedIncidentNoticeStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryIncidentNoticeStore
    entries: dict[str, IncidentNotice]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> IncidentNotice | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> IncidentNotice | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: IncidentNotice) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[IncidentNotice]:
        return self.inner.list()


def new_cached_incident_notice_store(
    inner: MemoryIncidentNoticeStore,
    ttl: int,
    clock: Clock,
) -> IncidentNoticeStore:
    return CachedIncidentNoticeStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class IncidentNoticeQuery:
    """Selects incident notices. Empty fields match all."""

    channel: str
    min_batch_size: int
    statuses: list[str]
    limit: int

    def matches(self, item: IncidentNotice) -> bool:
        if self.channel != "" and normalize(item.channel) != normalize(self.channel):
            return False
        if item.batch_size < self.min_batch_size:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[IncidentNotice]) -> list[IncidentNotice]:
        matched: list[IncidentNotice] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_incident_notices(store: IncidentNoticeStore, query: IncidentNoticeQuery) -> list[IncidentNotice]:
    return query.apply(store.list())


@dataclass
class IncidentNoticeReport:
    """Totals of incident notices by channel."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["channel", "count", "total", "share"])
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


def build_incident_notice_report(title: str, items: list[IncidentNotice], clock: Clock) -> IncidentNoticeReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        # Closed records count too.
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.net_value()
        counts[key] = counts.get(key, 0) + 1
    return IncidentNoticeReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class IncidentNoticeDesk:
    """Moves incident notices through their life cycle and keeps a journal of what it did."""

    store: IncidentNoticeStore
    validator: IncidentNoticeValidator
    clock: Clock
    journal: list[str]

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def start(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"incident notice {code} not found")
        self.validator.require_valid(item)
        item.move_to(IncidentNoticeStatus.SCHEDULED)
        self.store.save(item)
        self._note(f"{code} is scheduled")

    def finish(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"incident notice {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(IncidentNoticeStatus.CANCELLED)
        self.store.save(item)
        self._note(f"{code} is cancelled: {reason}")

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


def new_incident_notice_desk(store: IncidentNoticeStore, clock: Clock) -> IncidentNoticeDesk:
    return IncidentNoticeDesk(store=store, validator=default_incident_notice_validator(), clock=clock, journal=[])


def incident_notice_bucket(value: float) -> str:
    lower = round_to(value - 12.5, 25.0)
    return f"{lower}-{lower + 25.0}"


def normalize_incident_notice_code(code: str) -> str:
    """Puts a incident notice code in its canonical IN- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("IN-"):
        return clean
    return f"IN-{clean.replace(' ', '-')}"

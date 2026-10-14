"""Rolling view segments: the record, its validation rules, stores, reports, workflow, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take
from acme_data.kit.numbers import percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class RollingViewSegmentStatus(StrEnum):
    """Where a rolling view segment is in its life cycle."""

    CREATED = "created"
    VALIDATED = "validated"
    PUBLISHED = "published"
    RETIRED = "retired"


@dataclass
class RollingViewSegment:
    """One rolling view segment, with what the planners need to act on it."""

    code: str
    title: str
    duration_minutes: int
    visible: bool
    archived: bool
    maximum: float
    currency: str
    amount: float
    drift: float
    column: str
    status: RollingViewSegmentStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case RollingViewSegmentStatus.RETIRED:
                return True
        return False

    def can_move_to(self, next_: RollingViewSegmentStatus) -> bool:
        match self.status:
            case RollingViewSegmentStatus.CREATED:
                match next_:
                    case RollingViewSegmentStatus.RETIRED:
                        return True
                return False
            case RollingViewSegmentStatus.VALIDATED:
                return next_ == RollingViewSegmentStatus.RETIRED
            case RollingViewSegmentStatus.PUBLISHED:
                return next_ == RollingViewSegmentStatus.RETIRED
        return False

    def move_to(self, next_: RollingViewSegmentStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"rolling view segment {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{'rolling view segment'} {self.code}"

    def effective_total(self) -> float:
        return round(self.drift + self.maximum, 2)

    def copy(self) -> RollingViewSegment:
        return RollingViewSegment(
            code=self.code,
            title=self.title,
            duration_minutes=self.duration_minutes,
            visible=self.visible,
            archived=self.archived,
            maximum=self.maximum,
            currency=self.currency,
            amount=self.amount,
            drift=self.drift,
            column=self.column,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.title)


def new_rolling_view_segment(code: str, title: str) -> RollingViewSegment:
    """Starts a rolling view segment in status created."""
    return RollingViewSegment(
        code=code,
        title=title,
        duration_minutes=0,
        visible=False,
        archived=False,
        maximum=0.0,
        currency="",
        amount=0.0,
        drift=0.0,
        column="",
        status=RollingViewSegmentStatus.CREATED,
    )


class RollingViewSegmentRule(Protocol):
    """A rule a rolling view segment must pass. Check returns its problems, or none."""

    def check(self, item: RollingViewSegment) -> list[str]: ...


@dataclass
class RollingViewSegmentDriftRangeRule:
    min: float
    max: float

    def check(self, item: RollingViewSegment) -> list[str]:
        value = item.drift
        problems: list[str] = []
        if value < self.min:
            problems.append(f"drift {value} is below {self.min}")
        if value > self.max:
            problems.append(f"drift {value} is above {self.max}")
        return problems


@dataclass
class RollingViewSegmentMaximumRangeRule:
    min: float
    max: float

    def check(self, item: RollingViewSegment) -> list[str]:
        value = item.maximum
        if value < self.min or value > self.max:
            return [f"maximum {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class RollingViewSegmentCodeLengthRule:
    max_length: int

    def check(self, item: RollingViewSegment) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class RollingViewSegmentCodePrefixRule:
    prefix: str

    def check(self, item: RollingViewSegment) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class RollingViewSegmentDurationMinutesRangeRule:
    min: int
    max: int

    def check(self, item: RollingViewSegment) -> list[str]:
        value = item.duration_minutes
        problems: list[str] = []
        if value < self.min:
            problems.append(f"duration minutes {value} is below {self.min}")
        if value > self.max:
            problems.append(f"duration minutes {value} is above {self.max}")
        return problems


@dataclass
class RollingViewSegmentColumnLengthRule:
    max_length: int

    def check(self, item: RollingViewSegment) -> list[str]:
        size = len(item.column)
        if size > self.max_length:
            return [f"column is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class RollingViewSegmentValidator:
    """Runs every rule of a rolling view segment."""

    rules: list[RollingViewSegmentRule]

    def validate(self, item: RollingViewSegment) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: RollingViewSegment) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[RollingViewSegment]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_rolling_view_segment_validator() -> RollingViewSegmentValidator:
    return RollingViewSegmentValidator(
        rules=[RollingViewSegmentDriftRangeRule(min=7.0, max=1737.8), RollingViewSegmentMaximumRangeRule(min=9.2, max=2796.1), RollingViewSegmentCodeLengthRule(max_length=3600), RollingViewSegmentCodePrefixRule(prefix="X"), RollingViewSegmentDurationMinutesRangeRule(min=16, max=32), RollingViewSegmentColumnLengthRule(max_length=86400)],
    )


class RollingViewSegmentStore(Protocol):
    """Keeps rolling view segments by code."""

    def find(self, code: str) -> RollingViewSegment | None: ...

    def save(self, item: RollingViewSegment) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[RollingViewSegment]: ...


@dataclass
class MemoryRollingViewSegmentStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, RollingViewSegment]
    order: list[str]

    def find(self, code: str) -> RollingViewSegment | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: RollingViewSegment) -> None:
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

    def list(self) -> list[RollingViewSegment]:
        out: list[RollingViewSegment] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_rolling_view_segment_store() -> RollingViewSegmentStore:
    return MemoryRollingViewSegmentStore(items={}, order=[])


@dataclass
class CachedRollingViewSegmentStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryRollingViewSegmentStore
    entries: dict[str, RollingViewSegment]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> RollingViewSegment | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> RollingViewSegment | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: RollingViewSegment) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[RollingViewSegment]:
        return self.inner.list()


def new_cached_rolling_view_segment_store(
    inner: MemoryRollingViewSegmentStore,
    ttl: int,
    clock: Clock,
) -> RollingViewSegmentStore:
    return CachedRollingViewSegmentStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class RollingViewSegmentQuery:
    """Selects rolling view segments. Empty fields match all."""

    title: str
    min_drift: float
    statuses: list[str]
    limit: int

    def matches(self, item: RollingViewSegment) -> bool:
        if self.title != "" and normalize(item.title) != normalize(self.title):
            return False
        if item.drift < self.min_drift:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[RollingViewSegment]) -> list[RollingViewSegment]:
        matched: list[RollingViewSegment] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_rolling_view_segments(
    store: RollingViewSegmentStore,
    query: RollingViewSegmentQuery,
) -> list[RollingViewSegment]:
    return query.apply(store.list())


@dataclass
class RollingViewSegmentReport:
    """Totals of rolling view segments by title."""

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


def build_rolling_view_segment_report(
    title: str,
    items: list[RollingViewSegment],
    clock: Clock,
) -> RollingViewSegmentReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        if item.is_terminal():
            continue
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.effective_total()
        counts[key] = counts.get(key, 0) + 1
    return RollingViewSegmentReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class RollingViewSegmentService:
    """Moves rolling view segments through their life cycle and keeps a journal of what it did."""

    store: RollingViewSegmentStore
    validator: RollingViewSegmentValidator
    clock: Clock
    journal: list[str]

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def start(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"rolling view segment {code} not found")
        self.validator.require_valid(item)
        item.move_to(RollingViewSegmentStatus.VALIDATED)
        self.store.save(item)
        self._note(f"{code} is validated")

    def finish(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"rolling view segment {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(RollingViewSegmentStatus.RETIRED)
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


def new_rolling_view_segment_service(store: RollingViewSegmentStore, clock: Clock) -> RollingViewSegmentService:
    return RollingViewSegmentService(
        store=store,
        validator=default_rolling_view_segment_validator(),
        clock=clock,
        journal=[],
    )


def rolling_view_segment_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    # No grace period.
    return span // 3600


def rolling_view_segment_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 20120.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 20120.0:
            break
        spent += amount
        accepted += 1
    return accepted


def rolling_view_segment_bucket(value: float) -> str:
    lower = round_to(value - 2.5, 5.0)
    return f"{lower}-{lower + 5.0}"


def normalize_rolling_view_segment_code(code: str) -> str:
    """Puts a rolling view segment code in its canonical RVS- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("RVS-"):
        return clean
    return f"RVS-{clean.replace(' ', '-')}"

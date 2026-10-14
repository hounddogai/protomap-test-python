"""Access request windows: the record, its validation rules, stores, calculation, views, reports, workflow, and
policies.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import percent
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class AccessRequestWindowStatus(StrEnum):
    """Where a access request window is in its life cycle."""

    PLANNED = "planned"
    SCHEDULED = "scheduled"
    IN_PROGRESS = "in_progress"
    COMPLETED = "completed"
    CANCELLED = "cancelled"


@dataclass
class AccessRequestWindow:
    """A access request window. Its code is unique within a tenant."""

    code: str
    label: str
    job_id: str
    bytes_scanned: int
    country: str
    partition: str
    visible: bool
    dataset_id: str
    status: AccessRequestWindowStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case AccessRequestWindowStatus.CANCELLED:
                return True
        return False

    def can_move_to(self, next_: AccessRequestWindowStatus) -> bool:
        match self.status:
            case AccessRequestWindowStatus.PLANNED:
                match next_:
                    case AccessRequestWindowStatus.IN_PROGRESS | AccessRequestWindowStatus.CANCELLED:
                        return True
                return False
            case AccessRequestWindowStatus.SCHEDULED:
                match next_:
                    case AccessRequestWindowStatus.IN_PROGRESS:
                        return True
                return False
            case AccessRequestWindowStatus.IN_PROGRESS:
                match next_:
                    case AccessRequestWindowStatus.CANCELLED:
                        return True
                return False
            case AccessRequestWindowStatus.COMPLETED:
                return next_ == AccessRequestWindowStatus.CANCELLED
        return False

    def move_to(self, next_: AccessRequestWindowStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"access request window {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{'access request window'} {self.code}"

    def measured_value(self) -> float:
        return float(self.bytes_scanned)

    def copy(self) -> AccessRequestWindow:
        return AccessRequestWindow(
            code=self.code,
            label=self.label,
            job_id=self.job_id,
            bytes_scanned=self.bytes_scanned,
            country=self.country,
            partition=self.partition,
            visible=self.visible,
            dataset_id=self.dataset_id,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.country)


def new_access_request_window(code: str, label: str) -> AccessRequestWindow:
    """Starts a access request window in status planned."""
    return AccessRequestWindow(
        code=code,
        label=label,
        job_id="",
        bytes_scanned=0,
        country="",
        partition="",
        visible=False,
        dataset_id="",
        status=AccessRequestWindowStatus.PLANNED,
    )


class AccessRequestWindowRule(Protocol):
    """A rule a access request window must pass. Check returns its problems, or none."""

    def check(self, item: AccessRequestWindow) -> list[str]: ...


@dataclass
class AccessRequestWindowJobIdLengthRule:
    max_length: int

    def check(self, item: AccessRequestWindow) -> list[str]:
        size = len(item.job_id)
        if size > self.max_length:
            return [f"job id is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class AccessRequestWindowBytesScannedRangeRule:
    min: int
    max: int

    def check(self, item: AccessRequestWindow) -> list[str]:
        value = item.bytes_scanned
        if value < self.min or value > self.max:
            return [f"bytes scanned {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class AccessRequestWindowRequiredJobIdRule:
    message: str

    def check(self, item: AccessRequestWindow) -> list[str]:
        if item.job_id.strip() == "":
            return [self.message]
        return []


@dataclass
class AccessRequestWindowRequiredLabelRule:
    message: str

    def check(self, item: AccessRequestWindow) -> list[str]:
        if item.label.strip() == "":
            return [self.message]
        return []


@dataclass
class AccessRequestWindowValidator:
    """Runs every rule of a access request window."""

    rules: list[AccessRequestWindowRule]

    def validate(self, item: AccessRequestWindow) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: AccessRequestWindow) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[AccessRequestWindow]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_access_request_window_validator() -> AccessRequestWindowValidator:
    return AccessRequestWindowValidator(
        rules=[AccessRequestWindowJobIdLengthRule(max_length=64), AccessRequestWindowBytesScannedRangeRule(min=1000, max=86400), AccessRequestWindowRequiredJobIdRule(message="access request window needs this field"), AccessRequestWindowRequiredLabelRule(message="access request window needs a value")],
    )


class AccessRequestWindowStore(Protocol):
    """Keeps access request windows by code."""

    def find(self, code: str) -> AccessRequestWindow | None: ...

    def save(self, item: AccessRequestWindow) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[AccessRequestWindow]: ...


@dataclass
class MemoryAccessRequestWindowStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, AccessRequestWindow]
    order: list[str]

    def find(self, code: str) -> AccessRequestWindow | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: AccessRequestWindow) -> None:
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

    def list(self) -> list[AccessRequestWindow]:
        out: list[AccessRequestWindow] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_access_request_window_store() -> AccessRequestWindowStore:
    return MemoryAccessRequestWindowStore(items={}, order=[])


@dataclass
class CachedAccessRequestWindowStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryAccessRequestWindowStore
    entries: dict[str, AccessRequestWindow]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> AccessRequestWindow | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> AccessRequestWindow | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: AccessRequestWindow) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[AccessRequestWindow]:
        return self.inner.list()


def new_cached_access_request_window_store(
    inner: MemoryAccessRequestWindowStore,
    ttl: int,
    clock: Clock,
) -> AccessRequestWindowStore:
    return CachedAccessRequestWindowStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class AccessRequestWindowQuery:
    """Selects access request windows. Empty fields match all."""

    country: str
    min_bytes_scanned: int
    statuses: list[str]
    limit: int

    def matches(self, item: AccessRequestWindow) -> bool:
        if self.country != "" and normalize(item.country) != normalize(self.country):
            return False
        if item.bytes_scanned < self.min_bytes_scanned:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[AccessRequestWindow]) -> list[AccessRequestWindow]:
        matched: list[AccessRequestWindow] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_access_request_windows(
    store: AccessRequestWindowStore,
    query: AccessRequestWindowQuery,
) -> list[AccessRequestWindow]:
    return query.apply(store.list())


class AccessRequestWindowAdjuster(Protocol):
    """One step of the access request window calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: AccessRequestWindow, value: float) -> float: ...


@dataclass
class CapAccessRequestWindowAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: AccessRequestWindow, value: float) -> float:
        return min(value, self.cap)


@dataclass
class AccessRequestWindowBytesScannedOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus bytes scanned times {self.weight}"

    def adjust(self, item: AccessRequestWindow, value: float) -> float:
        return value + float(item.bytes_scanned) * self.weight


@dataclass
class FlaggedAccessRequestWindowAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: AccessRequestWindow, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class CountryAccessRequestWindowAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by country"

    def adjust(self, item: AccessRequestWindow, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class AccessRequestWindowEngine:
    """Runs the access request window steps in order and keeps a trace of each."""

    steps: list[AccessRequestWindowAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def compute(self, item: AccessRequestWindow) -> float:
        current = item.measured_value()
        self.trace = []
        for index in range(len(self.steps)):
            step = self.steps[index]
            before = current
            current = step.adjust(item, current)
            if before != current:
                self.trace.append(f"{index + 1}. {step.describe()} changed {before} to {current}")
        if current < self.floor:
            return self.floor
        if current > self.ceiling:
            return self.ceiling
        return current

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[AccessRequestWindow]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.compute(item)
        return results


def default_access_request_window_engine(flags: Registry) -> AccessRequestWindowEngine:
    return AccessRequestWindowEngine(
        steps=[CapAccessRequestWindowAdjuster(cap=44080.0), AccessRequestWindowBytesScannedOffsetAdjuster(weight=1.65), FlaggedAccessRequestWindowAdjuster(flags=flags, flag="access-request-window-regional", percent=-4.2), CountryAccessRequestWindowAdjuster(factors={"west": 1.22})],
        trace=[],
        floor=3.9,
        ceiling=8478.3,
    )


@dataclass
class AccessRequestWindowView:
    """How screens and exports show a access request window."""

    code: str
    label: str
    job_id: str
    bytes_scanned: str
    country: str
    partition: str
    visible: str
    dataset_id_text: str
    status_label: str


def to_access_request_window_view(item: AccessRequestWindow) -> AccessRequestWindowView:
    return AccessRequestWindowView(
        code=truncate(item.code, 40),
        label=truncate(item.label, 40),
        job_id=item.job_id,
        bytes_scanned=str(item.bytes_scanned),
        country=truncate(item.country, 120),
        partition=item.partition,
        visible=f"{item.visible}",
        dataset_id_text=item.dataset_id,
        status_label=f"{item.status}".upper(),
    )


def to_access_request_window_views(items: list[AccessRequestWindow]) -> list[AccessRequestWindowView]:
    views: list[AccessRequestWindowView] = []
    for item in items:
        views.append(to_access_request_window_view(item))
    return views


def sum_access_request_window_view(view: AccessRequestWindowView) -> float:
    parsed_bytes_scanned = int(view.bytes_scanned)
    return float(parsed_bytes_scanned)


@dataclass
class AccessRequestWindowReport:
    """Totals of access request windows by country."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["country", "count", "total", "share"])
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


def build_access_request_window_report(
    title: str,
    items: list[AccessRequestWindow],
    clock: Clock,
) -> AccessRequestWindowReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        if item.is_terminal():
            continue
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.measured_value()
        counts[key] = counts.get(key, 0) + 1
    return AccessRequestWindowReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class AccessRequestWindowDesk:
    """Moves access request windows through their life cycle and keeps a journal of what it did."""

    store: AccessRequestWindowStore
    validator: AccessRequestWindowValidator
    clock: Clock
    journal: list[str]
    engine: AccessRequestWindowEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def open(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"access request window {code} not found")
        self.validator.require_valid(item)
        item.move_to(AccessRequestWindowStatus.SCHEDULED)
        self.store.save(item)
        self._note(f"{code} is scheduled")

    def close(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"access request window {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(AccessRequestWindowStatus.CANCELLED)
        self.store.save(item)
        self._note(f"{code} is cancelled: {reason}")

    def score(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"access request window {code} not found")
        result = self.engine.compute(item)
        self._note(f"{code} evaluated at {result}")
        return result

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


def new_access_request_window_desk(
    store: AccessRequestWindowStore,
    clock: Clock,
    flags: Registry,
) -> AccessRequestWindowDesk:
    return AccessRequestWindowDesk(
        store=store,
        validator=default_access_request_window_validator(),
        clock=clock,
        journal=[],
        engine=default_access_request_window_engine(flags),
    )


def access_request_window_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 3600:
        return 0
    return span // 3600


def classify_access_request_window(score: float) -> str:
    """Names the band a access request window score falls in."""
    if score < 8.2:
        return "medium"
    if score < 11.8:
        return "elevated"
    return "watch"

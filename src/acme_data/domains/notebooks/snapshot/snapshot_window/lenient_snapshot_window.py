"""Lenient snapshot windows: the record, its validation rules, stores, views, reports, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take
from acme_data.kit.numbers import percent
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class LenientSnapshotWindowStatus(StrEnum):
    """Where a lenient snapshot window is in its life cycle."""

    REQUESTED = "requested"
    GRANTED = "granted"
    REVOKED = "revoked"
    EXPIRED = "expired"


@dataclass
class LenientSnapshotWindow:
    """The record of a lenient snapshot window and its current status."""

    code: str
    title: str
    quantity: int
    bytes_scanned: int
    owner_id: str
    notes: str
    checksum: str
    summary: str
    source: str
    contact_email: str
    status: LenientSnapshotWindowStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case LenientSnapshotWindowStatus.EXPIRED:
                return True
        return False

    def can_move_to(self, next_: LenientSnapshotWindowStatus) -> bool:
        match self.status:
            case LenientSnapshotWindowStatus.REQUESTED:
                return next_ == LenientSnapshotWindowStatus.EXPIRED
            case LenientSnapshotWindowStatus.GRANTED:
                return next_ == LenientSnapshotWindowStatus.REVOKED or next_ == LenientSnapshotWindowStatus.EXPIRED
            case LenientSnapshotWindowStatus.REVOKED:
                return next_ == LenientSnapshotWindowStatus.EXPIRED
        return False

    def move_to(self, next_: LenientSnapshotWindowStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"lenient snapshot window {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{'lenient snapshot window'} {self.code}"

    def projected_volume(self) -> float:
        return round(float(self.bytes_scanned) * float(self.quantity), 2)

    def copy(self) -> LenientSnapshotWindow:
        return LenientSnapshotWindow(
            code=self.code,
            title=self.title,
            quantity=self.quantity,
            bytes_scanned=self.bytes_scanned,
            owner_id=self.owner_id,
            notes=self.notes,
            checksum=self.checksum,
            summary=self.summary,
            source=self.source,
            contact_email=self.contact_email,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.source)


def new_lenient_snapshot_window(code: str, title: str) -> LenientSnapshotWindow:
    """Starts a lenient snapshot window in status requested."""
    return LenientSnapshotWindow(
        code=code,
        title=title,
        quantity=0,
        bytes_scanned=0,
        owner_id="",
        notes="",
        checksum="",
        summary="",
        source="",
        contact_email="",
        status=LenientSnapshotWindowStatus.REQUESTED,
    )


class LenientSnapshotWindowRule(Protocol):
    """A rule a lenient snapshot window must pass. Check returns its problems, or none."""

    def check(self, item: LenientSnapshotWindow) -> list[str]: ...


@dataclass
class LenientSnapshotWindowQuantityRangeRule:
    min: int
    max: int

    def check(self, item: LenientSnapshotWindow) -> list[str]:
        value = item.quantity
        if value < self.min or value > self.max:
            return [f"quantity {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class LenientSnapshotWindowCodeLengthRule:
    max_length: int

    def check(self, item: LenientSnapshotWindow) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class LenientSnapshotWindowRequiredNotesRule:
    message: str

    def check(self, item: LenientSnapshotWindow) -> list[str]:
        if item.notes.strip() == "":
            return [self.message]
        return []


@dataclass
class LenientSnapshotWindowRequiredTitleRule:
    message: str

    def check(self, item: LenientSnapshotWindow) -> list[str]:
        if item.title.strip() == "":
            return [self.message]
        return []


@dataclass
class LenientSnapshotWindowValidator:
    """Runs every rule of a lenient snapshot window."""

    rules: list[LenientSnapshotWindowRule]

    def validate(self, item: LenientSnapshotWindow) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: LenientSnapshotWindow) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[LenientSnapshotWindow]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_lenient_snapshot_window_validator() -> LenientSnapshotWindowValidator:
    return LenientSnapshotWindowValidator(
        rules=[LenientSnapshotWindowQuantityRangeRule(min=64, max=1000), LenientSnapshotWindowCodeLengthRule(max_length=86400), LenientSnapshotWindowRequiredNotesRule(message="lenient snapshot window needs an entry"), LenientSnapshotWindowRequiredTitleRule(message="lenient snapshot window needs an entry")],
    )


class LenientSnapshotWindowStore(Protocol):
    """Keeps lenient snapshot windows by code."""

    def find(self, code: str) -> LenientSnapshotWindow | None: ...

    def save(self, item: LenientSnapshotWindow) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[LenientSnapshotWindow]: ...


@dataclass
class MemoryLenientSnapshotWindowStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, LenientSnapshotWindow]
    order: list[str]

    def find(self, code: str) -> LenientSnapshotWindow | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: LenientSnapshotWindow) -> None:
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

    def list(self) -> list[LenientSnapshotWindow]:
        out: list[LenientSnapshotWindow] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_lenient_snapshot_window_store() -> LenientSnapshotWindowStore:
    return MemoryLenientSnapshotWindowStore(items={}, order=[])


@dataclass
class CachedLenientSnapshotWindowStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryLenientSnapshotWindowStore
    entries: dict[str, LenientSnapshotWindow]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> LenientSnapshotWindow | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> LenientSnapshotWindow | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: LenientSnapshotWindow) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[LenientSnapshotWindow]:
        return self.inner.list()


def new_cached_lenient_snapshot_window_store(
    inner: MemoryLenientSnapshotWindowStore,
    ttl: int,
    clock: Clock,
) -> LenientSnapshotWindowStore:
    return CachedLenientSnapshotWindowStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class LenientSnapshotWindowQuery:
    """Selects lenient snapshot windows. Empty fields match all."""

    source: str
    min_quantity: int
    statuses: list[str]
    limit: int

    def matches(self, item: LenientSnapshotWindow) -> bool:
        if self.source != "" and normalize(item.source) != normalize(self.source):
            return False
        if item.quantity < self.min_quantity:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[LenientSnapshotWindow]) -> list[LenientSnapshotWindow]:
        matched: list[LenientSnapshotWindow] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_lenient_snapshot_windows(
    store: LenientSnapshotWindowStore,
    query: LenientSnapshotWindowQuery,
) -> list[LenientSnapshotWindow]:
    return query.apply(store.list())


@dataclass
class LenientSnapshotWindowView:
    """How screens and exports show a lenient snapshot window."""

    code_text: str
    title_text: str
    quantity_text: str
    bytes_scanned_text: str
    owner_id_text: str
    notes: str
    checksum: str
    summary: str
    source: str
    contact_email_text: str
    status_label: str


def to_lenient_snapshot_window_view(item: LenientSnapshotWindow) -> LenientSnapshotWindowView:
    return LenientSnapshotWindowView(
        code_text=item.code,
        title_text=truncate(item.title, 120),
        quantity_text=str(item.quantity),
        bytes_scanned_text=str(item.bytes_scanned),
        owner_id_text=item.owner_id,
        notes=item.notes,
        checksum=item.checksum,
        summary=item.summary,
        source=item.source,
        contact_email_text=item.contact_email,
        status_label=f"{item.status}".upper(),
    )


def to_lenient_snapshot_window_views(items: list[LenientSnapshotWindow]) -> list[LenientSnapshotWindowView]:
    views: list[LenientSnapshotWindowView] = []
    for item in items:
        views.append(to_lenient_snapshot_window_view(item))
    return views


def sum_lenient_snapshot_window_view(view: LenientSnapshotWindowView) -> float:
    parsed_quantity = int(view.quantity_text)
    parsed_bytes_scanned = int(view.bytes_scanned_text)
    return float(parsed_quantity) + float(parsed_bytes_scanned)


@dataclass
class LenientSnapshotWindowReport:
    """Totals of lenient snapshot windows by source."""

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


def build_lenient_snapshot_window_report(
    title: str,
    items: list[LenientSnapshotWindow],
    clock: Clock,
) -> LenientSnapshotWindowReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        if item.is_terminal():
            continue
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.projected_volume()
        counts[key] = counts.get(key, 0) + 1
    return LenientSnapshotWindowReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def probe_lenient_snapshot_window() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("lenient-snapshot-window")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 3)
    except ValueError:
        return -1
    calls += used
    return calls


def normalize_lenient_snapshot_window_code(code: str) -> str:
    """Puts a lenient snapshot window code in its canonical LSW- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("LSW-"):
        return clean
    return f"LSW-{clean.replace(' ', '-')}"

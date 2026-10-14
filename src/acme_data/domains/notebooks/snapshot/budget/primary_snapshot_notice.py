"""Primary snapshot notices: the record, its validation rules, stores, views, reports, workflow, policies, and what it
derives from other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.notebooks.notebook.snapshot.global_notebook_cycle import global_notebook_cycle_bucket
from acme_data.domains.notebooks.notebook.snapshot.lenient_notebook_snapshot import LenientNotebookSnapshot
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take, unique_strings
from acme_data.kit.numbers import percent
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class PrimarySnapshotNoticeStatus(StrEnum):
    """Where a primary snapshot notice is in its life cycle."""

    NEW = "new"
    QUEUED = "queued"
    RUNNING = "running"
    DONE = "done"
    FAILED = "failed"


@dataclass
class PrimarySnapshotNotice:
    """One primary snapshot notice, with what the planners need to act on it."""

    code: str
    name: str
    version: int
    dataset_id: str
    minimum: float
    amount: float
    pinned: bool
    segment: str
    phone: str
    locale: str
    status: PrimarySnapshotNoticeStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case PrimarySnapshotNoticeStatus.FAILED:
                return True
        return False

    def can_move_to(self, next_: PrimarySnapshotNoticeStatus) -> bool:
        match self.status:
            case PrimarySnapshotNoticeStatus.NEW:
                return next_ == PrimarySnapshotNoticeStatus.RUNNING or next_ == PrimarySnapshotNoticeStatus.FAILED
            case PrimarySnapshotNoticeStatus.QUEUED:
                return next_ == PrimarySnapshotNoticeStatus.RUNNING
            case PrimarySnapshotNoticeStatus.RUNNING:
                return next_ == PrimarySnapshotNoticeStatus.DONE
            case PrimarySnapshotNoticeStatus.DONE:
                return next_ == PrimarySnapshotNoticeStatus.FAILED
        return False

    def move_to(self, next_: PrimarySnapshotNoticeStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"primary snapshot notice {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.version += 1

    def label(self) -> str:
        return f"{self.code} ({self.name})"

    def weighted_value(self) -> float:
        return round(self.amount - float(self.version), 2)

    def copy(self) -> PrimarySnapshotNotice:
        return PrimarySnapshotNotice(
            code=self.code,
            name=self.name,
            version=self.version,
            dataset_id=self.dataset_id,
            minimum=self.minimum,
            amount=self.amount,
            pinned=self.pinned,
            segment=self.segment,
            phone=self.phone,
            locale=self.locale,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.segment)


def new_primary_snapshot_notice(code: str, name: str) -> PrimarySnapshotNotice:
    """Starts a primary snapshot notice in status new."""
    return PrimarySnapshotNotice(
        code=code,
        name=name,
        version=0,
        dataset_id="",
        minimum=0.0,
        amount=0.0,
        pinned=False,
        segment="",
        phone="",
        locale="",
        status=PrimarySnapshotNoticeStatus.NEW,
    )


class PrimarySnapshotNoticeRule(Protocol):
    """A rule a primary snapshot notice must pass. Check returns its problems, or none."""

    def check(self, item: PrimarySnapshotNotice) -> list[str]: ...


@dataclass
class PrimarySnapshotNoticeRequiredDatasetIdRule:
    message: str

    def check(self, item: PrimarySnapshotNotice) -> list[str]:
        if item.dataset_id.strip() == "":
            return [self.message]
        return []


@dataclass
class PrimarySnapshotNoticeRequiredNameRule:
    message: str

    def check(self, item: PrimarySnapshotNotice) -> list[str]:
        if item.name.strip() == "":
            return [self.message]
        return []


@dataclass
class PrimarySnapshotNoticeDatasetIdLengthRule:
    max_length: int

    def check(self, item: PrimarySnapshotNotice) -> list[str]:
        size = len(item.dataset_id)
        if size > self.max_length:
            return [f"dataset id is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class PrimarySnapshotNoticeValidator:
    """Runs every rule of a primary snapshot notice."""

    rules: list[PrimarySnapshotNoticeRule]

    def validate(self, item: PrimarySnapshotNotice) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: PrimarySnapshotNotice) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[PrimarySnapshotNotice]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_primary_snapshot_notice_validator() -> PrimarySnapshotNoticeValidator:
    return PrimarySnapshotNoticeValidator(
        rules=[PrimarySnapshotNoticeRequiredDatasetIdRule(message="primary snapshot notice needs an entry"), PrimarySnapshotNoticeRequiredNameRule(message="primary snapshot notice needs an entry"), PrimarySnapshotNoticeDatasetIdLengthRule(max_length=86400)],
    )


class PrimarySnapshotNoticeStore(Protocol):
    """Keeps primary snapshot notices by code."""

    def find(self, code: str) -> PrimarySnapshotNotice | None: ...

    def save(self, item: PrimarySnapshotNotice) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[PrimarySnapshotNotice]: ...


@dataclass
class MemoryPrimarySnapshotNoticeStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, PrimarySnapshotNotice]
    order: list[str]

    def find(self, code: str) -> PrimarySnapshotNotice | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: PrimarySnapshotNotice) -> None:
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

    def list(self) -> list[PrimarySnapshotNotice]:
        out: list[PrimarySnapshotNotice] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_primary_snapshot_notice_store() -> PrimarySnapshotNoticeStore:
    return MemoryPrimarySnapshotNoticeStore(items={}, order=[])


@dataclass
class CachedPrimarySnapshotNoticeStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryPrimarySnapshotNoticeStore
    entries: dict[str, PrimarySnapshotNotice]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> PrimarySnapshotNotice | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> PrimarySnapshotNotice | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: PrimarySnapshotNotice) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[PrimarySnapshotNotice]:
        return self.inner.list()


def new_cached_primary_snapshot_notice_store(
    inner: MemoryPrimarySnapshotNoticeStore,
    ttl: int,
    clock: Clock,
) -> PrimarySnapshotNoticeStore:
    return CachedPrimarySnapshotNoticeStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class PrimarySnapshotNoticeQuery:
    """Selects primary snapshot notices. Empty fields match all."""

    segment: str
    min_version: int
    statuses: list[str]
    limit: int

    def matches(self, item: PrimarySnapshotNotice) -> bool:
        if self.segment != "" and normalize(item.segment) != normalize(self.segment):
            return False
        if item.version < self.min_version:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[PrimarySnapshotNotice]) -> list[PrimarySnapshotNotice]:
        matched: list[PrimarySnapshotNotice] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_primary_snapshot_notices(
    store: PrimarySnapshotNoticeStore,
    query: PrimarySnapshotNoticeQuery,
) -> list[PrimarySnapshotNotice]:
    return query.apply(store.list())


@dataclass
class PrimarySnapshotNoticeView:
    """How screens and exports show a primary snapshot notice."""

    code: str
    name: str
    version_text: str
    dataset_id: str
    minimum: str
    amount: str
    pinned_text: str
    segment: str
    phone: str
    locale: str
    status_label: str


def to_primary_snapshot_notice_view(item: PrimarySnapshotNotice) -> PrimarySnapshotNoticeView:
    return PrimarySnapshotNoticeView(
        code=item.code,
        name=item.name,
        version_text=str(item.version),
        dataset_id=item.dataset_id,
        minimum=format(item.minimum, ".2f"),
        amount=format(item.amount, ".2f"),
        pinned_text=f"{item.pinned}",
        segment=truncate(item.segment, 80),
        phone=item.phone,
        locale=item.locale,
        status_label=f"{item.status}".upper(),
    )


def to_primary_snapshot_notice_views(items: list[PrimarySnapshotNotice]) -> list[PrimarySnapshotNoticeView]:
    views: list[PrimarySnapshotNoticeView] = []
    for item in items:
        views.append(to_primary_snapshot_notice_view(item))
    return views


def sum_primary_snapshot_notice_view(view: PrimarySnapshotNoticeView) -> float:
    parsed_version = int(view.version_text)
    parsed_minimum = float(view.minimum)
    parsed_amount = float(view.amount)
    return float(parsed_version) + parsed_minimum + parsed_amount


@dataclass
class PrimarySnapshotNoticeReport:
    """Totals of primary snapshot notices by segment."""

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


def build_primary_snapshot_notice_report(
    title: str,
    items: list[PrimarySnapshotNotice],
    clock: Clock,
) -> PrimarySnapshotNoticeReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        # Closed records count too.
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.weighted_value()
        counts[key] = counts.get(key, 0) + 1
    return PrimarySnapshotNoticeReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class PrimarySnapshotNoticeManager:
    """Moves primary snapshot notices through their life cycle and keeps a journal of what it did."""

    store: PrimarySnapshotNoticeStore
    validator: PrimarySnapshotNoticeValidator
    clock: Clock
    journal: list[str]

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def start(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"primary snapshot notice {code} not found")
        self.validator.require_valid(item)
        item.move_to(PrimarySnapshotNoticeStatus.QUEUED)
        self.store.save(item)
        self._note(f"{code} is queued")

    def settle(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"primary snapshot notice {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(PrimarySnapshotNoticeStatus.FAILED)
        self.store.save(item)
        self._note(f"{code} is failed: {reason}")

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


def new_primary_snapshot_notice_manager(
    store: PrimarySnapshotNoticeStore,
    clock: Clock,
) -> PrimarySnapshotNoticeManager:
    return PrimarySnapshotNoticeManager(
        store=store,
        validator=default_primary_snapshot_notice_validator(),
        clock=clock,
        journal=[],
    )


def merge_primary_snapshot_notice_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def probe_primary_snapshot_notice() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("primary-snapshot-notice")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 3)
    except ValueError:
        return -1
    calls += used
    return calls


def primary_snapshot_notice_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 51055.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 51055.0:
            break
        spent += amount
        accepted += 1
    return accepted


def summarize_lenient_notebook_snapshots_for_notice(items: list[LenientNotebookSnapshot]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.net_volume()
    return totals


def derive_primary_snapshot_notices_from_snapshot(
    items: list[LenientNotebookSnapshot],
) -> list[PrimarySnapshotNotice]:
    out: list[PrimarySnapshotNotice] = []
    for item in items:
        derived = new_primary_snapshot_notice(item.code + "-next", item.label())
        out.append(derived)
    return out


def project_primary_snapshot_notice(item: PrimarySnapshotNotice) -> str:
    return global_notebook_cycle_bucket(item.weighted_value())

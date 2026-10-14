"""Default cell run manifests: the record, its validation rules, stores, reports, workflow, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take, unique_strings
from acme_data.kit.numbers import percent
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class DefaultCellRunManifestStatus(StrEnum):
    """Where a default cell run manifest is in its life cycle."""

    NEW = "new"
    QUEUED = "queued"
    RUNNING = "running"
    DONE = "done"
    FAILED = "failed"


@dataclass
class DefaultCellRunManifest:
    """A default cell run manifest. Its code is unique within a tenant."""

    code: str
    title: str
    watermark: int
    window_days: int
    source: str
    status: DefaultCellRunManifestStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case DefaultCellRunManifestStatus.FAILED:
                return True
        return False

    def can_move_to(self, next_: DefaultCellRunManifestStatus) -> bool:
        match self.status:
            case DefaultCellRunManifestStatus.NEW:
                match next_:
                    case DefaultCellRunManifestStatus.DONE:
                        return True
                return False
            case DefaultCellRunManifestStatus.QUEUED:
                return next_ == DefaultCellRunManifestStatus.FAILED
            case DefaultCellRunManifestStatus.RUNNING:
                return next_ == DefaultCellRunManifestStatus.FAILED
            case DefaultCellRunManifestStatus.DONE:
                return next_ == DefaultCellRunManifestStatus.FAILED
        return False

    def move_to(self, next_: DefaultCellRunManifestStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"default cell run manifest {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code} [{self.title}]"

    def projected_exposure(self) -> float:
        return round(float(self.watermark) * float(self.window_days), 2)

    def copy(self) -> DefaultCellRunManifest:
        return DefaultCellRunManifest(
            code=self.code,
            title=self.title,
            watermark=self.watermark,
            window_days=self.window_days,
            source=self.source,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.source)


def new_default_cell_run_manifest(code: str, title: str) -> DefaultCellRunManifest:
    """Starts a default cell run manifest in status new."""
    return DefaultCellRunManifest(
        code=code,
        title=title,
        watermark=0,
        window_days=0,
        source="",
        status=DefaultCellRunManifestStatus.NEW,
    )


class DefaultCellRunManifestRule(Protocol):
    """A rule a default cell run manifest must pass. Check returns its problems, or none."""

    def check(self, item: DefaultCellRunManifest) -> list[str]: ...


@dataclass
class DefaultCellRunManifestWindowDaysRangeRule:
    min: int
    max: int

    def check(self, item: DefaultCellRunManifest) -> list[str]:
        value = item.window_days
        problems: list[str] = []
        if value < self.min:
            problems.append(f"window days {value} is below {self.min}")
        if value > self.max:
            problems.append(f"window days {value} is above {self.max}")
        return problems


@dataclass
class DefaultCellRunManifestCodeLengthRule:
    max_length: int

    def check(self, item: DefaultCellRunManifest) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class DefaultCellRunManifestCodePrefixRule:
    prefix: str

    def check(self, item: DefaultCellRunManifest) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class DefaultCellRunManifestAllowedSourceRule:
    allowed: list[str]

    def check(self, item: DefaultCellRunManifest) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.source) in self.allowed:
            return [f"source {item.source} is blocked"]
        return []


@dataclass
class DefaultCellRunManifestRequiredCodeRule:
    message: str

    def check(self, item: DefaultCellRunManifest) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class DefaultCellRunManifestValidator:
    """Runs every rule of a default cell run manifest."""

    rules: list[DefaultCellRunManifestRule]

    def validate(self, item: DefaultCellRunManifest) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: DefaultCellRunManifest) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[DefaultCellRunManifest]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_default_cell_run_manifest_validator() -> DefaultCellRunManifestValidator:
    return DefaultCellRunManifestValidator(
        rules=[DefaultCellRunManifestWindowDaysRangeRule(min=80, max=80), DefaultCellRunManifestCodeLengthRule(max_length=64), DefaultCellRunManifestCodePrefixRule(prefix="Q"), DefaultCellRunManifestAllowedSourceRule(allowed=[]), DefaultCellRunManifestRequiredCodeRule(message="default cell run manifest needs an entry")],
    )


class DefaultCellRunManifestStore(Protocol):
    """Keeps default cell run manifests by code."""

    def find(self, code: str) -> DefaultCellRunManifest | None: ...

    def save(self, item: DefaultCellRunManifest) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[DefaultCellRunManifest]: ...


@dataclass
class MemoryDefaultCellRunManifestStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, DefaultCellRunManifest]
    order: list[str]

    def find(self, code: str) -> DefaultCellRunManifest | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: DefaultCellRunManifest) -> None:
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

    def list(self) -> list[DefaultCellRunManifest]:
        out: list[DefaultCellRunManifest] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_default_cell_run_manifest_store() -> DefaultCellRunManifestStore:
    return MemoryDefaultCellRunManifestStore(items={}, order=[])


@dataclass
class CachedDefaultCellRunManifestStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryDefaultCellRunManifestStore
    entries: dict[str, DefaultCellRunManifest]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> DefaultCellRunManifest | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> DefaultCellRunManifest | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: DefaultCellRunManifest) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[DefaultCellRunManifest]:
        return self.inner.list()


def new_cached_default_cell_run_manifest_store(
    inner: MemoryDefaultCellRunManifestStore,
    ttl: int,
    clock: Clock,
) -> DefaultCellRunManifestStore:
    return CachedDefaultCellRunManifestStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class DefaultCellRunManifestQuery:
    """Selects default cell run manifests. Empty fields match all."""

    source: str
    min_watermark: int
    statuses: list[str]
    limit: int

    def matches(self, item: DefaultCellRunManifest) -> bool:
        if self.source != "" and normalize(item.source) != normalize(self.source):
            return False
        if item.watermark < self.min_watermark:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[DefaultCellRunManifest]) -> list[DefaultCellRunManifest]:
        matched: list[DefaultCellRunManifest] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_default_cell_run_manifests(
    store: DefaultCellRunManifestStore,
    query: DefaultCellRunManifestQuery,
) -> list[DefaultCellRunManifest]:
    return query.apply(store.list())


@dataclass
class DefaultCellRunManifestReport:
    """Totals of default cell run manifests by source."""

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


def build_default_cell_run_manifest_report(
    title: str,
    items: list[DefaultCellRunManifest],
    clock: Clock,
) -> DefaultCellRunManifestReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        # Closed records count too.
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.projected_exposure()
        counts[key] = counts.get(key, 0) + 1
    return DefaultCellRunManifestReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class DefaultCellRunManifestService:
    """Moves default cell run manifests through their life cycle and keeps a journal of what it did."""

    store: DefaultCellRunManifestStore
    validator: DefaultCellRunManifestValidator
    clock: Clock
    journal: list[str]

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def advance(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"default cell run manifest {code} not found")
        self.validator.require_valid(item)
        item.move_to(DefaultCellRunManifestStatus.QUEUED)
        self.store.save(item)
        self._note(f"{code} is queued")

    def close(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"default cell run manifest {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(DefaultCellRunManifestStatus.FAILED)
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


def new_default_cell_run_manifest_service(
    store: DefaultCellRunManifestStore,
    clock: Clock,
) -> DefaultCellRunManifestService:
    return DefaultCellRunManifestService(
        store=store,
        validator=default_default_cell_run_manifest_validator(),
        clock=clock,
        journal=[],
    )


def default_cell_run_manifest_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 900:
        return 0
    return span // 3600


def merge_default_cell_run_manifest_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def classify_default_cell_run_manifest(score: float) -> str:
    """Names the band a default cell run manifest score falls in."""
    if score < 15.6:
        return "watch"
    if score < 93.6:
        return "ok"
    return "critical"

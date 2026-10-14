"""Primary export targets: the record, its validation rules, stores, views, reports, workflow, policies, and what it
derives from other records.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.notebooks.parameter.agreement.lenient_parameter_request import (
    LenientParameterRequest,
    normalize_lenient_parameter_request_code,
)
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take
from acme_data.kit.numbers import clamp, percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class PrimaryExportTargetStatus(StrEnum):
    """Where a primary export target is in its life cycle."""

    IDLE = "idle"
    WARMING = "warming"
    READY = "ready"
    DRAINING = "draining"
    STOPPED = "stopped"


@dataclass
class PrimaryExportTarget:
    """The record of a primary export target and its current status."""

    code: str
    title: str
    starts_at: int
    watermark: int
    source: str
    name: str
    timezone: str
    tags: list[str]
    bytes_scanned: int
    partition: str
    status: PrimaryExportTargetStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case PrimaryExportTargetStatus.STOPPED:
                return True
        return False

    def can_move_to(self, next_: PrimaryExportTargetStatus) -> bool:
        match self.status:
            case PrimaryExportTargetStatus.IDLE:
                match next_:
                    case PrimaryExportTargetStatus.READY | PrimaryExportTargetStatus.DRAINING:
                        return True
                return False
            case PrimaryExportTargetStatus.WARMING:
                return next_ == PrimaryExportTargetStatus.STOPPED
            case PrimaryExportTargetStatus.READY:
                return next_ == PrimaryExportTargetStatus.DRAINING
            case PrimaryExportTargetStatus.DRAINING:
                match next_:
                    case PrimaryExportTargetStatus.STOPPED:
                        return True
                return False
        return False

    def move_to(self, next_: PrimaryExportTargetStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"primary export target {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.starts_at = int(time.time())

    def label(self) -> str:
        return f"{self.code}: {self.title}"

    def has_tag(self, tag: str) -> bool:
        for candidate in self.tags:
            if normalize(candidate) == normalize(tag):
                return True
        return False

    def projected_volume(self) -> float:
        return round(float(self.bytes_scanned) - float(self.watermark), 2)

    def copy(self) -> PrimaryExportTarget:
        return PrimaryExportTarget(
            code=self.code,
            title=self.title,
            starts_at=self.starts_at,
            watermark=self.watermark,
            source=self.source,
            name=self.name,
            timezone=self.timezone,
            tags=self.tags,
            bytes_scanned=self.bytes_scanned,
            partition=self.partition,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.source)


def new_primary_export_target(code: str, title: str) -> PrimaryExportTarget:
    """Starts a primary export target in status idle."""
    return PrimaryExportTarget(
        code=code,
        title=title,
        starts_at=0,
        watermark=0,
        source="",
        name="",
        timezone="",
        tags=[],
        bytes_scanned=0,
        partition="",
        status=PrimaryExportTargetStatus.IDLE,
    )


class PrimaryExportTargetRule(Protocol):
    """A rule a primary export target must pass. Check returns its problems, or none."""

    def check(self, item: PrimaryExportTarget) -> list[str]: ...


@dataclass
class PrimaryExportTargetAllowedSourceRule:
    allowed: list[str]

    def check(self, item: PrimaryExportTarget) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.source) in self.allowed:
            return [f"source {item.source} is out of range"]
        return []


@dataclass
class PrimaryExportTargetRequiredNameRule:
    message: str

    def check(self, item: PrimaryExportTarget) -> list[str]:
        if item.name.strip() == "":
            return [self.message]
        return []


@dataclass
class PrimaryExportTargetSourceLengthRule:
    max_length: int

    def check(self, item: PrimaryExportTarget) -> list[str]:
        size = len(item.source)
        if size > self.max_length:
            return [f"source is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class PrimaryExportTargetValidator:
    """Runs every rule of a primary export target."""

    rules: list[PrimaryExportTargetRule]

    def validate(self, item: PrimaryExportTarget) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: PrimaryExportTarget) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[PrimaryExportTarget]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_primary_export_target_validator() -> PrimaryExportTargetValidator:
    return PrimaryExportTargetValidator(
        rules=[PrimaryExportTargetAllowedSourceRule(allowed=["weighted"]), PrimaryExportTargetRequiredNameRule(message="primary export target needs this field"), PrimaryExportTargetSourceLengthRule(max_length=120)],
    )


class PrimaryExportTargetStore(Protocol):
    """Keeps primary export targets by code."""

    def find(self, code: str) -> PrimaryExportTarget | None: ...

    def save(self, item: PrimaryExportTarget) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[PrimaryExportTarget]: ...


@dataclass
class MemoryPrimaryExportTargetStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, PrimaryExportTarget]
    order: list[str]

    def find(self, code: str) -> PrimaryExportTarget | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: PrimaryExportTarget) -> None:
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

    def list(self) -> list[PrimaryExportTarget]:
        out: list[PrimaryExportTarget] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_primary_export_target_store() -> PrimaryExportTargetStore:
    return MemoryPrimaryExportTargetStore(items={}, order=[])


@dataclass
class CachedPrimaryExportTargetStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryPrimaryExportTargetStore
    entries: dict[str, PrimaryExportTarget]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> PrimaryExportTarget | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> PrimaryExportTarget | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: PrimaryExportTarget) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[PrimaryExportTarget]:
        return self.inner.list()


def new_cached_primary_export_target_store(
    inner: MemoryPrimaryExportTargetStore,
    ttl: int,
    clock: Clock,
) -> PrimaryExportTargetStore:
    return CachedPrimaryExportTargetStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class PrimaryExportTargetQuery:
    """Selects primary export targets. Empty fields match all."""

    source: str
    min_watermark: int
    statuses: list[str]
    limit: int

    def matches(self, item: PrimaryExportTarget) -> bool:
        if self.source != "" and normalize(item.source) != normalize(self.source):
            return False
        if item.watermark < self.min_watermark:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[PrimaryExportTarget]) -> list[PrimaryExportTarget]:
        matched: list[PrimaryExportTarget] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_primary_export_targets(
    store: PrimaryExportTargetStore,
    query: PrimaryExportTargetQuery,
) -> list[PrimaryExportTarget]:
    return query.apply(store.list())


@dataclass
class PrimaryExportTargetView:
    """How screens and exports show a primary export target."""

    code: str
    title: str
    starts_at: str
    watermark: str
    source_text: str
    name: str
    timezone_text: str
    bytes_scanned: str
    partition: str
    status_label: str


def to_primary_export_target_view(item: PrimaryExportTarget) -> PrimaryExportTargetView:
    return PrimaryExportTargetView(
        code=item.code,
        title=item.title,
        starts_at=str(item.starts_at),
        watermark=str(item.watermark),
        source_text=truncate(item.source, 40),
        name=truncate(item.name, 40),
        timezone_text=item.timezone,
        bytes_scanned=str(item.bytes_scanned),
        partition=truncate(item.partition, 64),
        status_label=f"{item.status}".upper(),
    )


def to_primary_export_target_views(items: list[PrimaryExportTarget]) -> list[PrimaryExportTargetView]:
    views: list[PrimaryExportTargetView] = []
    for item in items:
        views.append(to_primary_export_target_view(item))
    return views


def sum_primary_export_target_view(view: PrimaryExportTargetView) -> float:
    parsed_starts_at = int(view.starts_at)
    parsed_watermark = int(view.watermark)
    parsed_bytes_scanned = int(view.bytes_scanned)
    return float(parsed_starts_at) + float(parsed_watermark) + float(parsed_bytes_scanned)


@dataclass
class PrimaryExportTargetReport:
    """Totals of primary export targets by source."""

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


def build_primary_export_target_report(
    title: str,
    items: list[PrimaryExportTarget],
    clock: Clock,
) -> PrimaryExportTargetReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        # Closed records count too.
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.projected_volume()
        counts[key] = counts.get(key, 0) + 1
    return PrimaryExportTargetReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class PrimaryExportTargetManager:
    """Moves primary export targets through their life cycle and keeps a journal of what it did."""

    store: PrimaryExportTargetStore
    validator: PrimaryExportTargetValidator
    clock: Clock
    journal: list[str]

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def start(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"primary export target {code} not found")
        self.validator.require_valid(item)
        item.move_to(PrimaryExportTargetStatus.WARMING)
        self.store.save(item)
        self._note(f"{code} is warming")

    def retire(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"primary export target {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(PrimaryExportTargetStatus.STOPPED)
        self.store.save(item)
        self._note(f"{code} is stopped: {reason}")

    def scan(self, cutoff: int) -> int:
        changed = 0
        for item in self.store.list():
            if item.is_terminal():
                continue
            if item.starts_at > cutoff:
                continue
            problems = self.validator.validate(item)
            if len(problems) == 0:
                continue
            self._note(f"{item.code} needs attention: {', '.join(problems)}")
            changed += 1
        return changed


def new_primary_export_target_manager(store: PrimaryExportTargetStore, clock: Clock) -> PrimaryExportTargetManager:
    return PrimaryExportTargetManager(
        store=store,
        validator=default_primary_export_target_validator(),
        clock=clock,
        journal=[],
    )


def primary_export_target_bucket(value: float) -> str:
    lower = round_to(value - 2.5, 5.0)
    return f"{lower}-{lower + 5.0}"


def primary_export_target_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 3600:
        return 0
    return span // 60


def primary_export_target_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 10)) * 2.26
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def summarize_lenient_parameter_requests_for_target(items: list[LenientParameterRequest]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.adjusted_total()
    return totals


def derive_primary_export_targets_from_request(items: list[LenientParameterRequest]) -> list[PrimaryExportTarget]:
    out: list[PrimaryExportTarget] = []
    for item in items:
        derived = new_primary_export_target(item.code + "-draft", item.label())
        out.append(derived)
    return out


def derive_primary_export_target(item: PrimaryExportTarget) -> str:
    return normalize_lenient_parameter_request_code(item.code)

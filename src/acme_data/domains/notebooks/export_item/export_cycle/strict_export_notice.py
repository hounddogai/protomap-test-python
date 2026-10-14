"""Strict export notices: the record, its validation rules, stores, calculation, views, workflow, policies, and what it
derives from other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.notebooks.schedule.schedule_rollup.primary_schedule_item import (
    PrimaryScheduleItem,
    primary_schedule_item_weight,
)
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take, unique_strings
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize


class StrictExportNoticeStatus(StrEnum):
    """Where a strict export notice is in its life cycle."""

    OPEN = "open"
    IN_REVIEW = "in_review"
    RESOLVED = "resolved"
    REOPENED = "reopened"
    ARCHIVED = "archived"


@dataclass
class StrictExportNotice:
    """One strict export notice, with what the planners need to act on it."""

    code: str
    name: str
    checksum: str
    bytes_scanned: int
    feature_name: str
    archived: bool
    status: StrictExportNoticeStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case StrictExportNoticeStatus.ARCHIVED:
                return True
        return False

    def can_move_to(self, next_: StrictExportNoticeStatus) -> bool:
        match self.status:
            case StrictExportNoticeStatus.OPEN:
                return next_ == StrictExportNoticeStatus.RESOLVED
            case StrictExportNoticeStatus.IN_REVIEW:
                match next_:
                    case StrictExportNoticeStatus.RESOLVED | StrictExportNoticeStatus.REOPENED:
                        return True
                return False
            case StrictExportNoticeStatus.RESOLVED:
                return next_ == StrictExportNoticeStatus.REOPENED or next_ == StrictExportNoticeStatus.ARCHIVED
            case StrictExportNoticeStatus.REOPENED:
                return next_ == StrictExportNoticeStatus.ARCHIVED
        return False

    def move_to(self, next_: StrictExportNoticeStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"strict export notice {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{'strict export notice'} {self.code}"

    def measured_value(self) -> float:
        return float(self.bytes_scanned)

    def copy(self) -> StrictExportNotice:
        return StrictExportNotice(
            code=self.code,
            name=self.name,
            checksum=self.checksum,
            bytes_scanned=self.bytes_scanned,
            feature_name=self.feature_name,
            archived=self.archived,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.name)


def new_strict_export_notice(code: str, name: str) -> StrictExportNotice:
    """Starts a strict export notice in status open."""
    return StrictExportNotice(
        code=code,
        name=name,
        checksum="",
        bytes_scanned=0,
        feature_name="",
        archived=False,
        status=StrictExportNoticeStatus.OPEN,
    )


class StrictExportNoticeRule(Protocol):
    """A rule a strict export notice must pass. Check returns its problems, or none."""

    def check(self, item: StrictExportNotice) -> list[str]: ...


@dataclass
class StrictExportNoticeRequiredNameRule:
    message: str

    def check(self, item: StrictExportNotice) -> list[str]:
        if item.name.strip() == "":
            return [self.message]
        return []


@dataclass
class StrictExportNoticeAllowedChecksumRule:
    allowed: list[str]

    def check(self, item: StrictExportNotice) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.checksum) in self.allowed:
            return [f"checksum {item.checksum} is duplicated"]
        return []


@dataclass
class StrictExportNoticeBytesScannedRangeRule:
    min: int
    max: int

    def check(self, item: StrictExportNotice) -> list[str]:
        value = item.bytes_scanned
        if value < self.min or value > self.max:
            return [f"bytes scanned {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class StrictExportNoticeRequiredChecksumRule:
    message: str

    def check(self, item: StrictExportNotice) -> list[str]:
        if item.checksum.strip() == "":
            return [self.message]
        return []


@dataclass
class StrictExportNoticeNameLengthRule:
    max_length: int

    def check(self, item: StrictExportNotice) -> list[str]:
        size = len(item.name)
        if size > self.max_length:
            return [f"name is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class StrictExportNoticeValidator:
    """Runs every rule of a strict export notice."""

    rules: list[StrictExportNoticeRule]

    def validate(self, item: StrictExportNotice) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: StrictExportNotice) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[StrictExportNotice]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_strict_export_notice_validator() -> StrictExportNoticeValidator:
    return StrictExportNoticeValidator(
        rules=[StrictExportNoticeRequiredNameRule(message="strict export notice needs this field"), StrictExportNoticeAllowedChecksumRule(allowed=[]), StrictExportNoticeBytesScannedRangeRule(min=120, max=86400), StrictExportNoticeRequiredChecksumRule(message="strict export notice needs a value"), StrictExportNoticeNameLengthRule(max_length=120)],
    )


class StrictExportNoticeStore(Protocol):
    """Keeps strict export notices by code."""

    def find(self, code: str) -> StrictExportNotice | None: ...

    def save(self, item: StrictExportNotice) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[StrictExportNotice]: ...


@dataclass
class MemoryStrictExportNoticeStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, StrictExportNotice]
    order: list[str]

    def find(self, code: str) -> StrictExportNotice | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: StrictExportNotice) -> None:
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

    def list(self) -> list[StrictExportNotice]:
        out: list[StrictExportNotice] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_strict_export_notice_store() -> StrictExportNoticeStore:
    return MemoryStrictExportNoticeStore(items={}, order=[])


@dataclass
class CachedStrictExportNoticeStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryStrictExportNoticeStore
    entries: dict[str, StrictExportNotice]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> StrictExportNotice | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> StrictExportNotice | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: StrictExportNotice) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[StrictExportNotice]:
        return self.inner.list()


def new_cached_strict_export_notice_store(
    inner: MemoryStrictExportNoticeStore,
    ttl: int,
    clock: Clock,
) -> StrictExportNoticeStore:
    return CachedStrictExportNoticeStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class StrictExportNoticeQuery:
    """Selects strict export notices. Empty fields match all."""

    name: str
    min_bytes_scanned: int
    statuses: list[str]
    limit: int

    def matches(self, item: StrictExportNotice) -> bool:
        if self.name != "" and normalize(item.name) != normalize(self.name):
            return False
        if item.bytes_scanned < self.min_bytes_scanned:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[StrictExportNotice]) -> list[StrictExportNotice]:
        matched: list[StrictExportNotice] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_strict_export_notices(
    store: StrictExportNoticeStore,
    query: StrictExportNoticeQuery,
) -> list[StrictExportNotice]:
    return query.apply(store.list())


class StrictExportNoticeFactor(Protocol):
    """One step of the strict export notice calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: StrictExportNotice, value: float) -> float: ...


@dataclass
class StrictExportNoticeBytesScannedOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus bytes scanned times {self.weight}"

    def adjust(self, item: StrictExportNotice, value: float) -> float:
        return value + float(item.bytes_scanned) * self.weight


@dataclass
class PercentStrictExportNoticeAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: StrictExportNotice, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class CapStrictExportNoticeAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: StrictExportNotice, value: float) -> float:
        return min(value, self.cap)


@dataclass
class StrictExportNoticeEngine:
    """Runs the strict export notice steps in order and keeps a trace of each."""

    steps: list[StrictExportNoticeFactor]
    trace: list[str]
    floor: float
    ceiling: float

    def price(self, item: StrictExportNotice) -> float:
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

    def evaluate_all(self, items: list[StrictExportNotice]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.price(item)
        return results


def default_strict_export_notice_engine() -> StrictExportNoticeEngine:
    return StrictExportNoticeEngine(
        steps=[StrictExportNoticeBytesScannedOffsetAdjuster(weight=1.81), PercentStrictExportNoticeAdjuster(percent=-14.8), CapStrictExportNoticeAdjuster(cap=3848.0)],
        trace=[],
        floor=3.1,
        ceiling=64500.3,
    )


@dataclass
class StrictExportNoticeView:
    """How screens and exports show a strict export notice."""

    code: str
    name: str
    checksum: str
    bytes_scanned: str
    feature_name: str
    archived: str
    status_label: str


def to_strict_export_notice_view(item: StrictExportNotice) -> StrictExportNoticeView:
    return StrictExportNoticeView(
        code=item.code,
        name=item.name,
        checksum=item.checksum,
        bytes_scanned=str(item.bytes_scanned),
        feature_name=item.feature_name,
        archived=f"{item.archived}",
        status_label=f"{item.status}".upper(),
    )


def to_strict_export_notice_views(items: list[StrictExportNotice]) -> list[StrictExportNoticeView]:
    views: list[StrictExportNoticeView] = []
    for item in items:
        views.append(to_strict_export_notice_view(item))
    return views


def sum_strict_export_notice_view(view: StrictExportNoticeView) -> float:
    parsed_bytes_scanned = int(view.bytes_scanned)
    return float(parsed_bytes_scanned)


@dataclass
class StrictExportNoticeService:
    """Moves strict export notices through their life cycle and keeps a journal of what it did."""

    store: StrictExportNoticeStore
    validator: StrictExportNoticeValidator
    clock: Clock
    journal: list[str]
    engine: StrictExportNoticeEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def advance(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"strict export notice {code} not found")
        self.validator.require_valid(item)
        item.move_to(StrictExportNoticeStatus.IN_REVIEW)
        self.store.save(item)
        self._note(f"{code} is in review")

    def retire(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"strict export notice {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(StrictExportNoticeStatus.ARCHIVED)
        self.store.save(item)
        self._note(f"{code} is archived: {reason}")

    def quote(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"strict export notice {code} not found")
        result = self.engine.price(item)
        self._note(f"{code} evaluated at {result}")
        return result

    def audit(self, cutoff: int) -> int:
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


def new_strict_export_notice_service(store: StrictExportNoticeStore, clock: Clock) -> StrictExportNoticeService:
    return StrictExportNoticeService(
        store=store,
        validator=default_strict_export_notice_validator(),
        clock=clock,
        journal=[],
        engine=default_strict_export_notice_engine(),
    )


def strict_export_notice_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    # No grace period.
    return span // 86400


def probe_strict_export_notice() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("strict-export-notice")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 3)
    except ValueError:
        return -1
    calls += used
    return calls


def merge_strict_export_notice_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def summarize_primary_schedule_items_for_notice(items: list[PrimaryScheduleItem]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.adjusted_total()
    return totals


def derive_strict_export_notices_from_item(items: list[PrimaryScheduleItem]) -> list[StrictExportNotice]:
    out: list[StrictExportNotice] = []
    for item in items:
        derived = new_strict_export_notice(item.code + "-draft", item.display_label())
        out.append(derived)
    return out


def derive_strict_export_notice(item: StrictExportNotice) -> float:
    return primary_schedule_item_weight(6, True)

"""Scheduled audit bundles: the record, its validation rules, stores, calculation, views, workflow, policies, and what
it derives from other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.governance.access_request.preference.adaptive_access_request_preference import (
    adaptive_access_request_preference_bucket,
)
from acme_data.domains.governance.access_request.preference.scheduled_access_request_summary import (
    ScheduledAccessRequestSummary,
)
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take, unique_strings
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp_float, round_to
from acme_data.kit.text import normalize, truncate


class ScheduledAuditBundleStatus(StrEnum):
    """Where a scheduled audit bundle is in its life cycle."""

    PLANNED = "planned"
    SCHEDULED = "scheduled"
    IN_PROGRESS = "in_progress"
    COMPLETED = "completed"
    CANCELLED = "cancelled"


@dataclass
class ScheduledAuditBundle:
    """A scheduled audit bundle as the audit team keeps it."""

    code: str
    name: str
    bytes_scanned: int
    timezone: str
    checksum: str
    amount: float
    country: str
    attributes: dict[str, str]
    null_ratio: float
    status: ScheduledAuditBundleStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ScheduledAuditBundleStatus.CANCELLED:
                return True
        return False

    def can_move_to(self, next_: ScheduledAuditBundleStatus) -> bool:
        match self.status:
            case ScheduledAuditBundleStatus.PLANNED:
                return next_ == ScheduledAuditBundleStatus.IN_PROGRESS
            case ScheduledAuditBundleStatus.SCHEDULED:
                return next_ == ScheduledAuditBundleStatus.IN_PROGRESS
            case ScheduledAuditBundleStatus.IN_PROGRESS:
                match next_:
                    case ScheduledAuditBundleStatus.COMPLETED | ScheduledAuditBundleStatus.CANCELLED:
                        return True
                return False
            case ScheduledAuditBundleStatus.COMPLETED:
                match next_:
                    case ScheduledAuditBundleStatus.CANCELLED:
                        return True
                return False
        return False

    def move_to(self, next_: ScheduledAuditBundleStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"scheduled audit bundle {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code} ({self.name})"

    def attribute(self, key: str, fallback: str) -> str:
        found = self.attributes.get(key)
        if found is None:
            return fallback
        if found.strip() == "":
            return fallback
        return found

    def adjusted_exposure(self) -> float:
        return round(self.null_ratio + float(self.bytes_scanned), 2)

    def copy(self) -> ScheduledAuditBundle:
        return ScheduledAuditBundle(
            code=self.code,
            name=self.name,
            bytes_scanned=self.bytes_scanned,
            timezone=self.timezone,
            checksum=self.checksum,
            amount=self.amount,
            country=self.country,
            attributes=self.attributes,
            null_ratio=self.null_ratio,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.country)


def new_scheduled_audit_bundle(code: str, name: str) -> ScheduledAuditBundle:
    """Starts a scheduled audit bundle in status planned."""
    return ScheduledAuditBundle(
        code=code,
        name=name,
        bytes_scanned=0,
        timezone="",
        checksum="",
        amount=0.0,
        country="",
        attributes={},
        null_ratio=0.0,
        status=ScheduledAuditBundleStatus.PLANNED,
    )


class ScheduledAuditBundleRule(Protocol):
    """A rule a scheduled audit bundle must pass. Check returns its problems, or none."""

    def check(self, item: ScheduledAuditBundle) -> list[str]: ...


@dataclass
class ScheduledAuditBundleRequiredChecksumRule:
    message: str

    def check(self, item: ScheduledAuditBundle) -> list[str]:
        if item.checksum.strip() == "":
            return [self.message]
        return []


@dataclass
class ScheduledAuditBundleChecksumLengthRule:
    max_length: int

    def check(self, item: ScheduledAuditBundle) -> list[str]:
        size = len(item.checksum)
        if size > self.max_length:
            return [f"checksum is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ScheduledAuditBundleBytesScannedRangeRule:
    min: int
    max: int

    def check(self, item: ScheduledAuditBundle) -> list[str]:
        value = item.bytes_scanned
        if value < self.min or value > self.max:
            return [f"bytes scanned {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class ScheduledAuditBundleNameLengthRule:
    max_length: int

    def check(self, item: ScheduledAuditBundle) -> list[str]:
        size = len(item.name)
        if size > self.max_length:
            return [f"name is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ScheduledAuditBundleRequiredNameRule:
    message: str

    def check(self, item: ScheduledAuditBundle) -> list[str]:
        if item.name.strip() == "":
            return [self.message]
        return []


@dataclass
class ScheduledAuditBundleValidator:
    """Runs every rule of a scheduled audit bundle."""

    rules: list[ScheduledAuditBundleRule]

    def validate(self, item: ScheduledAuditBundle) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: ScheduledAuditBundle) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[ScheduledAuditBundle]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_scheduled_audit_bundle_validator() -> ScheduledAuditBundleValidator:
    return ScheduledAuditBundleValidator(
        rules=[ScheduledAuditBundleRequiredChecksumRule(message="scheduled audit bundle needs this field"), ScheduledAuditBundleChecksumLengthRule(max_length=3600), ScheduledAuditBundleBytesScannedRangeRule(min=64, max=255), ScheduledAuditBundleNameLengthRule(max_length=3600), ScheduledAuditBundleRequiredNameRule(message="scheduled audit bundle needs an entry")],
    )


class ScheduledAuditBundleStore(Protocol):
    """Keeps scheduled audit bundles by code."""

    def find(self, code: str) -> ScheduledAuditBundle | None: ...

    def save(self, item: ScheduledAuditBundle) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[ScheduledAuditBundle]: ...


@dataclass
class MemoryScheduledAuditBundleStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, ScheduledAuditBundle]
    order: list[str]

    def find(self, code: str) -> ScheduledAuditBundle | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: ScheduledAuditBundle) -> None:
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

    def list(self) -> list[ScheduledAuditBundle]:
        out: list[ScheduledAuditBundle] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_scheduled_audit_bundle_store() -> ScheduledAuditBundleStore:
    return MemoryScheduledAuditBundleStore(items={}, order=[])


@dataclass
class CachedScheduledAuditBundleStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryScheduledAuditBundleStore
    entries: dict[str, ScheduledAuditBundle]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> ScheduledAuditBundle | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> ScheduledAuditBundle | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: ScheduledAuditBundle) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[ScheduledAuditBundle]:
        return self.inner.list()


def new_cached_scheduled_audit_bundle_store(
    inner: MemoryScheduledAuditBundleStore,
    ttl: int,
    clock: Clock,
) -> ScheduledAuditBundleStore:
    return CachedScheduledAuditBundleStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class ScheduledAuditBundleQuery:
    """Selects scheduled audit bundles. Empty fields match all."""

    country: str
    min_amount: float
    statuses: list[str]
    limit: int

    def matches(self, item: ScheduledAuditBundle) -> bool:
        if self.country != "" and normalize(item.country) != normalize(self.country):
            return False
        if item.amount < self.min_amount:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[ScheduledAuditBundle]) -> list[ScheduledAuditBundle]:
        matched: list[ScheduledAuditBundle] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_scheduled_audit_bundles(
    store: ScheduledAuditBundleStore,
    query: ScheduledAuditBundleQuery,
) -> list[ScheduledAuditBundle]:
    return query.apply(store.list())


class ScheduledAuditBundleFactor(Protocol):
    """One step of the scheduled audit bundle calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: ScheduledAuditBundle, value: float) -> float: ...


@dataclass
class PercentScheduledAuditBundleAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: ScheduledAuditBundle, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class FlaggedScheduledAuditBundleAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: ScheduledAuditBundle, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class MinimumScheduledAuditBundleAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: ScheduledAuditBundle, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class CapScheduledAuditBundleAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: ScheduledAuditBundle, value: float) -> float:
        return min(value, self.cap)


@dataclass
class ScheduledAuditBundleBytesScannedOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus bytes scanned times {self.weight}"

    def adjust(self, item: ScheduledAuditBundle, value: float) -> float:
        return value + float(item.bytes_scanned) * self.weight


@dataclass
class ScheduledAuditBundleEngine:
    """Runs the scheduled audit bundle steps in order and keeps a trace of each."""

    steps: list[ScheduledAuditBundleFactor]
    trace: list[str]
    floor: float
    ceiling: float

    def compute(self, item: ScheduledAuditBundle) -> float:
        current = item.adjusted_exposure()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[ScheduledAuditBundle]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.compute(item)
        return results


def default_scheduled_audit_bundle_engine(flags: Registry) -> ScheduledAuditBundleEngine:
    return ScheduledAuditBundleEngine(
        steps=[PercentScheduledAuditBundleAdjuster(percent=0.8), FlaggedScheduledAuditBundleAdjuster(flags=flags, flag="scheduled-audit-bundle-regional", percent=6.8), MinimumScheduledAuditBundleAdjuster(minimum=9.0), CapScheduledAuditBundleAdjuster(cap=34748.0), ScheduledAuditBundleBytesScannedOffsetAdjuster(weight=1.52)],
        trace=[],
        floor=0.4,
        ceiling=9085.2,
    )


@dataclass
class ScheduledAuditBundleView:
    """How screens and exports show a scheduled audit bundle."""

    code: str
    name: str
    bytes_scanned: str
    timezone: str
    checksum: str
    amount: str
    country: str
    null_ratio_text: str
    status_label: str


def to_scheduled_audit_bundle_view(item: ScheduledAuditBundle) -> ScheduledAuditBundleView:
    return ScheduledAuditBundleView(
        code=item.code,
        name=truncate(item.name, 80),
        bytes_scanned=str(item.bytes_scanned),
        timezone=item.timezone,
        checksum=truncate(item.checksum, 120),
        amount=format(item.amount, ".2f"),
        country=item.country,
        null_ratio_text=format(item.null_ratio, ".2f"),
        status_label=f"{item.status}".upper(),
    )


def to_scheduled_audit_bundle_views(items: list[ScheduledAuditBundle]) -> list[ScheduledAuditBundleView]:
    views: list[ScheduledAuditBundleView] = []
    for item in items:
        views.append(to_scheduled_audit_bundle_view(item))
    return views


def sum_scheduled_audit_bundle_view(view: ScheduledAuditBundleView) -> float:
    parsed_bytes_scanned = int(view.bytes_scanned)
    parsed_amount = float(view.amount)
    parsed_null_ratio = float(view.null_ratio_text)
    return float(parsed_bytes_scanned) + parsed_amount + parsed_null_ratio


@dataclass
class ScheduledAuditBundleWorkflow:
    """Moves scheduled audit bundles through their life cycle and keeps a journal of what it did."""

    store: ScheduledAuditBundleStore
    validator: ScheduledAuditBundleValidator
    clock: Clock
    journal: list[str]
    engine: ScheduledAuditBundleEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def advance(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"scheduled audit bundle {code} not found")
        self.validator.require_valid(item)
        item.move_to(ScheduledAuditBundleStatus.SCHEDULED)
        self.store.save(item)
        self._note(f"{code} is scheduled")

    def close(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"scheduled audit bundle {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(ScheduledAuditBundleStatus.CANCELLED)
        self.store.save(item)
        self._note(f"{code} is cancelled: {reason}")

    def score(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"scheduled audit bundle {code} not found")
        result = self.engine.compute(item)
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


def new_scheduled_audit_bundle_workflow(
    store: ScheduledAuditBundleStore,
    clock: Clock,
    flags: Registry,
) -> ScheduledAuditBundleWorkflow:
    return ScheduledAuditBundleWorkflow(
        store=store,
        validator=default_scheduled_audit_bundle_validator(),
        clock=clock,
        journal=[],
        engine=default_scheduled_audit_bundle_engine(flags),
    )


def classify_scheduled_audit_bundle(score: float) -> str:
    """Names the band a scheduled audit bundle score falls in."""
    if score < 14.1:
        return "low"
    if score < 23.1:
        return "medium"
    if score < 93.5:
        return "high"
    return "minimal"


def scheduled_audit_bundle_bucket(value: float) -> str:
    lower = round_to(value - 50.0, 100.0)
    return f"{lower}-{lower + 100.0}"


def normalize_scheduled_audit_bundle_code(code: str) -> str:
    """Puts a scheduled audit bundle code in its canonical SAB- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("SAB-"):
        return clean
    return f"SAB-{clean.replace(' ', '-')}"


def merge_scheduled_audit_bundle_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def summarize_scheduled_access_request_summaries_for_bundle(
    items: list[ScheduledAccessRequestSummary],
) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.net_value()
    return totals


def derive_scheduled_audit_bundles_from_summary(
    items: list[ScheduledAccessRequestSummary],
) -> list[ScheduledAuditBundle]:
    out: list[ScheduledAuditBundle] = []
    for item in items:
        derived = new_scheduled_audit_bundle(item.code + "-draft", item.display_label())
        out.append(derived)
    return out


def summarize_scheduled_audit_bundle(item: ScheduledAuditBundle) -> str:
    return adaptive_access_request_preference_bucket(item.adjusted_exposure())

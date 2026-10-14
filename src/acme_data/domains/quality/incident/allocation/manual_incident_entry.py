"""Manual incident entries: the record, its validation rules, stores, calculation, views, policies, and what it derives
from other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.quality.expectation.expectation_summary.fallback_expectation_template import (
    classify_fallback_expectation_template,
)
from acme_data.domains.quality.expectation.expectation_summary.tiered_expectation_rollup import (
    TieredExpectationRollup,
)
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize


class ManualIncidentEntryStatus(StrEnum):
    """Where a manual incident entry is in its life cycle."""

    DRAFT = "draft"
    PENDING = "pending"
    ACTIVE = "active"
    SUSPENDED = "suspended"
    CLOSED = "closed"


@dataclass
class ManualIncidentEntry:
    """One manual incident entry, with what the planners need to act on it."""

    code: str
    title: str
    attempts: int
    discount: float
    schema_version: int
    window_days: int
    bytes_scanned: int
    null_ratio: float
    margin: float
    limit: int
    status: ManualIncidentEntryStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ManualIncidentEntryStatus.CLOSED:
                return True
        return False

    def can_move_to(self, next_: ManualIncidentEntryStatus) -> bool:
        match self.status:
            case ManualIncidentEntryStatus.DRAFT:
                match next_:
                    case ManualIncidentEntryStatus.ACTIVE:
                        return True
                return False
            case ManualIncidentEntryStatus.PENDING:
                return next_ == ManualIncidentEntryStatus.CLOSED
            case ManualIncidentEntryStatus.ACTIVE:
                return next_ == ManualIncidentEntryStatus.SUSPENDED or next_ == ManualIncidentEntryStatus.CLOSED
            case ManualIncidentEntryStatus.SUSPENDED:
                return next_ == ManualIncidentEntryStatus.CLOSED
        return False

    def move_to(self, next_: ManualIncidentEntryStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"manual incident entry {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.schema_version += 1

    def label(self) -> str:
        return f"{self.code} [{self.title}]"

    def weighted_value(self) -> float:
        return round(self.null_ratio * float(self.schema_version), 2)

    def copy(self) -> ManualIncidentEntry:
        return ManualIncidentEntry(
            code=self.code,
            title=self.title,
            attempts=self.attempts,
            discount=self.discount,
            schema_version=self.schema_version,
            window_days=self.window_days,
            bytes_scanned=self.bytes_scanned,
            null_ratio=self.null_ratio,
            margin=self.margin,
            limit=self.limit,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.title)


def new_manual_incident_entry(code: str, title: str) -> ManualIncidentEntry:
    """Starts a manual incident entry in status draft."""
    return ManualIncidentEntry(
        code=code,
        title=title,
        attempts=0,
        discount=0.0,
        schema_version=0,
        window_days=0,
        bytes_scanned=0,
        null_ratio=0.0,
        margin=0.0,
        limit=0,
        status=ManualIncidentEntryStatus.DRAFT,
    )


class ManualIncidentEntryRule(Protocol):
    """A rule a manual incident entry must pass. Check returns its problems, or none."""

    def check(self, item: ManualIncidentEntry) -> list[str]: ...


@dataclass
class ManualIncidentEntryAttemptsRangeRule:
    min: int
    max: int

    def check(self, item: ManualIncidentEntry) -> list[str]:
        value = item.attempts
        problems: list[str] = []
        if value < self.min:
            problems.append(f"attempts {value} is below {self.min}")
        if value > self.max:
            problems.append(f"attempts {value} is above {self.max}")
        return problems


@dataclass
class ManualIncidentEntryRequiredTitleRule:
    message: str

    def check(self, item: ManualIncidentEntry) -> list[str]:
        if item.title.strip() == "":
            return [self.message]
        return []


@dataclass
class ManualIncidentEntryCodePrefixRule:
    prefix: str

    def check(self, item: ManualIncidentEntry) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class ManualIncidentEntryCodeLengthRule:
    max_length: int

    def check(self, item: ManualIncidentEntry) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ManualIncidentEntryTitleLengthRule:
    max_length: int

    def check(self, item: ManualIncidentEntry) -> list[str]:
        size = len(item.title)
        if size > self.max_length:
            return [f"title is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ManualIncidentEntryValidator:
    """Runs every rule of a manual incident entry."""

    rules: list[ManualIncidentEntryRule]

    def validate(self, item: ManualIncidentEntry) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: ManualIncidentEntry) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[ManualIncidentEntry]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_manual_incident_entry_validator() -> ManualIncidentEntryValidator:
    return ManualIncidentEntryValidator(
        rules=[ManualIncidentEntryAttemptsRangeRule(min=16, max=1000), ManualIncidentEntryRequiredTitleRule(message="manual incident entry needs a value"), ManualIncidentEntryCodePrefixRule(prefix="Q"), ManualIncidentEntryCodeLengthRule(max_length=3600), ManualIncidentEntryTitleLengthRule(max_length=86400)],
    )


class ManualIncidentEntryStore(Protocol):
    """Keeps manual incident entries by code."""

    def find(self, code: str) -> ManualIncidentEntry | None: ...

    def save(self, item: ManualIncidentEntry) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[ManualIncidentEntry]: ...


@dataclass
class MemoryManualIncidentEntryStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, ManualIncidentEntry]
    order: list[str]

    def find(self, code: str) -> ManualIncidentEntry | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: ManualIncidentEntry) -> None:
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

    def list(self) -> list[ManualIncidentEntry]:
        out: list[ManualIncidentEntry] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_manual_incident_entry_store() -> ManualIncidentEntryStore:
    return MemoryManualIncidentEntryStore(items={}, order=[])


@dataclass
class CachedManualIncidentEntryStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryManualIncidentEntryStore
    entries: dict[str, ManualIncidentEntry]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> ManualIncidentEntry | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> ManualIncidentEntry | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: ManualIncidentEntry) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[ManualIncidentEntry]:
        return self.inner.list()


def new_cached_manual_incident_entry_store(
    inner: MemoryManualIncidentEntryStore,
    ttl: int,
    clock: Clock,
) -> ManualIncidentEntryStore:
    return CachedManualIncidentEntryStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class ManualIncidentEntryQuery:
    """Selects manual incident entries. Empty fields match all."""

    title: str
    min_limit: int
    statuses: list[str]
    limit: int

    def matches(self, item: ManualIncidentEntry) -> bool:
        if self.title != "" and normalize(item.title) != normalize(self.title):
            return False
        if item.limit < self.min_limit:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[ManualIncidentEntry]) -> list[ManualIncidentEntry]:
        matched: list[ManualIncidentEntry] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_manual_incident_entries(
    store: ManualIncidentEntryStore,
    query: ManualIncidentEntryQuery,
) -> list[ManualIncidentEntry]:
    return query.apply(store.list())


class ManualIncidentEntryModifier(Protocol):
    """One step of the manual incident entry calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: ManualIncidentEntry, value: float) -> float: ...


@dataclass
class TitleManualIncidentEntryAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by title"

    def adjust(self, item: ManualIncidentEntry, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class MinimumManualIncidentEntryAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: ManualIncidentEntry, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class RoundingManualIncidentEntryAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: ManualIncidentEntry, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class FlaggedManualIncidentEntryAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: ManualIncidentEntry, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class ManualIncidentEntryEngine:
    """Runs the manual incident entry steps in order and keeps a trace of each."""

    steps: list[ManualIncidentEntryModifier]
    trace: list[str]
    floor: float
    ceiling: float

    def price(self, item: ManualIncidentEntry) -> float:
        current = item.weighted_value()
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

    def evaluate_all(self, items: list[ManualIncidentEntry]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.price(item)
        return results


def default_manual_incident_entry_engine(flags: Registry) -> ManualIncidentEntryEngine:
    return ManualIncidentEntryEngine(
        steps=[TitleManualIncidentEntryAdjuster(factors={"west": 0.81, "east": 1.15}), MinimumManualIncidentEntryAdjuster(minimum=7.2), RoundingManualIncidentEntryAdjuster(step=0.25), FlaggedManualIncidentEntryAdjuster(flags=flags, flag="manual-incident-entry-capped", percent=-0.2)],
        trace=[],
        floor=3.3,
        ceiling=9870.5,
    )


@dataclass
class ManualIncidentEntryView:
    """How screens and exports show a manual incident entry."""

    code_text: str
    title: str
    attempts: str
    discount: str
    schema_version: str
    window_days: str
    bytes_scanned: str
    null_ratio: str
    margin: str
    limit: str
    status_label: str


def to_manual_incident_entry_view(item: ManualIncidentEntry) -> ManualIncidentEntryView:
    return ManualIncidentEntryView(
        code_text=item.code,
        title=item.title,
        attempts=str(item.attempts),
        discount=format(item.discount, ".2f"),
        schema_version=str(item.schema_version),
        window_days=str(item.window_days),
        bytes_scanned=str(item.bytes_scanned),
        null_ratio=format(item.null_ratio, ".2f"),
        margin=format(item.margin, ".2f"),
        limit=str(item.limit),
        status_label=f"{item.status}".upper(),
    )


def to_manual_incident_entry_views(items: list[ManualIncidentEntry]) -> list[ManualIncidentEntryView]:
    views: list[ManualIncidentEntryView] = []
    for item in items:
        views.append(to_manual_incident_entry_view(item))
    return views


def sum_manual_incident_entry_view(view: ManualIncidentEntryView) -> float:
    parsed_attempts = int(view.attempts)
    parsed_discount = float(view.discount)
    parsed_schema_version = int(view.schema_version)
    return float(parsed_attempts) + parsed_discount + float(parsed_schema_version)


def normalize_manual_incident_entry_code(code: str) -> str:
    """Puts a manual incident entry code in its canonical MIE- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("MIE-"):
        return clean
    return f"MIE-{clean.replace(' ', '-')}"


def probe_manual_incident_entry() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("manual-incident-entry")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 4)
    except ValueError:
        return -1
    calls += used
    return calls


def manual_incident_entry_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 78489.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 78489.0:
            break
        spent += amount
        accepted += 1
    return accepted


def classify_manual_incident_entry(score: float) -> str:
    """Names the band a manual incident entry score falls in."""
    if score < 14.8:
        return "ok"
    if score < 18.4:
        return "elevated"
    if score < 26.7:
        return "high"
    if score < 76.3:
        return "minimal"
    return "medium"


def summarize_tiered_expectation_rollups_for_entry(items: list[TieredExpectationRollup]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.net_value()
    return totals


def derive_manual_incident_entries_from_rollup(items: list[TieredExpectationRollup]) -> list[ManualIncidentEntry]:
    out: list[ManualIncidentEntry] = []
    for item in items:
        derived = new_manual_incident_entry(item.code + "-copy", item.display_label())
        out.append(derived)
    return out


def summarize_manual_incident_entry(item: ManualIncidentEntry) -> str:
    return classify_fallback_expectation_template(item.weighted_value())

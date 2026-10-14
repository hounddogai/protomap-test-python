"""Lenient cache entry agreements: the record, its validation rules, stores, calculation, views, policies, and what it
derives from other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.semantic.cache_entry.entry_quota.cache_entry_ledger import normalize_cache_entry_ledger_code
from acme_data.domains.semantic.cache_entry.entry_quota.strict_cache_entry_checkpoint import (
    StrictCacheEntryCheckpoint,
)
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take, unique_strings
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import round_to
from acme_data.kit.text import normalize, truncate


class LenientCacheEntryAgreementStatus(StrEnum):
    """Where a lenient cache entry agreement is in its life cycle."""

    NEW = "new"
    QUEUED = "queued"
    RUNNING = "running"
    DONE = "done"
    FAILED = "failed"


@dataclass
class LenientCacheEntryAgreement:
    """The record of a lenient cache entry agreement and its current status."""

    code: str
    title: str
    schema_version: int
    label: str
    archived: bool
    status: LenientCacheEntryAgreementStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case LenientCacheEntryAgreementStatus.FAILED:
                return True
        return False

    def can_move_to(self, next_: LenientCacheEntryAgreementStatus) -> bool:
        match self.status:
            case LenientCacheEntryAgreementStatus.NEW:
                return next_ == LenientCacheEntryAgreementStatus.QUEUED or next_ == LenientCacheEntryAgreementStatus.DONE
            case LenientCacheEntryAgreementStatus.QUEUED:
                return next_ == LenientCacheEntryAgreementStatus.RUNNING or next_ == LenientCacheEntryAgreementStatus.DONE
            case LenientCacheEntryAgreementStatus.RUNNING:
                match next_:
                    case LenientCacheEntryAgreementStatus.DONE | LenientCacheEntryAgreementStatus.FAILED:
                        return True
                return False
            case LenientCacheEntryAgreementStatus.DONE:
                match next_:
                    case LenientCacheEntryAgreementStatus.FAILED:
                        return True
                return False
        return False

    def move_to(self, next_: LenientCacheEntryAgreementStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"lenient cache entry agreement {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.schema_version += 1

    def display_label(self) -> str:
        return f"{self.code} [{self.title}]"

    def measured_value(self) -> float:
        return float(self.schema_version)

    def copy(self) -> LenientCacheEntryAgreement:
        return LenientCacheEntryAgreement(
            code=self.code,
            title=self.title,
            schema_version=self.schema_version,
            label=self.label,
            archived=self.archived,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.title)


def new_lenient_cache_entry_agreement(code: str, title: str) -> LenientCacheEntryAgreement:
    """Starts a lenient cache entry agreement in status new."""
    return LenientCacheEntryAgreement(
        code=code,
        title=title,
        schema_version=0,
        label="",
        archived=False,
        status=LenientCacheEntryAgreementStatus.NEW,
    )


class LenientCacheEntryAgreementRule(Protocol):
    """A rule a lenient cache entry agreement must pass. Check returns its problems, or none."""

    def check(self, item: LenientCacheEntryAgreement) -> list[str]: ...


@dataclass
class LenientCacheEntryAgreementLabelLengthRule:
    max_length: int

    def check(self, item: LenientCacheEntryAgreement) -> list[str]:
        size = len(item.label)
        if size > self.max_length:
            return [f"label is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class LenientCacheEntryAgreementRequiredTitleRule:
    message: str

    def check(self, item: LenientCacheEntryAgreement) -> list[str]:
        if item.title.strip() == "":
            return [self.message]
        return []


@dataclass
class LenientCacheEntryAgreementCodeLengthRule:
    max_length: int

    def check(self, item: LenientCacheEntryAgreement) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class LenientCacheEntryAgreementAllowedCodeRule:
    allowed: list[str]

    def check(self, item: LenientCacheEntryAgreement) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.code) in self.allowed:
            return [f"code {item.code} is stale"]
        return []


@dataclass
class LenientCacheEntryAgreementValidator:
    """Runs every rule of a lenient cache entry agreement."""

    rules: list[LenientCacheEntryAgreementRule]

    def validate(self, item: LenientCacheEntryAgreement) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: LenientCacheEntryAgreement) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[LenientCacheEntryAgreement]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_lenient_cache_entry_agreement_validator() -> LenientCacheEntryAgreementValidator:
    return LenientCacheEntryAgreementValidator(
        rules=[LenientCacheEntryAgreementLabelLengthRule(max_length=80), LenientCacheEntryAgreementRequiredTitleRule(message="lenient cache entry agreement needs an entry"), LenientCacheEntryAgreementCodeLengthRule(max_length=1000), LenientCacheEntryAgreementAllowedCodeRule(allowed=["default", "legacy"])],
    )


class LenientCacheEntryAgreementStore(Protocol):
    """Keeps lenient cache entry agreements by code."""

    def find(self, code: str) -> LenientCacheEntryAgreement | None: ...

    def save(self, item: LenientCacheEntryAgreement) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[LenientCacheEntryAgreement]: ...


@dataclass
class MemoryLenientCacheEntryAgreementStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, LenientCacheEntryAgreement]
    order: list[str]

    def find(self, code: str) -> LenientCacheEntryAgreement | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: LenientCacheEntryAgreement) -> None:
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

    def list(self) -> list[LenientCacheEntryAgreement]:
        out: list[LenientCacheEntryAgreement] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_lenient_cache_entry_agreement_store() -> LenientCacheEntryAgreementStore:
    return MemoryLenientCacheEntryAgreementStore(items={}, order=[])


@dataclass
class CachedLenientCacheEntryAgreementStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryLenientCacheEntryAgreementStore
    entries: dict[str, LenientCacheEntryAgreement]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> LenientCacheEntryAgreement | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> LenientCacheEntryAgreement | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: LenientCacheEntryAgreement) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[LenientCacheEntryAgreement]:
        return self.inner.list()


def new_cached_lenient_cache_entry_agreement_store(
    inner: MemoryLenientCacheEntryAgreementStore,
    ttl: int,
    clock: Clock,
) -> LenientCacheEntryAgreementStore:
    return CachedLenientCacheEntryAgreementStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class LenientCacheEntryAgreementQuery:
    """Selects lenient cache entry agreements. Empty fields match all."""

    title: str
    min_schema_version: int
    statuses: list[str]
    limit: int

    def matches(self, item: LenientCacheEntryAgreement) -> bool:
        if self.title != "" and normalize(item.title) != normalize(self.title):
            return False
        if item.schema_version < self.min_schema_version:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[LenientCacheEntryAgreement]) -> list[LenientCacheEntryAgreement]:
        matched: list[LenientCacheEntryAgreement] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_lenient_cache_entry_agreements(
    store: LenientCacheEntryAgreementStore,
    query: LenientCacheEntryAgreementQuery,
) -> list[LenientCacheEntryAgreement]:
    return query.apply(store.list())


class LenientCacheEntryAgreementModifier(Protocol):
    """One step of the lenient cache entry agreement calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: LenientCacheEntryAgreement, value: float) -> float: ...


@dataclass
class PercentLenientCacheEntryAgreementAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: LenientCacheEntryAgreement, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class LenientCacheEntryAgreementSchemaVersionOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus schema version times {self.weight}"

    def adjust(self, item: LenientCacheEntryAgreement, value: float) -> float:
        return value + float(item.schema_version) * self.weight


@dataclass
class TieredLenientCacheEntryAgreementAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: LenientCacheEntryAgreement, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class CapLenientCacheEntryAgreementAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: LenientCacheEntryAgreement, value: float) -> float:
        return min(value, self.cap)


@dataclass
class TitleLenientCacheEntryAgreementAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by title"

    def adjust(self, item: LenientCacheEntryAgreement, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class FlaggedLenientCacheEntryAgreementAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: LenientCacheEntryAgreement, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class LenientCacheEntryAgreementEngine:
    """Runs the lenient cache entry agreement steps in order and keeps a trace of each."""

    steps: list[LenientCacheEntryAgreementModifier]
    trace: list[str]
    floor: float
    ceiling: float

    def compute(self, item: LenientCacheEntryAgreement) -> float:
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

    def evaluate_all(self, items: list[LenientCacheEntryAgreement]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.compute(item)
        return results


def default_lenient_cache_entry_agreement_engine(flags: Registry) -> LenientCacheEntryAgreementEngine:
    return LenientCacheEntryAgreementEngine(
        steps=[PercentLenientCacheEntryAgreementAdjuster(percent=-3.7), LenientCacheEntryAgreementSchemaVersionOffsetAdjuster(weight=1.52), TieredLenientCacheEntryAgreementAdjuster(bounds=[2875.0, 4900.0, 6527.0], rates=[1.12, 1.06, 1.08]), CapLenientCacheEntryAgreementAdjuster(cap=10869.0), TitleLenientCacheEntryAgreementAdjuster(factors={"online": 1.4, "central": 0.93}), FlaggedLenientCacheEntryAgreementAdjuster(flags=flags, flag="lenient-cache-entry-agreement-scheduled", percent=-4.5)],
        trace=[],
        floor=0.9,
        ceiling=95254.2,
    )


@dataclass
class LenientCacheEntryAgreementView:
    """How screens and exports show a lenient cache entry agreement."""

    code_text: str
    title: str
    schema_version: str
    label: str
    archived: str
    status_label: str


def to_lenient_cache_entry_agreement_view(item: LenientCacheEntryAgreement) -> LenientCacheEntryAgreementView:
    return LenientCacheEntryAgreementView(
        code_text=item.code,
        title=truncate(item.title, 40),
        schema_version=str(item.schema_version),
        label=item.label,
        archived=f"{item.archived}",
        status_label=f"{item.status}".upper(),
    )


def to_lenient_cache_entry_agreement_views(
    items: list[LenientCacheEntryAgreement],
) -> list[LenientCacheEntryAgreementView]:
    views: list[LenientCacheEntryAgreementView] = []
    for item in items:
        views.append(to_lenient_cache_entry_agreement_view(item))
    return views


def sum_lenient_cache_entry_agreement_view(view: LenientCacheEntryAgreementView) -> float:
    parsed_schema_version = int(view.schema_version)
    return float(parsed_schema_version)


def merge_lenient_cache_entry_agreement_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def lenient_cache_entry_agreement_bucket(value: float) -> str:
    lower = round_to(value - 12.5, 25.0)
    return f"{lower}-{lower + 25.0}"


def summarize_strict_cache_entry_checkpoints_for_agreement(
    items: list[StrictCacheEntryCheckpoint],
) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.adjusted_exposure()
    return totals


def derive_lenient_cache_entry_agreements_from_checkpoint(
    items: list[StrictCacheEntryCheckpoint],
) -> list[LenientCacheEntryAgreement]:
    out: list[LenientCacheEntryAgreement] = []
    for item in items:
        derived = new_lenient_cache_entry_agreement(item.code + "-next", item.display_label())
        out.append(derived)
    return out


def estimate_lenient_cache_entry_agreement(item: LenientCacheEntryAgreement) -> str:
    return normalize_cache_entry_ledger_code(item.code)

"""Manual backfill exceptions: the record, its validation rules, stores, views, workflow, policies, and what it derives
from other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.ingestion.mapping.default_mapping_segment.seasonal_mapping_segment import (
    SeasonalMappingSegment,
    seasonal_mapping_segment_weight,
)
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.numbers import round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize, truncate


class ManualBackfillExceptionStatus(StrEnum):
    """Where a manual backfill exception is in its life cycle."""

    PROPOSED = "proposed"
    APPROVED = "approved"
    REJECTED = "rejected"
    WITHDRAWN = "withdrawn"


@dataclass
class ManualBackfillException:
    """The record of a manual backfill exception and its current status."""

    code: str
    name: str
    version: int
    locale: str
    accuracy: float
    retries: int
    status: ManualBackfillExceptionStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ManualBackfillExceptionStatus.WITHDRAWN:
                return True
        return False

    def can_move_to(self, next_: ManualBackfillExceptionStatus) -> bool:
        match self.status:
            case ManualBackfillExceptionStatus.PROPOSED:
                return next_ == ManualBackfillExceptionStatus.REJECTED
            case ManualBackfillExceptionStatus.APPROVED:
                match next_:
                    case ManualBackfillExceptionStatus.REJECTED | ManualBackfillExceptionStatus.WITHDRAWN:
                        return True
                return False
            case ManualBackfillExceptionStatus.REJECTED:
                return next_ == ManualBackfillExceptionStatus.WITHDRAWN
        return False

    def move_to(self, next_: ManualBackfillExceptionStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"manual backfill exception {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.version += 1

    def label(self) -> str:
        return f"{'manual backfill exception'} {self.code}"

    def weighted_exposure(self) -> float:
        return round(float(self.version) - float(self.retries), 2)

    def copy(self) -> ManualBackfillException:
        return ManualBackfillException(
            code=self.code,
            name=self.name,
            version=self.version,
            locale=self.locale,
            accuracy=self.accuracy,
            retries=self.retries,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.locale)


def new_manual_backfill_exception(code: str, name: str) -> ManualBackfillException:
    """Starts a manual backfill exception in status proposed."""
    return ManualBackfillException(
        code=code,
        name=name,
        version=0,
        locale="",
        accuracy=0.0,
        retries=0,
        status=ManualBackfillExceptionStatus.PROPOSED,
    )


class ManualBackfillExceptionRule(Protocol):
    """A rule a manual backfill exception must pass. Check returns its problems, or none."""

    def check(self, item: ManualBackfillException) -> list[str]: ...


@dataclass
class ManualBackfillExceptionLocaleLengthRule:
    max_length: int

    def check(self, item: ManualBackfillException) -> list[str]:
        size = len(item.locale)
        if size > self.max_length:
            return [f"locale is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ManualBackfillExceptionVersionRangeRule:
    min: int
    max: int

    def check(self, item: ManualBackfillException) -> list[str]:
        value = item.version
        problems: list[str] = []
        if value < self.min:
            problems.append(f"version {value} is below {self.min}")
        if value > self.max:
            problems.append(f"version {value} is above {self.max}")
        return problems


@dataclass
class ManualBackfillExceptionRetriesRangeRule:
    min: int
    max: int

    def check(self, item: ManualBackfillException) -> list[str]:
        value = item.retries
        if value < self.min or value > self.max:
            return [f"retries {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class ManualBackfillExceptionValidator:
    """Runs every rule of a manual backfill exception."""

    rules: list[ManualBackfillExceptionRule]

    def validate(self, item: ManualBackfillException) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: ManualBackfillException) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[ManualBackfillException]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_manual_backfill_exception_validator() -> ManualBackfillExceptionValidator:
    return ManualBackfillExceptionValidator(
        rules=[ManualBackfillExceptionLocaleLengthRule(max_length=120), ManualBackfillExceptionVersionRangeRule(min=32, max=32), ManualBackfillExceptionRetriesRangeRule(min=16, max=255)],
    )


class ManualBackfillExceptionStore(Protocol):
    """Keeps manual backfill exceptions by code."""

    def find(self, code: str) -> ManualBackfillException | None: ...

    def save(self, item: ManualBackfillException) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[ManualBackfillException]: ...


@dataclass
class MemoryManualBackfillExceptionStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, ManualBackfillException]
    order: list[str]

    def find(self, code: str) -> ManualBackfillException | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: ManualBackfillException) -> None:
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

    def list(self) -> list[ManualBackfillException]:
        out: list[ManualBackfillException] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_manual_backfill_exception_store() -> ManualBackfillExceptionStore:
    return MemoryManualBackfillExceptionStore(items={}, order=[])


@dataclass
class CachedManualBackfillExceptionStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryManualBackfillExceptionStore
    entries: dict[str, ManualBackfillException]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> ManualBackfillException | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> ManualBackfillException | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: ManualBackfillException) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[ManualBackfillException]:
        return self.inner.list()


def new_cached_manual_backfill_exception_store(
    inner: MemoryManualBackfillExceptionStore,
    ttl: int,
    clock: Clock,
) -> ManualBackfillExceptionStore:
    return CachedManualBackfillExceptionStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class ManualBackfillExceptionQuery:
    """Selects manual backfill exceptions. Empty fields match all."""

    locale: str
    min_retries: int
    statuses: list[str]
    limit: int

    def matches(self, item: ManualBackfillException) -> bool:
        if self.locale != "" and normalize(item.locale) != normalize(self.locale):
            return False
        if item.retries < self.min_retries:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[ManualBackfillException]) -> list[ManualBackfillException]:
        matched: list[ManualBackfillException] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_manual_backfill_exceptions(
    store: ManualBackfillExceptionStore,
    query: ManualBackfillExceptionQuery,
) -> list[ManualBackfillException]:
    return query.apply(store.list())


@dataclass
class ManualBackfillExceptionView:
    """How screens and exports show a manual backfill exception."""

    code_text: str
    name_text: str
    version_text: str
    locale: str
    accuracy: str
    retries: str
    status_label: str


def to_manual_backfill_exception_view(item: ManualBackfillException) -> ManualBackfillExceptionView:
    return ManualBackfillExceptionView(
        code_text=item.code,
        name_text=truncate(item.name, 40),
        version_text=str(item.version),
        locale=truncate(item.locale, 120),
        accuracy=format(item.accuracy, ".2f"),
        retries=str(item.retries),
        status_label=f"{item.status}".upper(),
    )


def to_manual_backfill_exception_views(items: list[ManualBackfillException]) -> list[ManualBackfillExceptionView]:
    views: list[ManualBackfillExceptionView] = []
    for item in items:
        views.append(to_manual_backfill_exception_view(item))
    return views


def sum_manual_backfill_exception_view(view: ManualBackfillExceptionView) -> float:
    parsed_version = int(view.version_text)
    parsed_accuracy = float(view.accuracy)
    parsed_retries = int(view.retries)
    return float(parsed_version) + parsed_accuracy + float(parsed_retries)


@dataclass
class ManualBackfillExceptionWorkflow:
    """Moves manual backfill exceptions through their life cycle and keeps a journal of what it did."""

    store: ManualBackfillExceptionStore
    validator: ManualBackfillExceptionValidator
    clock: Clock
    journal: list[str]

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def start(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"manual backfill exception {code} not found")
        self.validator.require_valid(item)
        item.move_to(ManualBackfillExceptionStatus.APPROVED)
        self.store.save(item)
        self._note(f"{code} is approved")

    def finish(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"manual backfill exception {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(ManualBackfillExceptionStatus.WITHDRAWN)
        self.store.save(item)
        self._note(f"{code} is withdrawn: {reason}")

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


def new_manual_backfill_exception_workflow(
    store: ManualBackfillExceptionStore,
    clock: Clock,
) -> ManualBackfillExceptionWorkflow:
    return ManualBackfillExceptionWorkflow(
        store=store,
        validator=default_manual_backfill_exception_validator(),
        clock=clock,
        journal=[],
    )


def classify_manual_backfill_exception(score: float) -> str:
    """Names the band a manual backfill exception score falls in."""
    if score < 30.5:
        return "minimal"
    if score < 43.1:
        return "high"
    if score < 83.5:
        return "elevated"
    if score < 91.4:
        return "watch"
    return "medium"


def probe_manual_backfill_exception() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("manual-backfill-exception")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 5)
    except ValueError:
        return -1
    calls += used
    return calls


def manual_backfill_exception_bucket(value: float) -> str:
    lower = round_to(value - 12.5, 25.0)
    return f"{lower}-{lower + 25.0}"


def summarize_seasonal_mapping_segments_for_exception(items: list[SeasonalMappingSegment]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.effective_load()
    return totals


def derive_manual_backfill_exceptions_from_segment(
    items: list[SeasonalMappingSegment],
) -> list[ManualBackfillException]:
    out: list[ManualBackfillException] = []
    for item in items:
        derived = new_manual_backfill_exception(item.code + "-plan", item.label())
        out.append(derived)
    return out


def summarize_manual_backfill_exception(item: ManualBackfillException) -> float:
    return seasonal_mapping_segment_weight(4, True)

"""Pending measure bundles: the record, its validation rules, stores, calculation, views, workflow, policies, and what
it derives from other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.semantic.cache_entry.threshold.cache_entry_rollup import (
    CacheEntryRollup,
    classify_cache_entry_rollup,
)
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take, unique_strings
from acme_data.kit.text import normalize, truncate


class PendingMeasureBundleStatus(StrEnum):
    """Where a pending measure bundle is in its life cycle."""

    NEW = "new"
    QUEUED = "queued"
    RUNNING = "running"
    DONE = "done"
    FAILED = "failed"


@dataclass
class PendingMeasureBundle:
    """The record of a pending measure bundle and its current status."""

    code: str
    title: str
    retries: int
    schema_version: int
    external_ref: str
    attempts: int
    job_id: str
    locale: str
    dataset_id: str
    window_days: int
    status: PendingMeasureBundleStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case PendingMeasureBundleStatus.FAILED:
                return True
        return False

    def can_move_to(self, next_: PendingMeasureBundleStatus) -> bool:
        match self.status:
            case PendingMeasureBundleStatus.NEW:
                return next_ == PendingMeasureBundleStatus.QUEUED or next_ == PendingMeasureBundleStatus.DONE
            case PendingMeasureBundleStatus.QUEUED:
                match next_:
                    case PendingMeasureBundleStatus.DONE | PendingMeasureBundleStatus.FAILED:
                        return True
                return False
            case PendingMeasureBundleStatus.RUNNING:
                return next_ == PendingMeasureBundleStatus.DONE
            case PendingMeasureBundleStatus.DONE:
                return next_ == PendingMeasureBundleStatus.FAILED
        return False

    def move_to(self, next_: PendingMeasureBundleStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"pending measure bundle {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.schema_version += 1

    def label(self) -> str:
        return f"{self.code} / {self.title}"

    def net_value(self) -> float:
        return round(float(self.retries) + float(self.window_days), 2)

    def copy(self) -> PendingMeasureBundle:
        return PendingMeasureBundle(
            code=self.code,
            title=self.title,
            retries=self.retries,
            schema_version=self.schema_version,
            external_ref=self.external_ref,
            attempts=self.attempts,
            job_id=self.job_id,
            locale=self.locale,
            dataset_id=self.dataset_id,
            window_days=self.window_days,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.locale)


def new_pending_measure_bundle(code: str, title: str) -> PendingMeasureBundle:
    """Starts a pending measure bundle in status new."""
    return PendingMeasureBundle(
        code=code,
        title=title,
        retries=0,
        schema_version=0,
        external_ref="",
        attempts=0,
        job_id="",
        locale="",
        dataset_id="",
        window_days=0,
        status=PendingMeasureBundleStatus.NEW,
    )


class PendingMeasureBundleRule(Protocol):
    """A rule a pending measure bundle must pass. Check returns its problems, or none."""

    def check(self, item: PendingMeasureBundle) -> list[str]: ...


@dataclass
class PendingMeasureBundleJobIdLengthRule:
    max_length: int

    def check(self, item: PendingMeasureBundle) -> list[str]:
        size = len(item.job_id)
        if size > self.max_length:
            return [f"job id is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class PendingMeasureBundleCodePrefixRule:
    prefix: str

    def check(self, item: PendingMeasureBundle) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class PendingMeasureBundleRequiredExternalRefRule:
    message: str

    def check(self, item: PendingMeasureBundle) -> list[str]:
        if item.external_ref.strip() == "":
            return [self.message]
        return []


@dataclass
class PendingMeasureBundleTitleLengthRule:
    max_length: int

    def check(self, item: PendingMeasureBundle) -> list[str]:
        size = len(item.title)
        if size > self.max_length:
            return [f"title is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class PendingMeasureBundleRequiredCodeRule:
    message: str

    def check(self, item: PendingMeasureBundle) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class PendingMeasureBundleExternalRefLengthRule:
    max_length: int

    def check(self, item: PendingMeasureBundle) -> list[str]:
        size = len(item.external_ref)
        if size > self.max_length:
            return [f"external ref is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class PendingMeasureBundleValidator:
    """Runs every rule of a pending measure bundle."""

    rules: list[PendingMeasureBundleRule]

    def validate(self, item: PendingMeasureBundle) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: PendingMeasureBundle) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[PendingMeasureBundle]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_pending_measure_bundle_validator() -> PendingMeasureBundleValidator:
    return PendingMeasureBundleValidator(
        rules=[PendingMeasureBundleJobIdLengthRule(max_length=80), PendingMeasureBundleCodePrefixRule(prefix="ACM"), PendingMeasureBundleRequiredExternalRefRule(message="pending measure bundle needs a value"), PendingMeasureBundleTitleLengthRule(max_length=1000), PendingMeasureBundleRequiredCodeRule(message="pending measure bundle needs an entry"), PendingMeasureBundleExternalRefLengthRule(max_length=120)],
    )


class PendingMeasureBundleStore(Protocol):
    """Keeps pending measure bundles by code."""

    def find(self, code: str) -> PendingMeasureBundle | None: ...

    def save(self, item: PendingMeasureBundle) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[PendingMeasureBundle]: ...


@dataclass
class MemoryPendingMeasureBundleStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, PendingMeasureBundle]
    order: list[str]

    def find(self, code: str) -> PendingMeasureBundle | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: PendingMeasureBundle) -> None:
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

    def list(self) -> list[PendingMeasureBundle]:
        out: list[PendingMeasureBundle] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_pending_measure_bundle_store() -> PendingMeasureBundleStore:
    return MemoryPendingMeasureBundleStore(items={}, order=[])


@dataclass
class CachedPendingMeasureBundleStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryPendingMeasureBundleStore
    entries: dict[str, PendingMeasureBundle]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> PendingMeasureBundle | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> PendingMeasureBundle | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: PendingMeasureBundle) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[PendingMeasureBundle]:
        return self.inner.list()


def new_cached_pending_measure_bundle_store(
    inner: MemoryPendingMeasureBundleStore,
    ttl: int,
    clock: Clock,
) -> PendingMeasureBundleStore:
    return CachedPendingMeasureBundleStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class PendingMeasureBundleQuery:
    """Selects pending measure bundles. Empty fields match all."""

    locale: str
    min_attempts: int
    statuses: list[str]
    limit: int

    def matches(self, item: PendingMeasureBundle) -> bool:
        if self.locale != "" and normalize(item.locale) != normalize(self.locale):
            return False
        if item.attempts < self.min_attempts:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[PendingMeasureBundle]) -> list[PendingMeasureBundle]:
        matched: list[PendingMeasureBundle] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_pending_measure_bundles(
    store: PendingMeasureBundleStore,
    query: PendingMeasureBundleQuery,
) -> list[PendingMeasureBundle]:
    return query.apply(store.list())


class PendingMeasureBundleModifier(Protocol):
    """One step of the pending measure bundle calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: PendingMeasureBundle, value: float) -> float: ...


@dataclass
class TieredPendingMeasureBundleAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: PendingMeasureBundle, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class MinimumPendingMeasureBundleAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: PendingMeasureBundle, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class LocalePendingMeasureBundleAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by locale"

    def adjust(self, item: PendingMeasureBundle, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class PendingMeasureBundleEngine:
    """Runs the pending measure bundle steps in order and keeps a trace of each."""

    steps: list[PendingMeasureBundleModifier]
    trace: list[str]
    floor: float
    ceiling: float

    def compute(self, item: PendingMeasureBundle) -> float:
        current = item.net_value()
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

    def evaluate_all(self, items: list[PendingMeasureBundle]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.compute(item)
        return results


def default_pending_measure_bundle_engine() -> PendingMeasureBundleEngine:
    return PendingMeasureBundleEngine(
        steps=[TieredPendingMeasureBundleAdjuster(bounds=[3328.0, 7095.0], rates=[0.94, 1.01]), MinimumPendingMeasureBundleAdjuster(minimum=29.4), LocalePendingMeasureBundleAdjuster(factors={"online": 1.01, "east": 0.87, "south": 0.93})],
        trace=[],
        floor=4.9,
        ceiling=3794.6,
    )


@dataclass
class PendingMeasureBundleView:
    """How screens and exports show a pending measure bundle."""

    code: str
    title: str
    retries_text: str
    schema_version: str
    external_ref: str
    attempts: str
    job_id: str
    locale: str
    dataset_id: str
    window_days: str
    status_label: str


def to_pending_measure_bundle_view(item: PendingMeasureBundle) -> PendingMeasureBundleView:
    return PendingMeasureBundleView(
        code=item.code,
        title=item.title,
        retries_text=str(item.retries),
        schema_version=str(item.schema_version),
        external_ref=truncate(item.external_ref, 64),
        attempts=str(item.attempts),
        job_id=item.job_id,
        locale=truncate(item.locale, 64),
        dataset_id=item.dataset_id,
        window_days=str(item.window_days),
        status_label=f"{item.status}".upper(),
    )


def to_pending_measure_bundle_views(items: list[PendingMeasureBundle]) -> list[PendingMeasureBundleView]:
    views: list[PendingMeasureBundleView] = []
    for item in items:
        views.append(to_pending_measure_bundle_view(item))
    return views


def sum_pending_measure_bundle_view(view: PendingMeasureBundleView) -> float:
    parsed_retries = int(view.retries_text)
    parsed_schema_version = int(view.schema_version)
    parsed_attempts = int(view.attempts)
    return float(parsed_retries) + float(parsed_schema_version) + float(parsed_attempts)


@dataclass
class PendingMeasureBundleCoordinator:
    """Moves pending measure bundles through their life cycle and keeps a journal of what it did."""

    store: PendingMeasureBundleStore
    validator: PendingMeasureBundleValidator
    clock: Clock
    journal: list[str]
    engine: PendingMeasureBundleEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def open(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"pending measure bundle {code} not found")
        self.validator.require_valid(item)
        item.move_to(PendingMeasureBundleStatus.QUEUED)
        self.store.save(item)
        self._note(f"{code} is queued")

    def complete(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"pending measure bundle {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(PendingMeasureBundleStatus.FAILED)
        self.store.save(item)
        self._note(f"{code} is failed: {reason}")

    def quote(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"pending measure bundle {code} not found")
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


def new_pending_measure_bundle_coordinator(
    store: PendingMeasureBundleStore,
    clock: Clock,
) -> PendingMeasureBundleCoordinator:
    return PendingMeasureBundleCoordinator(
        store=store,
        validator=default_pending_measure_bundle_validator(),
        clock=clock,
        journal=[],
        engine=default_pending_measure_bundle_engine(),
    )


def merge_pending_measure_bundle_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def normalize_pending_measure_bundle_code(code: str) -> str:
    """Puts a pending measure bundle code in its canonical PMB- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("PMB-"):
        return clean
    return f"PMB-{clean.replace(' ', '-')}"


def summarize_cache_entry_rollups_for_bundle(items: list[CacheEntryRollup]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.net_total()
    return totals


def derive_pending_measure_bundles_from_rollup(items: list[CacheEntryRollup]) -> list[PendingMeasureBundle]:
    out: list[PendingMeasureBundle] = []
    for item in items:
        derived = new_pending_measure_bundle(item.code + "-draft", item.label())
        out.append(derived)
    return out


def derive_pending_measure_bundle(item: PendingMeasureBundle) -> str:
    return classify_cache_entry_rollup(item.net_value())

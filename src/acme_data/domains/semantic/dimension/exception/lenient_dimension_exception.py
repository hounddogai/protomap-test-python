"""Lenient dimension exceptions: the record, its validation rules, stores, calculation, views, reports, workflow,
policies, and what it derives from other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.semantic.join_path.entry.fallback_join_path_baseline import (
    FallbackJoinPathBaseline,
    fallback_join_path_baseline_bucket,
)
from acme_data.domains.semantic.view.summary.view_batch import normalize_view_batch_code
from acme_data.domains.semantic.view.summary.view_snapshot import ViewSnapshot
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take, unique_strings
from acme_data.kit.numbers import clamp_float, percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class LenientDimensionExceptionStatus(StrEnum):
    """Where a lenient dimension exception is in its life cycle."""

    IDLE = "idle"
    WARMING = "warming"
    READY = "ready"
    DRAINING = "draining"
    STOPPED = "stopped"


@dataclass
class LenientDimensionException:
    """A lenient dimension exception. Its code is unique within a tenant."""

    code: str
    title: str
    drift: float
    active: bool
    partition: str
    unit: str
    approved: bool
    external_ref: str
    limit: int
    status: LenientDimensionExceptionStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case LenientDimensionExceptionStatus.STOPPED:
                return True
        return False

    def can_move_to(self, next_: LenientDimensionExceptionStatus) -> bool:
        match self.status:
            case LenientDimensionExceptionStatus.IDLE:
                return next_ == LenientDimensionExceptionStatus.WARMING or next_ == LenientDimensionExceptionStatus.DRAINING
            case LenientDimensionExceptionStatus.WARMING:
                match next_:
                    case LenientDimensionExceptionStatus.READY | LenientDimensionExceptionStatus.DRAINING:
                        return True
                return False
            case LenientDimensionExceptionStatus.READY:
                match next_:
                    case LenientDimensionExceptionStatus.STOPPED:
                        return True
                return False
            case LenientDimensionExceptionStatus.DRAINING:
                return next_ == LenientDimensionExceptionStatus.STOPPED
        return False

    def move_to(self, next_: LenientDimensionExceptionStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"lenient dimension exception {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{'lenient dimension exception'} {self.code}"

    def effective_total(self) -> float:
        return round(float(self.limit) + self.drift, 2)

    def copy(self) -> LenientDimensionException:
        return LenientDimensionException(
            code=self.code,
            title=self.title,
            drift=self.drift,
            active=self.active,
            partition=self.partition,
            unit=self.unit,
            approved=self.approved,
            external_ref=self.external_ref,
            limit=self.limit,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.unit)


def new_lenient_dimension_exception(code: str, title: str) -> LenientDimensionException:
    """Starts a lenient dimension exception in status idle."""
    return LenientDimensionException(
        code=code,
        title=title,
        drift=0.0,
        active=False,
        partition="",
        unit="",
        approved=False,
        external_ref="",
        limit=0,
        status=LenientDimensionExceptionStatus.IDLE,
    )


class LenientDimensionExceptionRule(Protocol):
    """A rule a lenient dimension exception must pass. Check returns its problems, or none."""

    def check(self, item: LenientDimensionException) -> list[str]: ...


@dataclass
class LenientDimensionExceptionRequiredPartitionRule:
    message: str

    def check(self, item: LenientDimensionException) -> list[str]:
        if item.partition.strip() == "":
            return [self.message]
        return []


@dataclass
class LenientDimensionExceptionCodeLengthRule:
    max_length: int

    def check(self, item: LenientDimensionException) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class LenientDimensionExceptionRequiredUnitRule:
    message: str

    def check(self, item: LenientDimensionException) -> list[str]:
        if item.unit.strip() == "":
            return [self.message]
        return []


@dataclass
class LenientDimensionExceptionCodePrefixRule:
    prefix: str

    def check(self, item: LenientDimensionException) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class LenientDimensionExceptionRequiredCodeRule:
    message: str

    def check(self, item: LenientDimensionException) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class LenientDimensionExceptionValidator:
    """Runs every rule of a lenient dimension exception."""

    rules: list[LenientDimensionExceptionRule]

    def validate(self, item: LenientDimensionException) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: LenientDimensionException) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[LenientDimensionException]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_lenient_dimension_exception_validator() -> LenientDimensionExceptionValidator:
    return LenientDimensionExceptionValidator(
        rules=[LenientDimensionExceptionRequiredPartitionRule(message="lenient dimension exception needs an entry"), LenientDimensionExceptionCodeLengthRule(max_length=64), LenientDimensionExceptionRequiredUnitRule(message="lenient dimension exception needs this field"), LenientDimensionExceptionCodePrefixRule(prefix="REF"), LenientDimensionExceptionRequiredCodeRule(message="lenient dimension exception needs this field")],
    )


class LenientDimensionExceptionStore(Protocol):
    """Keeps lenient dimension exceptions by code."""

    def find(self, code: str) -> LenientDimensionException | None: ...

    def save(self, item: LenientDimensionException) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[LenientDimensionException]: ...


@dataclass
class MemoryLenientDimensionExceptionStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, LenientDimensionException]
    order: list[str]

    def find(self, code: str) -> LenientDimensionException | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: LenientDimensionException) -> None:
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

    def list(self) -> list[LenientDimensionException]:
        out: list[LenientDimensionException] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_lenient_dimension_exception_store() -> LenientDimensionExceptionStore:
    return MemoryLenientDimensionExceptionStore(items={}, order=[])


@dataclass
class CachedLenientDimensionExceptionStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryLenientDimensionExceptionStore
    entries: dict[str, LenientDimensionException]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> LenientDimensionException | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> LenientDimensionException | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: LenientDimensionException) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[LenientDimensionException]:
        return self.inner.list()


def new_cached_lenient_dimension_exception_store(
    inner: MemoryLenientDimensionExceptionStore,
    ttl: int,
    clock: Clock,
) -> LenientDimensionExceptionStore:
    return CachedLenientDimensionExceptionStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class LenientDimensionExceptionQuery:
    """Selects lenient dimension exceptions. Empty fields match all."""

    unit: str
    min_drift: float
    statuses: list[str]
    limit: int

    def matches(self, item: LenientDimensionException) -> bool:
        if self.unit != "" and normalize(item.unit) != normalize(self.unit):
            return False
        if item.drift < self.min_drift:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[LenientDimensionException]) -> list[LenientDimensionException]:
        matched: list[LenientDimensionException] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_lenient_dimension_exceptions(
    store: LenientDimensionExceptionStore,
    query: LenientDimensionExceptionQuery,
) -> list[LenientDimensionException]:
    return query.apply(store.list())


class LenientDimensionExceptionFactor(Protocol):
    """One step of the lenient dimension exception calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: LenientDimensionException, value: float) -> float: ...


@dataclass
class MinimumLenientDimensionExceptionAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: LenientDimensionException, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class RoundingLenientDimensionExceptionAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: LenientDimensionException, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class PercentLenientDimensionExceptionAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: LenientDimensionException, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class CapLenientDimensionExceptionAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: LenientDimensionException, value: float) -> float:
        return min(value, self.cap)


@dataclass
class LenientDimensionExceptionEngine:
    """Runs the lenient dimension exception steps in order and keeps a trace of each."""

    steps: list[LenientDimensionExceptionFactor]
    trace: list[str]
    floor: float
    ceiling: float

    def compute(self, item: LenientDimensionException) -> float:
        current = item.effective_total()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[LenientDimensionException]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.compute(item)
        return results


def default_lenient_dimension_exception_engine() -> LenientDimensionExceptionEngine:
    return LenientDimensionExceptionEngine(
        steps=[MinimumLenientDimensionExceptionAdjuster(minimum=13.7), RoundingLenientDimensionExceptionAdjuster(step=0.05), PercentLenientDimensionExceptionAdjuster(percent=7.2), CapLenientDimensionExceptionAdjuster(cap=29117.0)],
        trace=[],
        floor=2.0,
        ceiling=70752.9,
    )


@dataclass
class LenientDimensionExceptionView:
    """How screens and exports show a lenient dimension exception."""

    code: str
    title: str
    drift: str
    active: str
    partition: str
    unit: str
    approved_text: str
    external_ref_text: str
    limit: str
    status_label: str


def to_lenient_dimension_exception_view(item: LenientDimensionException) -> LenientDimensionExceptionView:
    return LenientDimensionExceptionView(
        code=item.code,
        title=item.title,
        drift=format(item.drift, ".2f"),
        active=f"{item.active}",
        partition=item.partition,
        unit=truncate(item.unit, 40),
        approved_text=f"{item.approved}",
        external_ref_text=truncate(item.external_ref, 80),
        limit=str(item.limit),
        status_label=f"{item.status}".upper(),
    )


def to_lenient_dimension_exception_views(
    items: list[LenientDimensionException],
) -> list[LenientDimensionExceptionView]:
    views: list[LenientDimensionExceptionView] = []
    for item in items:
        views.append(to_lenient_dimension_exception_view(item))
    return views


def sum_lenient_dimension_exception_view(view: LenientDimensionExceptionView) -> float:
    parsed_drift = float(view.drift)
    parsed_limit = int(view.limit)
    return parsed_drift + float(parsed_limit)


@dataclass
class LenientDimensionExceptionReport:
    """Totals of lenient dimension exceptions by unit."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["unit", "count", "total", "share"])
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


def build_lenient_dimension_exception_report(
    title: str,
    items: list[LenientDimensionException],
    clock: Clock,
) -> LenientDimensionExceptionReport:
    groups: dict[str, list[LenientDimensionException]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[LenientDimensionException] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.effective_total()), 2)
        counts[key] = len(members)
    return LenientDimensionExceptionReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class LenientDimensionExceptionDesk:
    """Moves lenient dimension exceptions through their life cycle and keeps a journal of what it did."""

    store: LenientDimensionExceptionStore
    validator: LenientDimensionExceptionValidator
    clock: Clock
    journal: list[str]
    engine: LenientDimensionExceptionEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def open(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"lenient dimension exception {code} not found")
        self.validator.require_valid(item)
        item.move_to(LenientDimensionExceptionStatus.WARMING)
        self.store.save(item)
        self._note(f"{code} is warming")

    def settle(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"lenient dimension exception {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(LenientDimensionExceptionStatus.STOPPED)
        self.store.save(item)
        self._note(f"{code} is stopped: {reason}")

    def estimate(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"lenient dimension exception {code} not found")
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


def new_lenient_dimension_exception_desk(
    store: LenientDimensionExceptionStore,
    clock: Clock,
) -> LenientDimensionExceptionDesk:
    return LenientDimensionExceptionDesk(
        store=store,
        validator=default_lenient_dimension_exception_validator(),
        clock=clock,
        journal=[],
        engine=default_lenient_dimension_exception_engine(),
    )


def lenient_dimension_exception_bucket(value: float) -> str:
    lower = round_to(value - 25.0, 50.0)
    return f"{lower}-{lower + 50.0}"


def merge_lenient_dimension_exception_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def summarize_fallback_join_path_baselines_for_exception(items: list[FallbackJoinPathBaseline]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.measured_value()
    return totals


def derive_lenient_dimension_exceptions_from_baseline(
    items: list[FallbackJoinPathBaseline],
) -> list[LenientDimensionException]:
    out: list[LenientDimensionException] = []
    for item in items:
        derived = new_lenient_dimension_exception(item.code + "-copy", item.display_label())
        out.append(derived)
    return out


def apply_lenient_dimension_exception(item: LenientDimensionException) -> str:
    return fallback_join_path_baseline_bucket(item.effective_total())


def summarize_view_snapshots_for_exception(items: list[ViewSnapshot]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.net_load()
    return totals


def derive_lenient_dimension_exceptions_from_snapshot(items: list[ViewSnapshot]) -> list[LenientDimensionException]:
    out: list[LenientDimensionException] = []
    for item in items:
        derived = new_lenient_dimension_exception(item.code + "-draft", item.display_label())
        out.append(derived)
    return out


def summarize_lenient_dimension_exception(item: LenientDimensionException) -> str:
    return normalize_view_batch_code(item.code)

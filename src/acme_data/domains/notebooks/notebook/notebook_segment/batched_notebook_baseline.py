"""Batched notebook baselines: the record, its validation rules, stores, calculation, views, reports, workflow,
policies, and what it derives from other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.notebooks.export_item.export_profile.primary_export_allocation import PrimaryExportAllocation
from acme_data.domains.notebooks.export_item.export_profile.scheduled_export_profile import (
    scheduled_export_profile_bucket,
)
from acme_data.domains.notebooks.parameter.preference.lenient_parameter_preference import LenientParameterPreference
from acme_data.domains.notebooks.parameter.preference.tiered_parameter_group import (
    normalize_tiered_parameter_group_code,
)
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take, unique_strings
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class BatchedNotebookBaselineStatus(StrEnum):
    """Where a batched notebook baseline is in its life cycle."""

    REQUESTED = "requested"
    GRANTED = "granted"
    REVOKED = "revoked"
    EXPIRED = "expired"


@dataclass
class BatchedNotebookBaseline:
    """The record of a batched notebook baseline and its current status."""

    code: str
    name: str
    ratio: float
    sequence: int
    threshold: float
    limit: int
    owner_team: str
    status: BatchedNotebookBaselineStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case BatchedNotebookBaselineStatus.EXPIRED:
                return True
        return False

    def can_move_to(self, next_: BatchedNotebookBaselineStatus) -> bool:
        match self.status:
            case BatchedNotebookBaselineStatus.REQUESTED:
                return next_ == BatchedNotebookBaselineStatus.REVOKED
            case BatchedNotebookBaselineStatus.GRANTED:
                match next_:
                    case BatchedNotebookBaselineStatus.EXPIRED:
                        return True
                return False
            case BatchedNotebookBaselineStatus.REVOKED:
                match next_:
                    case BatchedNotebookBaselineStatus.EXPIRED:
                        return True
                return False
        return False

    def move_to(self, next_: BatchedNotebookBaselineStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"batched notebook baseline {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code} [{self.name}]"

    def effective_total(self) -> float:
        return round(self.threshold - float(self.limit), 2)

    def copy(self) -> BatchedNotebookBaseline:
        return BatchedNotebookBaseline(
            code=self.code,
            name=self.name,
            ratio=self.ratio,
            sequence=self.sequence,
            threshold=self.threshold,
            limit=self.limit,
            owner_team=self.owner_team,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.owner_team)


def new_batched_notebook_baseline(code: str, name: str) -> BatchedNotebookBaseline:
    """Starts a batched notebook baseline in status requested."""
    return BatchedNotebookBaseline(
        code=code,
        name=name,
        ratio=0.0,
        sequence=0,
        threshold=0.0,
        limit=0,
        owner_team="",
        status=BatchedNotebookBaselineStatus.REQUESTED,
    )


class BatchedNotebookBaselineRule(Protocol):
    """A rule a batched notebook baseline must pass. Check returns its problems, or none."""

    def check(self, item: BatchedNotebookBaseline) -> list[str]: ...


@dataclass
class BatchedNotebookBaselineNameLengthRule:
    max_length: int

    def check(self, item: BatchedNotebookBaseline) -> list[str]:
        size = len(item.name)
        if size > self.max_length:
            return [f"name is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class BatchedNotebookBaselineCodeLengthRule:
    max_length: int

    def check(self, item: BatchedNotebookBaseline) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class BatchedNotebookBaselineAllowedOwnerTeamRule:
    allowed: list[str]

    def check(self, item: BatchedNotebookBaseline) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.owner_team) in self.allowed:
            return [f"owner team {item.owner_team} is unknown"]
        return []


@dataclass
class BatchedNotebookBaselineLimitRangeRule:
    min: int
    max: int

    def check(self, item: BatchedNotebookBaseline) -> list[str]:
        value = item.limit
        problems: list[str] = []
        if value < self.min:
            problems.append(f"limit {value} is below {self.min}")
        if value > self.max:
            problems.append(f"limit {value} is above {self.max}")
        return problems


@dataclass
class BatchedNotebookBaselineCodePrefixRule:
    prefix: str

    def check(self, item: BatchedNotebookBaseline) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class BatchedNotebookBaselineRatioRangeRule:
    min: float
    max: float

    def check(self, item: BatchedNotebookBaseline) -> list[str]:
        value = item.ratio
        problems: list[str] = []
        if value < self.min:
            problems.append(f"ratio {value} is below {self.min}")
        if value > self.max:
            problems.append(f"ratio {value} is above {self.max}")
        return problems


@dataclass
class BatchedNotebookBaselineValidator:
    """Runs every rule of a batched notebook baseline."""

    rules: list[BatchedNotebookBaselineRule]

    def validate(self, item: BatchedNotebookBaseline) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: BatchedNotebookBaseline) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[BatchedNotebookBaseline]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_batched_notebook_baseline_validator() -> BatchedNotebookBaselineValidator:
    return BatchedNotebookBaselineValidator(
        rules=[BatchedNotebookBaselineNameLengthRule(max_length=255), BatchedNotebookBaselineCodeLengthRule(max_length=120), BatchedNotebookBaselineAllowedOwnerTeamRule(allowed=[]), BatchedNotebookBaselineLimitRangeRule(min=32, max=64), BatchedNotebookBaselineCodePrefixRule(prefix="REF"), BatchedNotebookBaselineRatioRangeRule(min=9.9, max=3984.2)],
    )


class BatchedNotebookBaselineStore(Protocol):
    """Keeps batched notebook baselines by code."""

    def find(self, code: str) -> BatchedNotebookBaseline | None: ...

    def save(self, item: BatchedNotebookBaseline) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[BatchedNotebookBaseline]: ...


@dataclass
class MemoryBatchedNotebookBaselineStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, BatchedNotebookBaseline]
    order: list[str]

    def find(self, code: str) -> BatchedNotebookBaseline | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: BatchedNotebookBaseline) -> None:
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

    def list(self) -> list[BatchedNotebookBaseline]:
        out: list[BatchedNotebookBaseline] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_batched_notebook_baseline_store() -> BatchedNotebookBaselineStore:
    return MemoryBatchedNotebookBaselineStore(items={}, order=[])


@dataclass
class CachedBatchedNotebookBaselineStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryBatchedNotebookBaselineStore
    entries: dict[str, BatchedNotebookBaseline]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> BatchedNotebookBaseline | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> BatchedNotebookBaseline | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: BatchedNotebookBaseline) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[BatchedNotebookBaseline]:
        return self.inner.list()


def new_cached_batched_notebook_baseline_store(
    inner: MemoryBatchedNotebookBaselineStore,
    ttl: int,
    clock: Clock,
) -> BatchedNotebookBaselineStore:
    return CachedBatchedNotebookBaselineStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class BatchedNotebookBaselineQuery:
    """Selects batched notebook baselines. Empty fields match all."""

    owner_team: str
    min_threshold: float
    statuses: list[str]
    limit: int

    def matches(self, item: BatchedNotebookBaseline) -> bool:
        if self.owner_team != "" and normalize(item.owner_team) != normalize(self.owner_team):
            return False
        if item.threshold < self.min_threshold:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[BatchedNotebookBaseline]) -> list[BatchedNotebookBaseline]:
        matched: list[BatchedNotebookBaseline] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_batched_notebook_baselines(
    store: BatchedNotebookBaselineStore,
    query: BatchedNotebookBaselineQuery,
) -> list[BatchedNotebookBaseline]:
    return query.apply(store.list())


class BatchedNotebookBaselineAdjuster(Protocol):
    """One step of the batched notebook baseline calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: BatchedNotebookBaseline, value: float) -> float: ...


@dataclass
class FlaggedBatchedNotebookBaselineAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: BatchedNotebookBaseline, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class TieredBatchedNotebookBaselineAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: BatchedNotebookBaseline, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class OwnerTeamBatchedNotebookBaselineAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by owner team"

    def adjust(self, item: BatchedNotebookBaseline, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class CapBatchedNotebookBaselineAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: BatchedNotebookBaseline, value: float) -> float:
        return min(value, self.cap)


@dataclass
class RoundingBatchedNotebookBaselineAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: BatchedNotebookBaseline, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class BatchedNotebookBaselineEngine:
    """Runs the batched notebook baseline steps in order and keeps a trace of each."""

    steps: list[BatchedNotebookBaselineAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def price(self, item: BatchedNotebookBaseline) -> float:
        current = item.effective_total()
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

    def evaluate_all(self, items: list[BatchedNotebookBaseline]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.price(item)
        return results


def default_batched_notebook_baseline_engine(flags: Registry) -> BatchedNotebookBaselineEngine:
    return BatchedNotebookBaselineEngine(
        steps=[FlaggedBatchedNotebookBaselineAdjuster(flags=flags, flag="batched-notebook-baseline-manual", percent=-6.1), TieredBatchedNotebookBaselineAdjuster(bounds=[338.0, 1419.0], rates=[0.85, 1.04]), OwnerTeamBatchedNotebookBaselineAdjuster(factors={"south": 1.01}), CapBatchedNotebookBaselineAdjuster(cap=37473.0), RoundingBatchedNotebookBaselineAdjuster(step=5.0)],
        trace=[],
        floor=0.9,
        ceiling=29107.6,
    )


@dataclass
class BatchedNotebookBaselineView:
    """How screens and exports show a batched notebook baseline."""

    code_text: str
    name_text: str
    ratio: str
    sequence: str
    threshold: str
    limit_text: str
    owner_team: str
    status_label: str


def to_batched_notebook_baseline_view(item: BatchedNotebookBaseline) -> BatchedNotebookBaselineView:
    return BatchedNotebookBaselineView(
        code_text=item.code,
        name_text=item.name,
        ratio=format(item.ratio, ".2f"),
        sequence=str(item.sequence),
        threshold=format(item.threshold, ".2f"),
        limit_text=str(item.limit),
        owner_team=item.owner_team,
        status_label=f"{item.status}".upper(),
    )


def to_batched_notebook_baseline_views(items: list[BatchedNotebookBaseline]) -> list[BatchedNotebookBaselineView]:
    views: list[BatchedNotebookBaselineView] = []
    for item in items:
        views.append(to_batched_notebook_baseline_view(item))
    return views


def sum_batched_notebook_baseline_view(view: BatchedNotebookBaselineView) -> float:
    parsed_ratio = float(view.ratio)
    parsed_sequence = int(view.sequence)
    parsed_threshold = float(view.threshold)
    return parsed_ratio + float(parsed_sequence) + parsed_threshold


@dataclass
class BatchedNotebookBaselineReport:
    """Totals of batched notebook baselines by owner team."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["owner team", "count", "total", "share"])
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


def build_batched_notebook_baseline_report(
    title: str,
    items: list[BatchedNotebookBaseline],
    clock: Clock,
) -> BatchedNotebookBaselineReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        # Closed records count too.
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.effective_total()
        counts[key] = counts.get(key, 0) + 1
    return BatchedNotebookBaselineReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class BatchedNotebookBaselineDesk:
    """Moves batched notebook baselines through their life cycle and keeps a journal of what it did."""

    store: BatchedNotebookBaselineStore
    validator: BatchedNotebookBaselineValidator
    clock: Clock
    journal: list[str]
    engine: BatchedNotebookBaselineEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def open(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"batched notebook baseline {code} not found")
        self.validator.require_valid(item)
        item.move_to(BatchedNotebookBaselineStatus.GRANTED)
        self.store.save(item)
        self._note(f"{code} is granted")

    def settle(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"batched notebook baseline {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(BatchedNotebookBaselineStatus.EXPIRED)
        self.store.save(item)
        self._note(f"{code} is expired: {reason}")

    def quote(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"batched notebook baseline {code} not found")
        result = self.engine.price(item)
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


def new_batched_notebook_baseline_desk(
    store: BatchedNotebookBaselineStore,
    clock: Clock,
    flags: Registry,
) -> BatchedNotebookBaselineDesk:
    return BatchedNotebookBaselineDesk(
        store=store,
        validator=default_batched_notebook_baseline_validator(),
        clock=clock,
        journal=[],
        engine=default_batched_notebook_baseline_engine(flags),
    )


def merge_batched_notebook_baseline_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def batched_notebook_baseline_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    # No grace period.
    return span // 60


def summarize_lenient_parameter_preferences_for_baseline(
    items: list[LenientParameterPreference],
) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.weighted_exposure()
    return totals


def derive_batched_notebook_baselines_from_preference(
    items: list[LenientParameterPreference],
) -> list[BatchedNotebookBaseline]:
    out: list[BatchedNotebookBaseline] = []
    for item in items:
        derived = new_batched_notebook_baseline(item.code + "-plan", item.display_label())
        out.append(derived)
    return out


def compute_batched_notebook_baseline(item: BatchedNotebookBaseline) -> str:
    return normalize_tiered_parameter_group_code(item.code)


def summarize_primary_export_allocations_for_baseline(items: list[PrimaryExportAllocation]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.measured_value()
    return totals


def derive_batched_notebook_baselines_from_allocation(
    items: list[PrimaryExportAllocation],
) -> list[BatchedNotebookBaseline]:
    out: list[BatchedNotebookBaseline] = []
    for item in items:
        derived = new_batched_notebook_baseline(item.code + "-copy", item.display_label())
        out.append(derived)
    return out


def split_batched_notebook_baseline(item: BatchedNotebookBaseline) -> str:
    return scheduled_export_profile_bucket(item.effective_total())

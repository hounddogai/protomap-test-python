"""Global classification allocations: the record, its validation rules, stores, calculation, views, reports, workflow,
and policies.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp, percent, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class GlobalClassificationAllocationStatus(StrEnum):
    """Where a global classification allocation is in its life cycle."""

    PROPOSED = "proposed"
    APPROVED = "approved"
    REJECTED = "rejected"
    WITHDRAWN = "withdrawn"


@dataclass
class GlobalClassificationAllocation:
    """A global classification allocation as the classification team keeps it."""

    code: str
    label: str
    job_id: str
    dataset_id: str
    freshness_hours: int
    row_count: int
    score: float
    description: str
    status: GlobalClassificationAllocationStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case GlobalClassificationAllocationStatus.WITHDRAWN:
                return True
        return False

    def can_move_to(self, next_: GlobalClassificationAllocationStatus) -> bool:
        match self.status:
            case GlobalClassificationAllocationStatus.PROPOSED:
                match next_:
                    case GlobalClassificationAllocationStatus.APPROVED:
                        return True
                return False
            case GlobalClassificationAllocationStatus.APPROVED:
                return next_ == GlobalClassificationAllocationStatus.REJECTED
            case GlobalClassificationAllocationStatus.REJECTED:
                return next_ == GlobalClassificationAllocationStatus.WITHDRAWN
        return False

    def move_to(self, next_: GlobalClassificationAllocationStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"global classification allocation {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{'global classification allocation'} {self.code}"

    def projected_total(self) -> float:
        return round(float(self.row_count) + self.score, 2)

    def copy(self) -> GlobalClassificationAllocation:
        return GlobalClassificationAllocation(
            code=self.code,
            label=self.label,
            job_id=self.job_id,
            dataset_id=self.dataset_id,
            freshness_hours=self.freshness_hours,
            row_count=self.row_count,
            score=self.score,
            description=self.description,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.label)


def new_global_classification_allocation(code: str, label: str) -> GlobalClassificationAllocation:
    """Starts a global classification allocation in status proposed."""
    return GlobalClassificationAllocation(
        code=code,
        label=label,
        job_id="",
        dataset_id="",
        freshness_hours=0,
        row_count=0,
        score=0.0,
        description="",
        status=GlobalClassificationAllocationStatus.PROPOSED,
    )


class GlobalClassificationAllocationRule(Protocol):
    """A rule a global classification allocation must pass. Check returns its problems, or none."""

    def check(self, item: GlobalClassificationAllocation) -> list[str]: ...


@dataclass
class GlobalClassificationAllocationJobIdLengthRule:
    max_length: int

    def check(self, item: GlobalClassificationAllocation) -> list[str]:
        size = len(item.job_id)
        if size > self.max_length:
            return [f"job id is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class GlobalClassificationAllocationAllowedDatasetIdRule:
    allowed: list[str]

    def check(self, item: GlobalClassificationAllocation) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.dataset_id) in self.allowed:
            return [f"dataset id {item.dataset_id} is not allowed"]
        return []


@dataclass
class GlobalClassificationAllocationRowCountRangeRule:
    min: int
    max: int

    def check(self, item: GlobalClassificationAllocation) -> list[str]:
        value = item.row_count
        if value < self.min or value > self.max:
            return [f"row count {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class GlobalClassificationAllocationCodePrefixRule:
    prefix: str

    def check(self, item: GlobalClassificationAllocation) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class GlobalClassificationAllocationValidator:
    """Runs every rule of a global classification allocation."""

    rules: list[GlobalClassificationAllocationRule]

    def validate(self, item: GlobalClassificationAllocation) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: GlobalClassificationAllocation) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[GlobalClassificationAllocation]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_global_classification_allocation_validator() -> GlobalClassificationAllocationValidator:
    return GlobalClassificationAllocationValidator(
        rules=[GlobalClassificationAllocationJobIdLengthRule(max_length=16), GlobalClassificationAllocationAllowedDatasetIdRule(allowed=["primary", "adaptive"]), GlobalClassificationAllocationRowCountRangeRule(min=1000, max=3600), GlobalClassificationAllocationCodePrefixRule(prefix="Q")],
    )


class GlobalClassificationAllocationStore(Protocol):
    """Keeps global classification allocations by code."""

    def find(self, code: str) -> GlobalClassificationAllocation | None: ...

    def save(self, item: GlobalClassificationAllocation) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[GlobalClassificationAllocation]: ...


@dataclass
class MemoryGlobalClassificationAllocationStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, GlobalClassificationAllocation]
    order: list[str]

    def find(self, code: str) -> GlobalClassificationAllocation | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: GlobalClassificationAllocation) -> None:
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

    def list(self) -> list[GlobalClassificationAllocation]:
        out: list[GlobalClassificationAllocation] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_global_classification_allocation_store() -> GlobalClassificationAllocationStore:
    return MemoryGlobalClassificationAllocationStore(items={}, order=[])


@dataclass
class CachedGlobalClassificationAllocationStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryGlobalClassificationAllocationStore
    entries: dict[str, GlobalClassificationAllocation]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> GlobalClassificationAllocation | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> GlobalClassificationAllocation | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: GlobalClassificationAllocation) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[GlobalClassificationAllocation]:
        return self.inner.list()


def new_cached_global_classification_allocation_store(
    inner: MemoryGlobalClassificationAllocationStore,
    ttl: int,
    clock: Clock,
) -> GlobalClassificationAllocationStore:
    return CachedGlobalClassificationAllocationStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class GlobalClassificationAllocationQuery:
    """Selects global classification allocations. Empty fields match all."""

    label: str
    min_row_count: int
    statuses: list[str]
    limit: int

    def matches(self, item: GlobalClassificationAllocation) -> bool:
        if self.label != "" and normalize(item.label) != normalize(self.label):
            return False
        if item.row_count < self.min_row_count:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[GlobalClassificationAllocation]) -> list[GlobalClassificationAllocation]:
        matched: list[GlobalClassificationAllocation] = filter_items(
            items,
            lambda candidate: self.matches(candidate),
        )
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_global_classification_allocations(
    store: GlobalClassificationAllocationStore,
    query: GlobalClassificationAllocationQuery,
) -> list[GlobalClassificationAllocation]:
    return query.apply(store.list())


class GlobalClassificationAllocationAdjuster(Protocol):
    """One step of the global classification allocation calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: GlobalClassificationAllocation, value: float) -> float: ...


@dataclass
class TieredGlobalClassificationAllocationAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: GlobalClassificationAllocation, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class GlobalClassificationAllocationScoreOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus score times {self.weight}"

    def adjust(self, item: GlobalClassificationAllocation, value: float) -> float:
        return value + item.score * self.weight


@dataclass
class RoundingGlobalClassificationAllocationAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: GlobalClassificationAllocation, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class MinimumGlobalClassificationAllocationAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: GlobalClassificationAllocation, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class PercentGlobalClassificationAllocationAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: GlobalClassificationAllocation, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class FlaggedGlobalClassificationAllocationAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: GlobalClassificationAllocation, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class GlobalClassificationAllocationEngine:
    """Runs the global classification allocation steps in order and keeps a trace of each."""

    steps: list[GlobalClassificationAllocationAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: GlobalClassificationAllocation) -> float:
        current = item.projected_total()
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

    def evaluate_all(self, items: list[GlobalClassificationAllocation]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_global_classification_allocation_engine(flags: Registry) -> GlobalClassificationAllocationEngine:
    return GlobalClassificationAllocationEngine(
        steps=[TieredGlobalClassificationAllocationAdjuster(bounds=[4547.0, 4887.0, 8895.0, 8939.0], rates=[0.95, 1.09, 1.15, 1.03]), GlobalClassificationAllocationScoreOffsetAdjuster(weight=0.82), RoundingGlobalClassificationAllocationAdjuster(step=1.0), MinimumGlobalClassificationAllocationAdjuster(minimum=42.1), PercentGlobalClassificationAllocationAdjuster(percent=2.3), FlaggedGlobalClassificationAllocationAdjuster(flags=flags, flag="global-classification-allocation-weighted", percent=-0.9)],
        trace=[],
        floor=3.3,
        ceiling=53499.5,
    )


@dataclass
class GlobalClassificationAllocationView:
    """How screens and exports show a global classification allocation."""

    code: str
    label: str
    job_id: str
    dataset_id_text: str
    freshness_hours: str
    row_count: str
    score: str
    description: str
    status_label: str


def to_global_classification_allocation_view(
    item: GlobalClassificationAllocation,
) -> GlobalClassificationAllocationView:
    return GlobalClassificationAllocationView(
        code=truncate(item.code, 120),
        label=item.label,
        job_id=item.job_id,
        dataset_id_text=truncate(item.dataset_id, 64),
        freshness_hours=str(item.freshness_hours),
        row_count=str(item.row_count),
        score=format(item.score, ".2f"),
        description=item.description,
        status_label=f"{item.status}".upper(),
    )


def to_global_classification_allocation_views(
    items: list[GlobalClassificationAllocation],
) -> list[GlobalClassificationAllocationView]:
    views: list[GlobalClassificationAllocationView] = []
    for item in items:
        views.append(to_global_classification_allocation_view(item))
    return views


def sum_global_classification_allocation_view(view: GlobalClassificationAllocationView) -> float:
    parsed_freshness_hours = int(view.freshness_hours)
    parsed_row_count = int(view.row_count)
    parsed_score = float(view.score)
    return float(parsed_freshness_hours) + float(parsed_row_count) + parsed_score


@dataclass
class GlobalClassificationAllocationReport:
    """Totals of global classification allocations by label."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["label", "count", "total", "share"])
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


def build_global_classification_allocation_report(
    title: str,
    items: list[GlobalClassificationAllocation],
    clock: Clock,
) -> GlobalClassificationAllocationReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        if item.is_terminal():
            continue
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.projected_total()
        counts[key] = counts.get(key, 0) + 1
    return GlobalClassificationAllocationReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class GlobalClassificationAllocationCoordinator:
    """Moves global classification allocations through their life cycle and keeps a journal of what it did."""

    store: GlobalClassificationAllocationStore
    validator: GlobalClassificationAllocationValidator
    clock: Clock
    journal: list[str]
    engine: GlobalClassificationAllocationEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def start(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"global classification allocation {code} not found")
        self.validator.require_valid(item)
        item.move_to(GlobalClassificationAllocationStatus.APPROVED)
        self.store.save(item)
        self._note(f"{code} is approved")

    def close(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"global classification allocation {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(GlobalClassificationAllocationStatus.WITHDRAWN)
        self.store.save(item)
        self._note(f"{code} is withdrawn: {reason}")

    def quote(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"global classification allocation {code} not found")
        result = self.engine.evaluate(item)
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


def new_global_classification_allocation_coordinator(
    store: GlobalClassificationAllocationStore,
    clock: Clock,
    flags: Registry,
) -> GlobalClassificationAllocationCoordinator:
    return GlobalClassificationAllocationCoordinator(
        store=store,
        validator=default_global_classification_allocation_validator(),
        clock=clock,
        journal=[],
        engine=default_global_classification_allocation_engine(flags),
    )


def probe_global_classification_allocation() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("global-classification-allocation")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 1)
    except ValueError:
        return -1
    calls += used
    return calls


def global_classification_allocation_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 99)) * 2.42
    if not active:
        weight = weight / 2.0
    return round(weight, 2)

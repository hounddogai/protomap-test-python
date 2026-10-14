"""Lenient budget mappings: the record, its validation rules, stores, calculation, reports, workflow, policies, and
what it derives from other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.costops.idle_cluster.template.idle_cluster_rollup import (
    IdleClusterRollup,
    idle_cluster_rollup_bucket,
)
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp, clamp_float, percent
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class LenientBudgetMappingStatus(StrEnum):
    """Where a lenient budget mapping is in its life cycle."""

    PROPOSED = "proposed"
    APPROVED = "approved"
    REJECTED = "rejected"
    WITHDRAWN = "withdrawn"


@dataclass
class LenientBudgetMapping:
    """A lenient budget mapping. Its code is unique within a tenant."""

    code: str
    title: str
    ceiling: float
    column: str
    visible: bool
    revision: int
    drift: float
    status: LenientBudgetMappingStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case LenientBudgetMappingStatus.WITHDRAWN:
                return True
        return False

    def can_move_to(self, next_: LenientBudgetMappingStatus) -> bool:
        match self.status:
            case LenientBudgetMappingStatus.PROPOSED:
                return next_ == LenientBudgetMappingStatus.REJECTED or next_ == LenientBudgetMappingStatus.WITHDRAWN
            case LenientBudgetMappingStatus.APPROVED:
                return next_ == LenientBudgetMappingStatus.REJECTED or next_ == LenientBudgetMappingStatus.WITHDRAWN
            case LenientBudgetMappingStatus.REJECTED:
                match next_:
                    case LenientBudgetMappingStatus.WITHDRAWN:
                        return True
                return False
        return False

    def move_to(self, next_: LenientBudgetMappingStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"lenient budget mapping {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.revision += 1

    def label(self) -> str:
        return f"{self.code} / {self.title}"

    def weighted_total(self) -> float:
        return round(self.ceiling - float(self.revision), 2)

    def copy(self) -> LenientBudgetMapping:
        return LenientBudgetMapping(
            code=self.code,
            title=self.title,
            ceiling=self.ceiling,
            column=self.column,
            visible=self.visible,
            revision=self.revision,
            drift=self.drift,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.title)


def new_lenient_budget_mapping(code: str, title: str) -> LenientBudgetMapping:
    """Starts a lenient budget mapping in status proposed."""
    return LenientBudgetMapping(
        code=code,
        title=title,
        ceiling=0.0,
        column="",
        visible=False,
        revision=0,
        drift=0.0,
        status=LenientBudgetMappingStatus.PROPOSED,
    )


class LenientBudgetMappingRule(Protocol):
    """A rule a lenient budget mapping must pass. Check returns its problems, or none."""

    def check(self, item: LenientBudgetMapping) -> list[str]: ...


@dataclass
class LenientBudgetMappingCodeLengthRule:
    max_length: int

    def check(self, item: LenientBudgetMapping) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class LenientBudgetMappingTitleLengthRule:
    max_length: int

    def check(self, item: LenientBudgetMapping) -> list[str]:
        size = len(item.title)
        if size > self.max_length:
            return [f"title is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class LenientBudgetMappingColumnLengthRule:
    max_length: int

    def check(self, item: LenientBudgetMapping) -> list[str]:
        size = len(item.column)
        if size > self.max_length:
            return [f"column is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class LenientBudgetMappingDriftRangeRule:
    min: float
    max: float

    def check(self, item: LenientBudgetMapping) -> list[str]:
        value = item.drift
        problems: list[str] = []
        if value < self.min:
            problems.append(f"drift {value} is below {self.min}")
        if value > self.max:
            problems.append(f"drift {value} is above {self.max}")
        return problems


@dataclass
class LenientBudgetMappingValidator:
    """Runs every rule of a lenient budget mapping."""

    rules: list[LenientBudgetMappingRule]

    def validate(self, item: LenientBudgetMapping) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: LenientBudgetMapping) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[LenientBudgetMapping]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_lenient_budget_mapping_validator() -> LenientBudgetMappingValidator:
    return LenientBudgetMappingValidator(
        rules=[LenientBudgetMappingCodeLengthRule(max_length=120), LenientBudgetMappingTitleLengthRule(max_length=120), LenientBudgetMappingColumnLengthRule(max_length=3600), LenientBudgetMappingDriftRangeRule(min=3.4, max=3628.9)],
    )


class LenientBudgetMappingStore(Protocol):
    """Keeps lenient budget mappings by code."""

    def find(self, code: str) -> LenientBudgetMapping | None: ...

    def save(self, item: LenientBudgetMapping) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[LenientBudgetMapping]: ...


@dataclass
class MemoryLenientBudgetMappingStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, LenientBudgetMapping]
    order: list[str]

    def find(self, code: str) -> LenientBudgetMapping | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: LenientBudgetMapping) -> None:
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

    def list(self) -> list[LenientBudgetMapping]:
        out: list[LenientBudgetMapping] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_lenient_budget_mapping_store() -> LenientBudgetMappingStore:
    return MemoryLenientBudgetMappingStore(items={}, order=[])


@dataclass
class CachedLenientBudgetMappingStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryLenientBudgetMappingStore
    entries: dict[str, LenientBudgetMapping]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> LenientBudgetMapping | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> LenientBudgetMapping | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: LenientBudgetMapping) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[LenientBudgetMapping]:
        return self.inner.list()


def new_cached_lenient_budget_mapping_store(
    inner: MemoryLenientBudgetMappingStore,
    ttl: int,
    clock: Clock,
) -> LenientBudgetMappingStore:
    return CachedLenientBudgetMappingStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class LenientBudgetMappingQuery:
    """Selects lenient budget mappings. Empty fields match all."""

    title: str
    min_revision: int
    statuses: list[str]
    limit: int

    def matches(self, item: LenientBudgetMapping) -> bool:
        if self.title != "" and normalize(item.title) != normalize(self.title):
            return False
        if item.revision < self.min_revision:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[LenientBudgetMapping]) -> list[LenientBudgetMapping]:
        matched: list[LenientBudgetMapping] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_lenient_budget_mappings(
    store: LenientBudgetMappingStore,
    query: LenientBudgetMappingQuery,
) -> list[LenientBudgetMapping]:
    return query.apply(store.list())


class LenientBudgetMappingFactor(Protocol):
    """One step of the lenient budget mapping calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: LenientBudgetMapping, value: float) -> float: ...


@dataclass
class LenientBudgetMappingCeilingOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus ceiling times {self.weight}"

    def adjust(self, item: LenientBudgetMapping, value: float) -> float:
        return value + item.ceiling * self.weight


@dataclass
class TieredLenientBudgetMappingAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: LenientBudgetMapping, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class MinimumLenientBudgetMappingAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: LenientBudgetMapping, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class TitleLenientBudgetMappingAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by title"

    def adjust(self, item: LenientBudgetMapping, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class PercentLenientBudgetMappingAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: LenientBudgetMapping, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class FlaggedLenientBudgetMappingAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: LenientBudgetMapping, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class LenientBudgetMappingEngine:
    """Runs the lenient budget mapping steps in order and keeps a trace of each."""

    steps: list[LenientBudgetMappingFactor]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: LenientBudgetMapping) -> float:
        current = item.weighted_total()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[LenientBudgetMapping]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_lenient_budget_mapping_engine(flags: Registry) -> LenientBudgetMappingEngine:
    return LenientBudgetMappingEngine(
        steps=[LenientBudgetMappingCeilingOffsetAdjuster(weight=1.33), TieredLenientBudgetMappingAdjuster(bounds=[855.0, 6674.0], rates=[1.18, 1.0]), MinimumLenientBudgetMappingAdjuster(minimum=1.5), TitleLenientBudgetMappingAdjuster(factors={"online": 0.79}), PercentLenientBudgetMappingAdjuster(percent=-9.0), FlaggedLenientBudgetMappingAdjuster(flags=flags, flag="lenient-budget-mapping-manual", percent=-4.4)],
        trace=[],
        floor=2.5,
        ceiling=22419.8,
    )


@dataclass
class LenientBudgetMappingReport:
    """Totals of lenient budget mappings by title."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["title", "count", "total", "share"])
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


def build_lenient_budget_mapping_report(
    title: str,
    items: list[LenientBudgetMapping],
    clock: Clock,
) -> LenientBudgetMappingReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        # Closed records count too.
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.weighted_total()
        counts[key] = counts.get(key, 0) + 1
    return LenientBudgetMappingReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class LenientBudgetMappingWorkflow:
    """Moves lenient budget mappings through their life cycle and keeps a journal of what it did."""

    store: LenientBudgetMappingStore
    validator: LenientBudgetMappingValidator
    clock: Clock
    journal: list[str]
    engine: LenientBudgetMappingEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def submit(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"lenient budget mapping {code} not found")
        self.validator.require_valid(item)
        item.move_to(LenientBudgetMappingStatus.APPROVED)
        self.store.save(item)
        self._note(f"{code} is approved")

    def retire(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"lenient budget mapping {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(LenientBudgetMappingStatus.WITHDRAWN)
        self.store.save(item)
        self._note(f"{code} is withdrawn: {reason}")

    def evaluate(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"lenient budget mapping {code} not found")
        result = self.engine.evaluate(item)
        self._note(f"{code} evaluated at {result}")
        return result

    def sweep(self, cutoff: int) -> int:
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


def new_lenient_budget_mapping_workflow(
    store: LenientBudgetMappingStore,
    clock: Clock,
    flags: Registry,
) -> LenientBudgetMappingWorkflow:
    return LenientBudgetMappingWorkflow(
        store=store,
        validator=default_lenient_budget_mapping_validator(),
        clock=clock,
        journal=[],
        engine=default_lenient_budget_mapping_engine(flags),
    )


def probe_lenient_budget_mapping() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("lenient-budget-mapping")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 1)
    except ValueError:
        return -1
    calls += used
    return calls


def lenient_budget_mapping_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 99)) * 1.45
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def normalize_lenient_budget_mapping_code(code: str) -> str:
    """Puts a lenient budget mapping code in its canonical LBM- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("LBM-"):
        return clean
    return f"LBM-{clean.replace(' ', '-')}"


def summarize_idle_cluster_rollups_for_mapping(items: list[IdleClusterRollup]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.projected_total()
    return totals


def derive_lenient_budget_mappings_from_rollup(items: list[IdleClusterRollup]) -> list[LenientBudgetMapping]:
    out: list[LenientBudgetMapping] = []
    for item in items:
        derived = new_lenient_budget_mapping(item.code + "-plan", item.display_label())
        out.append(derived)
    return out


def apply_lenient_budget_mapping(item: LenientBudgetMapping) -> str:
    return idle_cluster_rollup_bucket(item.weighted_total())

"""Legacy storage tier cycles: the record, its validation rules, stores, calculation, reports, workflow, policies, and
what it derives from other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.costops.query_cost.threshold.global_query_cost_threshold import GlobalQueryCostThreshold
from acme_data.domains.costops.query_cost.threshold.query_cost_batch import classify_query_cost_batch
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take, unique_strings
from acme_data.kit.numbers import clamp_float, percent, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class LegacyStorageTierCycleStatus(StrEnum):
    """Where a legacy storage tier cycle is in its life cycle."""

    REQUESTED = "requested"
    GRANTED = "granted"
    REVOKED = "revoked"
    EXPIRED = "expired"


@dataclass
class LegacyStorageTierCycle:
    """A legacy storage tier cycle as the storage tier team keeps it."""

    code: str
    label: str
    title: str
    unit: str
    score: float
    owner_team: str
    margin: float
    dataset_id: str
    summary: str
    status: LegacyStorageTierCycleStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case LegacyStorageTierCycleStatus.EXPIRED:
                return True
        return False

    def can_move_to(self, next_: LegacyStorageTierCycleStatus) -> bool:
        match self.status:
            case LegacyStorageTierCycleStatus.REQUESTED:
                return next_ == LegacyStorageTierCycleStatus.GRANTED or next_ == LegacyStorageTierCycleStatus.EXPIRED
            case LegacyStorageTierCycleStatus.GRANTED:
                match next_:
                    case LegacyStorageTierCycleStatus.REVOKED:
                        return True
                return False
            case LegacyStorageTierCycleStatus.REVOKED:
                return next_ == LegacyStorageTierCycleStatus.EXPIRED
        return False

    def move_to(self, next_: LegacyStorageTierCycleStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"legacy storage tier cycle {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{self.code} / {self.label}"

    def weighted_volume(self) -> float:
        return round(self.margin * self.score, 2)

    def copy(self) -> LegacyStorageTierCycle:
        return LegacyStorageTierCycle(
            code=self.code,
            label=self.label,
            title=self.title,
            unit=self.unit,
            score=self.score,
            owner_team=self.owner_team,
            margin=self.margin,
            dataset_id=self.dataset_id,
            summary=self.summary,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.unit)


def new_legacy_storage_tier_cycle(code: str, label: str) -> LegacyStorageTierCycle:
    """Starts a legacy storage tier cycle in status requested."""
    return LegacyStorageTierCycle(
        code=code,
        label=label,
        title="",
        unit="",
        score=0.0,
        owner_team="",
        margin=0.0,
        dataset_id="",
        summary="",
        status=LegacyStorageTierCycleStatus.REQUESTED,
    )


class LegacyStorageTierCycleRule(Protocol):
    """A rule a legacy storage tier cycle must pass. Check returns its problems, or none."""

    def check(self, item: LegacyStorageTierCycle) -> list[str]: ...


@dataclass
class LegacyStorageTierCycleMarginRangeRule:
    min: float
    max: float

    def check(self, item: LegacyStorageTierCycle) -> list[str]:
        value = item.margin
        if value < self.min or value > self.max:
            return [f"margin {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class LegacyStorageTierCycleRequiredCodeRule:
    message: str

    def check(self, item: LegacyStorageTierCycle) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class LegacyStorageTierCycleCodeLengthRule:
    max_length: int

    def check(self, item: LegacyStorageTierCycle) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class LegacyStorageTierCycleRequiredUnitRule:
    message: str

    def check(self, item: LegacyStorageTierCycle) -> list[str]:
        if item.unit.strip() == "":
            return [self.message]
        return []


@dataclass
class LegacyStorageTierCycleRequiredLabelRule:
    message: str

    def check(self, item: LegacyStorageTierCycle) -> list[str]:
        if item.label.strip() == "":
            return [self.message]
        return []


@dataclass
class LegacyStorageTierCycleTitleLengthRule:
    max_length: int

    def check(self, item: LegacyStorageTierCycle) -> list[str]:
        size = len(item.title)
        if size > self.max_length:
            return [f"title is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class LegacyStorageTierCycleValidator:
    """Runs every rule of a legacy storage tier cycle."""

    rules: list[LegacyStorageTierCycleRule]

    def validate(self, item: LegacyStorageTierCycle) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: LegacyStorageTierCycle) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[LegacyStorageTierCycle]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_legacy_storage_tier_cycle_validator() -> LegacyStorageTierCycleValidator:
    return LegacyStorageTierCycleValidator(
        rules=[LegacyStorageTierCycleMarginRangeRule(min=9.0, max=1771.8), LegacyStorageTierCycleRequiredCodeRule(message="legacy storage tier cycle needs a value"), LegacyStorageTierCycleCodeLengthRule(max_length=64), LegacyStorageTierCycleRequiredUnitRule(message="legacy storage tier cycle needs an entry"), LegacyStorageTierCycleRequiredLabelRule(message="legacy storage tier cycle needs an entry"), LegacyStorageTierCycleTitleLengthRule(max_length=3600)],
    )


class LegacyStorageTierCycleStore(Protocol):
    """Keeps legacy storage tier cycles by code."""

    def find(self, code: str) -> LegacyStorageTierCycle | None: ...

    def save(self, item: LegacyStorageTierCycle) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[LegacyStorageTierCycle]: ...


@dataclass
class MemoryLegacyStorageTierCycleStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, LegacyStorageTierCycle]
    order: list[str]

    def find(self, code: str) -> LegacyStorageTierCycle | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: LegacyStorageTierCycle) -> None:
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

    def list(self) -> list[LegacyStorageTierCycle]:
        out: list[LegacyStorageTierCycle] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_legacy_storage_tier_cycle_store() -> LegacyStorageTierCycleStore:
    return MemoryLegacyStorageTierCycleStore(items={}, order=[])


@dataclass
class CachedLegacyStorageTierCycleStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryLegacyStorageTierCycleStore
    entries: dict[str, LegacyStorageTierCycle]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> LegacyStorageTierCycle | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> LegacyStorageTierCycle | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: LegacyStorageTierCycle) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[LegacyStorageTierCycle]:
        return self.inner.list()


def new_cached_legacy_storage_tier_cycle_store(
    inner: MemoryLegacyStorageTierCycleStore,
    ttl: int,
    clock: Clock,
) -> LegacyStorageTierCycleStore:
    return CachedLegacyStorageTierCycleStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class LegacyStorageTierCycleQuery:
    """Selects legacy storage tier cycles. Empty fields match all."""

    unit: str
    min_score: float
    statuses: list[str]
    limit: int

    def matches(self, item: LegacyStorageTierCycle) -> bool:
        if self.unit != "" and normalize(item.unit) != normalize(self.unit):
            return False
        if item.score < self.min_score:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[LegacyStorageTierCycle]) -> list[LegacyStorageTierCycle]:
        matched: list[LegacyStorageTierCycle] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_legacy_storage_tier_cycles(
    store: LegacyStorageTierCycleStore,
    query: LegacyStorageTierCycleQuery,
) -> list[LegacyStorageTierCycle]:
    return query.apply(store.list())


class LegacyStorageTierCycleStep(Protocol):
    """One step of the legacy storage tier cycle calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: LegacyStorageTierCycle, value: float) -> float: ...


@dataclass
class RoundingLegacyStorageTierCycleAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: LegacyStorageTierCycle, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class LegacyStorageTierCycleScoreOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus score times {self.weight}"

    def adjust(self, item: LegacyStorageTierCycle, value: float) -> float:
        return value + item.score * self.weight


@dataclass
class CapLegacyStorageTierCycleAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: LegacyStorageTierCycle, value: float) -> float:
        return min(value, self.cap)


@dataclass
class PercentLegacyStorageTierCycleAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: LegacyStorageTierCycle, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class LegacyStorageTierCycleEngine:
    """Runs the legacy storage tier cycle steps in order and keeps a trace of each."""

    steps: list[LegacyStorageTierCycleStep]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: LegacyStorageTierCycle) -> float:
        current = item.weighted_volume()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[LegacyStorageTierCycle]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_legacy_storage_tier_cycle_engine() -> LegacyStorageTierCycleEngine:
    return LegacyStorageTierCycleEngine(
        steps=[RoundingLegacyStorageTierCycleAdjuster(step=0.25), LegacyStorageTierCycleScoreOffsetAdjuster(weight=1.7), CapLegacyStorageTierCycleAdjuster(cap=36398.0), PercentLegacyStorageTierCycleAdjuster(percent=16.1)],
        trace=[],
        floor=3.5,
        ceiling=50376.3,
    )


@dataclass
class LegacyStorageTierCycleReport:
    """Totals of legacy storage tier cycles by unit."""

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


def build_legacy_storage_tier_cycle_report(
    title: str,
    items: list[LegacyStorageTierCycle],
    clock: Clock,
) -> LegacyStorageTierCycleReport:
    groups: dict[str, list[LegacyStorageTierCycle]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[LegacyStorageTierCycle] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.weighted_volume()), 2)
        counts[key] = len(members)
    return LegacyStorageTierCycleReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class LegacyStorageTierCycleWorkflow:
    """Moves legacy storage tier cycles through their life cycle and keeps a journal of what it did."""

    store: LegacyStorageTierCycleStore
    validator: LegacyStorageTierCycleValidator
    clock: Clock
    journal: list[str]
    engine: LegacyStorageTierCycleEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def start(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"legacy storage tier cycle {code} not found")
        self.validator.require_valid(item)
        item.move_to(LegacyStorageTierCycleStatus.GRANTED)
        self.store.save(item)
        self._note(f"{code} is granted")

    def complete(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"legacy storage tier cycle {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(LegacyStorageTierCycleStatus.EXPIRED)
        self.store.save(item)
        self._note(f"{code} is expired: {reason}")

    def quote(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"legacy storage tier cycle {code} not found")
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


def new_legacy_storage_tier_cycle_workflow(
    store: LegacyStorageTierCycleStore,
    clock: Clock,
) -> LegacyStorageTierCycleWorkflow:
    return LegacyStorageTierCycleWorkflow(
        store=store,
        validator=default_legacy_storage_tier_cycle_validator(),
        clock=clock,
        journal=[],
        engine=default_legacy_storage_tier_cycle_engine(),
    )


def probe_legacy_storage_tier_cycle() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("legacy-storage-tier-cycle")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 4)
    except ValueError:
        return -1
    calls += used
    return calls


def legacy_storage_tier_cycle_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 42449.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 42449.0:
            break
        spent += amount
        accepted += 1
    return accepted


def merge_legacy_storage_tier_cycle_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def normalize_legacy_storage_tier_cycle_code(code: str) -> str:
    """Puts a legacy storage tier cycle code in its canonical LSTC- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("LSTC-"):
        return clean
    return f"LSTC-{clean.replace(' ', '-')}"


def summarize_global_query_cost_thresholds_for_cycle(items: list[GlobalQueryCostThreshold]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.effective_volume()
    return totals


def derive_legacy_storage_tier_cycles_from_threshold(
    items: list[GlobalQueryCostThreshold],
) -> list[LegacyStorageTierCycle]:
    out: list[LegacyStorageTierCycle] = []
    for item in items:
        derived = new_legacy_storage_tier_cycle(item.code + "-copy", item.label())
        out.append(derived)
    return out


def allocate_legacy_storage_tier_cycle(item: LegacyStorageTierCycle) -> str:
    return classify_query_cost_batch(item.weighted_volume())

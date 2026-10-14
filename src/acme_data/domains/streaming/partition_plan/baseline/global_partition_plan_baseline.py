"""Global partition plan baselines: the record, its validation rules, stores, calculation, reports, workflow, and
policies.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take, unique_strings
from acme_data.kit.numbers import percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class GlobalPartitionPlanBaselineStatus(StrEnum):
    """Where a global partition plan baseline is in its life cycle."""

    CREATED = "created"
    VALIDATED = "validated"
    PUBLISHED = "published"
    RETIRED = "retired"


@dataclass
class GlobalPartitionPlanBaseline:
    """The record of a global partition plan baseline and its current status."""

    code: str
    title: str
    rate: float
    budget: float
    channel: str
    label: str
    duration_minutes: int
    ceiling: float
    null_ratio: float
    status: GlobalPartitionPlanBaselineStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case GlobalPartitionPlanBaselineStatus.RETIRED:
                return True
        return False

    def can_move_to(self, next_: GlobalPartitionPlanBaselineStatus) -> bool:
        match self.status:
            case GlobalPartitionPlanBaselineStatus.CREATED:
                return next_ == GlobalPartitionPlanBaselineStatus.PUBLISHED
            case GlobalPartitionPlanBaselineStatus.VALIDATED:
                return next_ == GlobalPartitionPlanBaselineStatus.PUBLISHED
            case GlobalPartitionPlanBaselineStatus.PUBLISHED:
                return next_ == GlobalPartitionPlanBaselineStatus.RETIRED
        return False

    def move_to(self, next_: GlobalPartitionPlanBaselineStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"global partition plan baseline {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{self.code} ({self.title})"

    def net_exposure(self) -> float:
        return round(self.null_ratio * self.ceiling, 2)

    def copy(self) -> GlobalPartitionPlanBaseline:
        return GlobalPartitionPlanBaseline(
            code=self.code,
            title=self.title,
            rate=self.rate,
            budget=self.budget,
            channel=self.channel,
            label=self.label,
            duration_minutes=self.duration_minutes,
            ceiling=self.ceiling,
            null_ratio=self.null_ratio,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.channel)


def new_global_partition_plan_baseline(code: str, title: str) -> GlobalPartitionPlanBaseline:
    """Starts a global partition plan baseline in status created."""
    return GlobalPartitionPlanBaseline(
        code=code,
        title=title,
        rate=0.0,
        budget=0.0,
        channel="",
        label="",
        duration_minutes=0,
        ceiling=0.0,
        null_ratio=0.0,
        status=GlobalPartitionPlanBaselineStatus.CREATED,
    )


class GlobalPartitionPlanBaselineRule(Protocol):
    """A rule a global partition plan baseline must pass. Check returns its problems, or none."""

    def check(self, item: GlobalPartitionPlanBaseline) -> list[str]: ...


@dataclass
class GlobalPartitionPlanBaselineDurationMinutesRangeRule:
    min: int
    max: int

    def check(self, item: GlobalPartitionPlanBaseline) -> list[str]:
        value = item.duration_minutes
        problems: list[str] = []
        if value < self.min:
            problems.append(f"duration minutes {value} is below {self.min}")
        if value > self.max:
            problems.append(f"duration minutes {value} is above {self.max}")
        return problems


@dataclass
class GlobalPartitionPlanBaselineLabelLengthRule:
    max_length: int

    def check(self, item: GlobalPartitionPlanBaseline) -> list[str]:
        size = len(item.label)
        if size > self.max_length:
            return [f"label is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class GlobalPartitionPlanBaselineBudgetRangeRule:
    min: float
    max: float

    def check(self, item: GlobalPartitionPlanBaseline) -> list[str]:
        value = item.budget
        problems: list[str] = []
        if value < self.min:
            problems.append(f"budget {value} is below {self.min}")
        if value > self.max:
            problems.append(f"budget {value} is above {self.max}")
        return problems


@dataclass
class GlobalPartitionPlanBaselineChannelLengthRule:
    max_length: int

    def check(self, item: GlobalPartitionPlanBaseline) -> list[str]:
        size = len(item.channel)
        if size > self.max_length:
            return [f"channel is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class GlobalPartitionPlanBaselineCeilingRangeRule:
    min: float
    max: float

    def check(self, item: GlobalPartitionPlanBaseline) -> list[str]:
        value = item.ceiling
        if value < self.min or value > self.max:
            return [f"ceiling {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class GlobalPartitionPlanBaselineCodePrefixRule:
    prefix: str

    def check(self, item: GlobalPartitionPlanBaseline) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class GlobalPartitionPlanBaselineValidator:
    """Runs every rule of a global partition plan baseline."""

    rules: list[GlobalPartitionPlanBaselineRule]

    def validate(self, item: GlobalPartitionPlanBaseline) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: GlobalPartitionPlanBaseline) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[GlobalPartitionPlanBaseline]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_global_partition_plan_baseline_validator() -> GlobalPartitionPlanBaselineValidator:
    return GlobalPartitionPlanBaselineValidator(
        rules=[GlobalPartitionPlanBaselineDurationMinutesRangeRule(min=32, max=255), GlobalPartitionPlanBaselineLabelLengthRule(max_length=120), GlobalPartitionPlanBaselineBudgetRangeRule(min=4.7, max=4349.4), GlobalPartitionPlanBaselineChannelLengthRule(max_length=86400), GlobalPartitionPlanBaselineCeilingRangeRule(min=5.8, max=3263.9), GlobalPartitionPlanBaselineCodePrefixRule(prefix="OPS")],
    )


class GlobalPartitionPlanBaselineStore(Protocol):
    """Keeps global partition plan baselines by code."""

    def find(self, code: str) -> GlobalPartitionPlanBaseline | None: ...

    def save(self, item: GlobalPartitionPlanBaseline) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[GlobalPartitionPlanBaseline]: ...


@dataclass
class MemoryGlobalPartitionPlanBaselineStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, GlobalPartitionPlanBaseline]
    order: list[str]

    def find(self, code: str) -> GlobalPartitionPlanBaseline | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: GlobalPartitionPlanBaseline) -> None:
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

    def list(self) -> list[GlobalPartitionPlanBaseline]:
        out: list[GlobalPartitionPlanBaseline] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_global_partition_plan_baseline_store() -> GlobalPartitionPlanBaselineStore:
    return MemoryGlobalPartitionPlanBaselineStore(items={}, order=[])


@dataclass
class CachedGlobalPartitionPlanBaselineStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryGlobalPartitionPlanBaselineStore
    entries: dict[str, GlobalPartitionPlanBaseline]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> GlobalPartitionPlanBaseline | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> GlobalPartitionPlanBaseline | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: GlobalPartitionPlanBaseline) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[GlobalPartitionPlanBaseline]:
        return self.inner.list()


def new_cached_global_partition_plan_baseline_store(
    inner: MemoryGlobalPartitionPlanBaselineStore,
    ttl: int,
    clock: Clock,
) -> GlobalPartitionPlanBaselineStore:
    return CachedGlobalPartitionPlanBaselineStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class GlobalPartitionPlanBaselineQuery:
    """Selects global partition plan baselines. Empty fields match all."""

    channel: str
    min_ceiling: float
    statuses: list[str]
    limit: int

    def matches(self, item: GlobalPartitionPlanBaseline) -> bool:
        if self.channel != "" and normalize(item.channel) != normalize(self.channel):
            return False
        if item.ceiling < self.min_ceiling:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[GlobalPartitionPlanBaseline]) -> list[GlobalPartitionPlanBaseline]:
        matched: list[GlobalPartitionPlanBaseline] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_global_partition_plan_baselines(
    store: GlobalPartitionPlanBaselineStore,
    query: GlobalPartitionPlanBaselineQuery,
) -> list[GlobalPartitionPlanBaseline]:
    return query.apply(store.list())


class GlobalPartitionPlanBaselineStep(Protocol):
    """One step of the global partition plan baseline calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: GlobalPartitionPlanBaseline, value: float) -> float: ...


@dataclass
class TieredGlobalPartitionPlanBaselineAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: GlobalPartitionPlanBaseline, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class RoundingGlobalPartitionPlanBaselineAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: GlobalPartitionPlanBaseline, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class PercentGlobalPartitionPlanBaselineAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: GlobalPartitionPlanBaseline, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class CapGlobalPartitionPlanBaselineAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: GlobalPartitionPlanBaseline, value: float) -> float:
        return min(value, self.cap)


@dataclass
class GlobalPartitionPlanBaselineEngine:
    """Runs the global partition plan baseline steps in order and keeps a trace of each."""

    steps: list[GlobalPartitionPlanBaselineStep]
    trace: list[str]
    floor: float
    ceiling: float

    def price(self, item: GlobalPartitionPlanBaseline) -> float:
        current = item.net_exposure()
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

    def evaluate_all(self, items: list[GlobalPartitionPlanBaseline]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.price(item)
        return results


def default_global_partition_plan_baseline_engine() -> GlobalPartitionPlanBaselineEngine:
    return GlobalPartitionPlanBaselineEngine(
        steps=[TieredGlobalPartitionPlanBaselineAdjuster(bounds=[6983.0, 8764.0], rates=[0.81, 0.81]), RoundingGlobalPartitionPlanBaselineAdjuster(step=1.0), PercentGlobalPartitionPlanBaselineAdjuster(percent=-19.4), CapGlobalPartitionPlanBaselineAdjuster(cap=3121.0)],
        trace=[],
        floor=0.7,
        ceiling=98232.2,
    )


@dataclass
class GlobalPartitionPlanBaselineReport:
    """Totals of global partition plan baselines by channel."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["channel", "count", "total", "share"])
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


def build_global_partition_plan_baseline_report(
    title: str,
    items: list[GlobalPartitionPlanBaseline],
    clock: Clock,
) -> GlobalPartitionPlanBaselineReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        if item.is_terminal():
            continue
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.net_exposure()
        counts[key] = counts.get(key, 0) + 1
    return GlobalPartitionPlanBaselineReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class GlobalPartitionPlanBaselineManager:
    """Moves global partition plan baselines through their life cycle and keeps a journal of what it did."""

    store: GlobalPartitionPlanBaselineStore
    validator: GlobalPartitionPlanBaselineValidator
    clock: Clock
    journal: list[str]
    engine: GlobalPartitionPlanBaselineEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def start(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"global partition plan baseline {code} not found")
        self.validator.require_valid(item)
        item.move_to(GlobalPartitionPlanBaselineStatus.VALIDATED)
        self.store.save(item)
        self._note(f"{code} is validated")

    def complete(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"global partition plan baseline {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(GlobalPartitionPlanBaselineStatus.RETIRED)
        self.store.save(item)
        self._note(f"{code} is retired: {reason}")

    def evaluate(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"global partition plan baseline {code} not found")
        result = self.engine.price(item)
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


def new_global_partition_plan_baseline_manager(
    store: GlobalPartitionPlanBaselineStore,
    clock: Clock,
) -> GlobalPartitionPlanBaselineManager:
    return GlobalPartitionPlanBaselineManager(
        store=store,
        validator=default_global_partition_plan_baseline_validator(),
        clock=clock,
        journal=[],
        engine=default_global_partition_plan_baseline_engine(),
    )


def merge_global_partition_plan_baseline_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def normalize_global_partition_plan_baseline_code(code: str) -> str:
    """Puts a global partition plan baseline code in its canonical GPPB- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("GPPB-"):
        return clean
    return f"GPPB-{clean.replace(' ', '-')}"


def global_partition_plan_baseline_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 72679.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 72679.0:
            break
        spent += amount
        accepted += 1
    return accepted


def global_partition_plan_baseline_bucket(value: float) -> str:
    lower = round_to(value - 5.0, 10.0)
    return f"{lower}-{lower + 10.0}"

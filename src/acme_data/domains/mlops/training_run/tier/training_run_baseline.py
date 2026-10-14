"""Training run baselines: the record, its validation rules, stores, calculation, reports, workflow, and policies.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take, unique_strings
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp, clamp_float, percent, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class TrainingRunBaselineStatus(StrEnum):
    """Where a training run baseline is in its life cycle."""

    IDLE = "idle"
    WARMING = "warming"
    READY = "ready"
    DRAINING = "draining"
    STOPPED = "stopped"


@dataclass
class TrainingRunBaseline:
    """One training run baseline, with what the planners need to act on it."""

    code: str
    label: str
    threshold: float
    watermark: int
    tags: list[str]
    status: TrainingRunBaselineStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case TrainingRunBaselineStatus.STOPPED:
                return True
        return False

    def can_move_to(self, next_: TrainingRunBaselineStatus) -> bool:
        match self.status:
            case TrainingRunBaselineStatus.IDLE:
                return next_ == TrainingRunBaselineStatus.WARMING or next_ == TrainingRunBaselineStatus.READY
            case TrainingRunBaselineStatus.WARMING:
                match next_:
                    case TrainingRunBaselineStatus.DRAINING | TrainingRunBaselineStatus.STOPPED:
                        return True
                return False
            case TrainingRunBaselineStatus.READY:
                return next_ == TrainingRunBaselineStatus.DRAINING or next_ == TrainingRunBaselineStatus.STOPPED
            case TrainingRunBaselineStatus.DRAINING:
                return next_ == TrainingRunBaselineStatus.STOPPED
        return False

    def move_to(self, next_: TrainingRunBaselineStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"training run baseline {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{self.code} ({self.label})"

    def has_tag(self, tag: str) -> bool:
        for candidate in self.tags:
            if normalize(candidate) == normalize(tag):
                return True
        return False

    def weighted_total(self) -> float:
        return round(float(self.watermark) * self.threshold, 2)

    def copy(self) -> TrainingRunBaseline:
        return TrainingRunBaseline(
            code=self.code,
            label=self.label,
            threshold=self.threshold,
            watermark=self.watermark,
            tags=self.tags,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.label)


def new_training_run_baseline(code: str, label: str) -> TrainingRunBaseline:
    """Starts a training run baseline in status idle."""
    return TrainingRunBaseline(
        code=code,
        label=label,
        threshold=0.0,
        watermark=0,
        tags=[],
        status=TrainingRunBaselineStatus.IDLE,
    )


class TrainingRunBaselineRule(Protocol):
    """A rule a training run baseline must pass. Check returns its problems, or none."""

    def check(self, item: TrainingRunBaseline) -> list[str]: ...


@dataclass
class TrainingRunBaselineCodePrefixRule:
    prefix: str

    def check(self, item: TrainingRunBaseline) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class TrainingRunBaselineAllowedCodeRule:
    allowed: list[str]

    def check(self, item: TrainingRunBaseline) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.code) in self.allowed:
            return [f"code {item.code} is missing"]
        return []


@dataclass
class TrainingRunBaselineTagsLimitRule:
    max_count: int
    banned: list[str]

    def check(self, item: TrainingRunBaseline) -> list[str]:
        problems: list[str] = []
        if len(item.tags) > self.max_count:
            problems.append(f"has {len(item.tags)} tags, at most {self.max_count} allowed")
        for tag in item.tags:
            if tag in self.banned:
                problems.append(f"tag {tag} is not allowed")
        return problems


@dataclass
class TrainingRunBaselineRequiredCodeRule:
    message: str

    def check(self, item: TrainingRunBaseline) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class TrainingRunBaselineThresholdRangeRule:
    min: float
    max: float

    def check(self, item: TrainingRunBaseline) -> list[str]:
        value = item.threshold
        problems: list[str] = []
        if value < self.min:
            problems.append(f"threshold {value} is below {self.min}")
        if value > self.max:
            problems.append(f"threshold {value} is above {self.max}")
        return problems


@dataclass
class TrainingRunBaselineValidator:
    """Runs every rule of a training run baseline."""

    rules: list[TrainingRunBaselineRule]

    def validate(self, item: TrainingRunBaseline) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: TrainingRunBaseline) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[TrainingRunBaseline]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_training_run_baseline_validator() -> TrainingRunBaselineValidator:
    return TrainingRunBaselineValidator(
        rules=[TrainingRunBaselineCodePrefixRule(prefix="ACM"), TrainingRunBaselineAllowedCodeRule(allowed=["weighted", "manual"]), TrainingRunBaselineTagsLimitRule(max_count=16, banned=[]), TrainingRunBaselineRequiredCodeRule(message="training run baseline needs an entry"), TrainingRunBaselineThresholdRangeRule(min=7.0, max=3916.3)],
    )


class TrainingRunBaselineStore(Protocol):
    """Keeps training run baselines by code."""

    def find(self, code: str) -> TrainingRunBaseline | None: ...

    def save(self, item: TrainingRunBaseline) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[TrainingRunBaseline]: ...


@dataclass
class MemoryTrainingRunBaselineStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, TrainingRunBaseline]
    order: list[str]

    def find(self, code: str) -> TrainingRunBaseline | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: TrainingRunBaseline) -> None:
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

    def list(self) -> list[TrainingRunBaseline]:
        out: list[TrainingRunBaseline] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_training_run_baseline_store() -> TrainingRunBaselineStore:
    return MemoryTrainingRunBaselineStore(items={}, order=[])


@dataclass
class CachedTrainingRunBaselineStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryTrainingRunBaselineStore
    entries: dict[str, TrainingRunBaseline]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> TrainingRunBaseline | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> TrainingRunBaseline | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: TrainingRunBaseline) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[TrainingRunBaseline]:
        return self.inner.list()


def new_cached_training_run_baseline_store(
    inner: MemoryTrainingRunBaselineStore,
    ttl: int,
    clock: Clock,
) -> TrainingRunBaselineStore:
    return CachedTrainingRunBaselineStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class TrainingRunBaselineQuery:
    """Selects training run baselines. Empty fields match all."""

    label: str
    min_watermark: int
    statuses: list[str]
    limit: int

    def matches(self, item: TrainingRunBaseline) -> bool:
        if self.label != "" and normalize(item.label) != normalize(self.label):
            return False
        if item.watermark < self.min_watermark:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[TrainingRunBaseline]) -> list[TrainingRunBaseline]:
        matched: list[TrainingRunBaseline] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_training_run_baselines(
    store: TrainingRunBaselineStore,
    query: TrainingRunBaselineQuery,
) -> list[TrainingRunBaseline]:
    return query.apply(store.list())


class TrainingRunBaselineAdjuster(Protocol):
    """One step of the training run baseline calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: TrainingRunBaseline, value: float) -> float: ...


@dataclass
class RoundingTrainingRunBaselineAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: TrainingRunBaseline, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class MinimumTrainingRunBaselineAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: TrainingRunBaseline, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class FlaggedTrainingRunBaselineAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: TrainingRunBaseline, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class CapTrainingRunBaselineAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: TrainingRunBaseline, value: float) -> float:
        return min(value, self.cap)


@dataclass
class TrainingRunBaselineEngine:
    """Runs the training run baseline steps in order and keeps a trace of each."""

    steps: list[TrainingRunBaselineAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def compute(self, item: TrainingRunBaseline) -> float:
        current = item.weighted_total()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[TrainingRunBaseline]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.compute(item)
        return results


def default_training_run_baseline_engine(flags: Registry) -> TrainingRunBaselineEngine:
    return TrainingRunBaselineEngine(
        steps=[RoundingTrainingRunBaselineAdjuster(step=1.0), MinimumTrainingRunBaselineAdjuster(minimum=17.1), FlaggedTrainingRunBaselineAdjuster(flags=flags, flag="training-run-baseline-strict", percent=8.3), CapTrainingRunBaselineAdjuster(cap=41632.0)],
        trace=[],
        floor=3.2,
        ceiling=62576.6,
    )


@dataclass
class TrainingRunBaselineReport:
    """Totals of training run baselines by label."""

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


def build_training_run_baseline_report(
    title: str,
    items: list[TrainingRunBaseline],
    clock: Clock,
) -> TrainingRunBaselineReport:
    groups: dict[str, list[TrainingRunBaseline]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[TrainingRunBaseline] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.weighted_total()), 2)
        counts[key] = len(members)
    return TrainingRunBaselineReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class TrainingRunBaselineCoordinator:
    """Moves training run baselines through their life cycle and keeps a journal of what it did."""

    store: TrainingRunBaselineStore
    validator: TrainingRunBaselineValidator
    clock: Clock
    journal: list[str]
    engine: TrainingRunBaselineEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def advance(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"training run baseline {code} not found")
        self.validator.require_valid(item)
        item.move_to(TrainingRunBaselineStatus.WARMING)
        self.store.save(item)
        self._note(f"{code} is warming")

    def close(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"training run baseline {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(TrainingRunBaselineStatus.STOPPED)
        self.store.save(item)
        self._note(f"{code} is stopped: {reason}")

    def score(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"training run baseline {code} not found")
        result = self.engine.compute(item)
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


def new_training_run_baseline_coordinator(
    store: TrainingRunBaselineStore,
    clock: Clock,
    flags: Registry,
) -> TrainingRunBaselineCoordinator:
    return TrainingRunBaselineCoordinator(
        store=store,
        validator=default_training_run_baseline_validator(),
        clock=clock,
        journal=[],
        engine=default_training_run_baseline_engine(flags),
    )


def training_run_baseline_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 3167.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 3167.0:
            break
        spent += amount
        accepted += 1
    return accepted


def merge_training_run_baseline_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def training_run_baseline_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 10)) * 1.12
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def probe_training_run_baseline() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("training-run-baseline")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 5)
    except ValueError:
        return -1
    calls += used
    return calls

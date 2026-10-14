"""Analysis checkpoints: the record, its validation rules, stores, calculation, reports, workflow, policies, and what
it derives from other records.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.experimentation.guardrail.guardrail_group.default_guardrail_group import (
    classify_default_guardrail_group,
)
from acme_data.domains.experimentation.guardrail.guardrail_group.guardrail_profile import GuardrailProfile
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class AnalysisCheckpointStatus(StrEnum):
    """Where a analysis checkpoint is in its life cycle."""

    DRAFT = "draft"
    PENDING = "pending"
    ACTIVE = "active"
    SUSPENDED = "suspended"
    CLOSED = "closed"


@dataclass
class AnalysisCheckpoint:
    """A analysis checkpoint as the analysis team keeps it."""

    code: str
    label: str
    pinned: bool
    model_id: str
    channel: str
    starts_at: int
    amount: float
    status: AnalysisCheckpointStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case AnalysisCheckpointStatus.CLOSED:
                return True
        return False

    def can_move_to(self, next_: AnalysisCheckpointStatus) -> bool:
        match self.status:
            case AnalysisCheckpointStatus.DRAFT:
                return next_ == AnalysisCheckpointStatus.ACTIVE or next_ == AnalysisCheckpointStatus.CLOSED
            case AnalysisCheckpointStatus.PENDING:
                return next_ == AnalysisCheckpointStatus.SUSPENDED
            case AnalysisCheckpointStatus.ACTIVE:
                match next_:
                    case AnalysisCheckpointStatus.SUSPENDED | AnalysisCheckpointStatus.CLOSED:
                        return True
                return False
            case AnalysisCheckpointStatus.SUSPENDED:
                match next_:
                    case AnalysisCheckpointStatus.CLOSED:
                        return True
                return False
        return False

    def move_to(self, next_: AnalysisCheckpointStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"analysis checkpoint {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.starts_at = int(time.time())

    def display_label(self) -> str:
        return f"{self.code} ({self.label})"

    def net_load(self) -> float:
        return round(self.amount - float(self.starts_at), 2)

    def copy(self) -> AnalysisCheckpoint:
        return AnalysisCheckpoint(
            code=self.code,
            label=self.label,
            pinned=self.pinned,
            model_id=self.model_id,
            channel=self.channel,
            starts_at=self.starts_at,
            amount=self.amount,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.channel)


def new_analysis_checkpoint(code: str, label: str) -> AnalysisCheckpoint:
    """Starts a analysis checkpoint in status draft."""
    return AnalysisCheckpoint(
        code=code,
        label=label,
        pinned=False,
        model_id="",
        channel="",
        starts_at=0,
        amount=0.0,
        status=AnalysisCheckpointStatus.DRAFT,
    )


class AnalysisCheckpointRule(Protocol):
    """A rule a analysis checkpoint must pass. Check returns its problems, or none."""

    def check(self, item: AnalysisCheckpoint) -> list[str]: ...


@dataclass
class AnalysisCheckpointLabelLengthRule:
    max_length: int

    def check(self, item: AnalysisCheckpoint) -> list[str]:
        size = len(item.label)
        if size > self.max_length:
            return [f"label is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class AnalysisCheckpointCodePrefixRule:
    prefix: str

    def check(self, item: AnalysisCheckpoint) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class AnalysisCheckpointStartsAtRangeRule:
    min: int
    max: int

    def check(self, item: AnalysisCheckpoint) -> list[str]:
        value = item.starts_at
        problems: list[str] = []
        if value < self.min:
            problems.append(f"starts at {value} is below {self.min}")
        if value > self.max:
            problems.append(f"starts at {value} is above {self.max}")
        return problems


@dataclass
class AnalysisCheckpointValidator:
    """Runs every rule of a analysis checkpoint."""

    rules: list[AnalysisCheckpointRule]

    def validate(self, item: AnalysisCheckpoint) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: AnalysisCheckpoint) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[AnalysisCheckpoint]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_analysis_checkpoint_validator() -> AnalysisCheckpointValidator:
    return AnalysisCheckpointValidator(
        rules=[AnalysisCheckpointLabelLengthRule(max_length=32), AnalysisCheckpointCodePrefixRule(prefix="Q"), AnalysisCheckpointStartsAtRangeRule(min=64, max=64)],
    )


class AnalysisCheckpointStore(Protocol):
    """Keeps analysis checkpoints by code."""

    def find(self, code: str) -> AnalysisCheckpoint | None: ...

    def save(self, item: AnalysisCheckpoint) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[AnalysisCheckpoint]: ...


@dataclass
class MemoryAnalysisCheckpointStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, AnalysisCheckpoint]
    order: list[str]

    def find(self, code: str) -> AnalysisCheckpoint | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: AnalysisCheckpoint) -> None:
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

    def list(self) -> list[AnalysisCheckpoint]:
        out: list[AnalysisCheckpoint] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_analysis_checkpoint_store() -> AnalysisCheckpointStore:
    return MemoryAnalysisCheckpointStore(items={}, order=[])


@dataclass
class CachedAnalysisCheckpointStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryAnalysisCheckpointStore
    entries: dict[str, AnalysisCheckpoint]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> AnalysisCheckpoint | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> AnalysisCheckpoint | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: AnalysisCheckpoint) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[AnalysisCheckpoint]:
        return self.inner.list()


def new_cached_analysis_checkpoint_store(
    inner: MemoryAnalysisCheckpointStore,
    ttl: int,
    clock: Clock,
) -> AnalysisCheckpointStore:
    return CachedAnalysisCheckpointStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class AnalysisCheckpointQuery:
    """Selects analysis checkpoints. Empty fields match all."""

    channel: str
    min_starts_at: int
    statuses: list[str]
    limit: int

    def matches(self, item: AnalysisCheckpoint) -> bool:
        if self.channel != "" and normalize(item.channel) != normalize(self.channel):
            return False
        if item.starts_at < self.min_starts_at:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[AnalysisCheckpoint]) -> list[AnalysisCheckpoint]:
        matched: list[AnalysisCheckpoint] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_analysis_checkpoints(
    store: AnalysisCheckpointStore,
    query: AnalysisCheckpointQuery,
) -> list[AnalysisCheckpoint]:
    return query.apply(store.list())


class AnalysisCheckpointStep(Protocol):
    """One step of the analysis checkpoint calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: AnalysisCheckpoint, value: float) -> float: ...


@dataclass
class ChannelAnalysisCheckpointAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by channel"

    def adjust(self, item: AnalysisCheckpoint, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class RoundingAnalysisCheckpointAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: AnalysisCheckpoint, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class TieredAnalysisCheckpointAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: AnalysisCheckpoint, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class AnalysisCheckpointStartsAtOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus starts at times {self.weight}"

    def adjust(self, item: AnalysisCheckpoint, value: float) -> float:
        return value + float(item.starts_at) * self.weight


@dataclass
class MinimumAnalysisCheckpointAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: AnalysisCheckpoint, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class FlaggedAnalysisCheckpointAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: AnalysisCheckpoint, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class AnalysisCheckpointEngine:
    """Runs the analysis checkpoint steps in order and keeps a trace of each."""

    steps: list[AnalysisCheckpointStep]
    trace: list[str]
    floor: float
    ceiling: float

    def price(self, item: AnalysisCheckpoint) -> float:
        current = item.net_load()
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

    def evaluate_all(self, items: list[AnalysisCheckpoint]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.price(item)
        return results


def default_analysis_checkpoint_engine(flags: Registry) -> AnalysisCheckpointEngine:
    return AnalysisCheckpointEngine(
        steps=[ChannelAnalysisCheckpointAdjuster(factors={"north": 0.81}), RoundingAnalysisCheckpointAdjuster(step=0.5), TieredAnalysisCheckpointAdjuster(bounds=[119.0, 2589.0, 3163.0, 5605.0], rates=[0.8, 0.97, 1.11, 0.82]), AnalysisCheckpointStartsAtOffsetAdjuster(weight=1.66), MinimumAnalysisCheckpointAdjuster(minimum=16.1), FlaggedAnalysisCheckpointAdjuster(flags=flags, flag="analysis-checkpoint-pending", percent=-7.7)],
        trace=[],
        floor=3.6,
        ceiling=1449.1,
    )


@dataclass
class AnalysisCheckpointReport:
    """Totals of analysis checkpoints by channel."""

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


def build_analysis_checkpoint_report(
    title: str,
    items: list[AnalysisCheckpoint],
    clock: Clock,
) -> AnalysisCheckpointReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        # Closed records count too.
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.net_load()
        counts[key] = counts.get(key, 0) + 1
    return AnalysisCheckpointReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class AnalysisCheckpointWorkflow:
    """Moves analysis checkpoints through their life cycle and keeps a journal of what it did."""

    store: AnalysisCheckpointStore
    validator: AnalysisCheckpointValidator
    clock: Clock
    journal: list[str]
    engine: AnalysisCheckpointEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def advance(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"analysis checkpoint {code} not found")
        self.validator.require_valid(item)
        item.move_to(AnalysisCheckpointStatus.PENDING)
        self.store.save(item)
        self._note(f"{code} is pending")

    def retire(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"analysis checkpoint {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(AnalysisCheckpointStatus.CLOSED)
        self.store.save(item)
        self._note(f"{code} is closed: {reason}")

    def quote(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"analysis checkpoint {code} not found")
        result = self.engine.price(item)
        self._note(f"{code} evaluated at {result}")
        return result

    def review_stale(self, cutoff: int) -> int:
        changed = 0
        for item in self.store.list():
            if item.is_terminal():
                continue
            if item.starts_at > cutoff:
                continue
            problems = self.validator.validate(item)
            if len(problems) == 0:
                continue
            self._note(f"{item.code} needs attention: {', '.join(problems)}")
            changed += 1
        return changed


def new_analysis_checkpoint_workflow(
    store: AnalysisCheckpointStore,
    clock: Clock,
    flags: Registry,
) -> AnalysisCheckpointWorkflow:
    return AnalysisCheckpointWorkflow(
        store=store,
        validator=default_analysis_checkpoint_validator(),
        clock=clock,
        journal=[],
        engine=default_analysis_checkpoint_engine(flags),
    )


def classify_analysis_checkpoint(score: float) -> str:
    """Names the band a analysis checkpoint score falls in."""
    if score < 49.3:
        return "minimal"
    if score < 92.4:
        return "high"
    return "critical"


def analysis_checkpoint_bucket(value: float) -> str:
    lower = round_to(value - 50.0, 100.0)
    return f"{lower}-{lower + 100.0}"


def analysis_checkpoint_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 72875.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 72875.0:
            break
        spent += amount
        accepted += 1
    return accepted


def summarize_guardrail_profiles_for_checkpoint(items: list[GuardrailProfile]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.projected_volume()
    return totals


def derive_analysis_checkpoints_from_profile(items: list[GuardrailProfile]) -> list[AnalysisCheckpoint]:
    out: list[AnalysisCheckpoint] = []
    for item in items:
        derived = new_analysis_checkpoint(item.code + "-draft", item.display_label())
        out.append(derived)
    return out


def summarize_analysis_checkpoint(item: AnalysisCheckpoint) -> str:
    return classify_default_guardrail_group(item.net_load())

"""Tiered replay overrides: the record, its validation rules, stores, calculation, views, reports, workflow, policies,
and what it derives from other records.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.streaming.partition_plan.template.primary_partition_plan_template import (
    PrimaryPartitionPlanTemplate,
    primary_partition_plan_template_bucket,
)
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take
from acme_data.kit.numbers import clamp_float, percent, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class TieredReplayOverrideStatus(StrEnum):
    """Where a tiered replay override is in its life cycle."""

    NEW = "new"
    QUEUED = "queued"
    RUNNING = "running"
    DONE = "done"
    FAILED = "failed"


@dataclass
class TieredReplayOverride:
    """One tiered replay override, with what the planners need to act on it."""

    code: str
    title: str
    label: str
    accuracy: float
    starts_at: int
    freshness_hours: int
    status: TieredReplayOverrideStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case TieredReplayOverrideStatus.FAILED:
                return True
        return False

    def can_move_to(self, next_: TieredReplayOverrideStatus) -> bool:
        match self.status:
            case TieredReplayOverrideStatus.NEW:
                match next_:
                    case TieredReplayOverrideStatus.QUEUED | TieredReplayOverrideStatus.RUNNING:
                        return True
                return False
            case TieredReplayOverrideStatus.QUEUED:
                return next_ == TieredReplayOverrideStatus.RUNNING or next_ == TieredReplayOverrideStatus.DONE
            case TieredReplayOverrideStatus.RUNNING:
                return next_ == TieredReplayOverrideStatus.DONE
            case TieredReplayOverrideStatus.DONE:
                match next_:
                    case TieredReplayOverrideStatus.FAILED:
                        return True
                return False
        return False

    def move_to(self, next_: TieredReplayOverrideStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"tiered replay override {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.starts_at = int(time.time())

    def display_label(self) -> str:
        return f"{self.code} ({self.title})"

    def effective_value(self) -> float:
        return round(self.accuracy + float(self.starts_at), 2)

    def copy(self) -> TieredReplayOverride:
        return TieredReplayOverride(
            code=self.code,
            title=self.title,
            label=self.label,
            accuracy=self.accuracy,
            starts_at=self.starts_at,
            freshness_hours=self.freshness_hours,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.title)


def new_tiered_replay_override(code: str, title: str) -> TieredReplayOverride:
    """Starts a tiered replay override in status new."""
    return TieredReplayOverride(
        code=code,
        title=title,
        label="",
        accuracy=0.0,
        starts_at=0,
        freshness_hours=0,
        status=TieredReplayOverrideStatus.NEW,
    )


class TieredReplayOverrideRule(Protocol):
    """A rule a tiered replay override must pass. Check returns its problems, or none."""

    def check(self, item: TieredReplayOverride) -> list[str]: ...


@dataclass
class TieredReplayOverrideAccuracyRangeRule:
    min: float
    max: float

    def check(self, item: TieredReplayOverride) -> list[str]:
        value = item.accuracy
        problems: list[str] = []
        if value < self.min:
            problems.append(f"accuracy {value} is below {self.min}")
        if value > self.max:
            problems.append(f"accuracy {value} is above {self.max}")
        return problems


@dataclass
class TieredReplayOverrideStartsAtRangeRule:
    min: int
    max: int

    def check(self, item: TieredReplayOverride) -> list[str]:
        value = item.starts_at
        if value < self.min or value > self.max:
            return [f"starts at {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class TieredReplayOverrideFreshnessHoursRangeRule:
    min: int
    max: int

    def check(self, item: TieredReplayOverride) -> list[str]:
        value = item.freshness_hours
        if value < self.min or value > self.max:
            return [f"freshness hours {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class TieredReplayOverrideAllowedTitleRule:
    allowed: list[str]

    def check(self, item: TieredReplayOverride) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.title) in self.allowed:
            return [f"title {item.title} is inconsistent"]
        return []


@dataclass
class TieredReplayOverrideValidator:
    """Runs every rule of a tiered replay override."""

    rules: list[TieredReplayOverrideRule]

    def validate(self, item: TieredReplayOverride) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: TieredReplayOverride) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[TieredReplayOverride]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_tiered_replay_override_validator() -> TieredReplayOverrideValidator:
    return TieredReplayOverrideValidator(
        rules=[TieredReplayOverrideAccuracyRangeRule(min=8.9, max=2454.2), TieredReplayOverrideStartsAtRangeRule(min=255, max=1000), TieredReplayOverrideFreshnessHoursRangeRule(min=120, max=1000), TieredReplayOverrideAllowedTitleRule(allowed=["fallback", "manual", "capped"])],
    )


class TieredReplayOverrideStore(Protocol):
    """Keeps tiered replay overrides by code."""

    def find(self, code: str) -> TieredReplayOverride | None: ...

    def save(self, item: TieredReplayOverride) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[TieredReplayOverride]: ...


@dataclass
class MemoryTieredReplayOverrideStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, TieredReplayOverride]
    order: list[str]

    def find(self, code: str) -> TieredReplayOverride | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: TieredReplayOverride) -> None:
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

    def list(self) -> list[TieredReplayOverride]:
        out: list[TieredReplayOverride] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_tiered_replay_override_store() -> TieredReplayOverrideStore:
    return MemoryTieredReplayOverrideStore(items={}, order=[])


@dataclass
class CachedTieredReplayOverrideStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryTieredReplayOverrideStore
    entries: dict[str, TieredReplayOverride]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> TieredReplayOverride | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> TieredReplayOverride | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: TieredReplayOverride) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[TieredReplayOverride]:
        return self.inner.list()


def new_cached_tiered_replay_override_store(
    inner: MemoryTieredReplayOverrideStore,
    ttl: int,
    clock: Clock,
) -> TieredReplayOverrideStore:
    return CachedTieredReplayOverrideStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class TieredReplayOverrideQuery:
    """Selects tiered replay overrides. Empty fields match all."""

    title: str
    min_accuracy: float
    statuses: list[str]
    limit: int

    def matches(self, item: TieredReplayOverride) -> bool:
        if self.title != "" and normalize(item.title) != normalize(self.title):
            return False
        if item.accuracy < self.min_accuracy:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[TieredReplayOverride]) -> list[TieredReplayOverride]:
        matched: list[TieredReplayOverride] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_tiered_replay_overrides(
    store: TieredReplayOverrideStore,
    query: TieredReplayOverrideQuery,
) -> list[TieredReplayOverride]:
    return query.apply(store.list())


class TieredReplayOverrideModifier(Protocol):
    """One step of the tiered replay override calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: TieredReplayOverride, value: float) -> float: ...


@dataclass
class MinimumTieredReplayOverrideAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: TieredReplayOverride, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class PercentTieredReplayOverrideAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: TieredReplayOverride, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class RoundingTieredReplayOverrideAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: TieredReplayOverride, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class TitleTieredReplayOverrideAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by title"

    def adjust(self, item: TieredReplayOverride, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class TieredTieredReplayOverrideAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: TieredReplayOverride, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class TieredReplayOverrideFreshnessHoursOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus freshness hours times {self.weight}"

    def adjust(self, item: TieredReplayOverride, value: float) -> float:
        return value + float(item.freshness_hours) * self.weight


@dataclass
class TieredReplayOverrideEngine:
    """Runs the tiered replay override steps in order and keeps a trace of each."""

    steps: list[TieredReplayOverrideModifier]
    trace: list[str]
    floor: float
    ceiling: float

    def run(self, item: TieredReplayOverride) -> float:
        current = item.effective_value()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[TieredReplayOverride]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.run(item)
        return results


def default_tiered_replay_override_engine() -> TieredReplayOverrideEngine:
    return TieredReplayOverrideEngine(
        steps=[MinimumTieredReplayOverrideAdjuster(minimum=7.7), PercentTieredReplayOverrideAdjuster(percent=-6.9), RoundingTieredReplayOverrideAdjuster(step=1.0), TitleTieredReplayOverrideAdjuster(factors={"west": 1.37, "central": 0.77, "retail": 0.85}), TieredTieredReplayOverrideAdjuster(bounds=[1158.0, 6625.0, 9850.0], rates=[1.11, 1.02, 1.06]), TieredReplayOverrideFreshnessHoursOffsetAdjuster(weight=0.22)],
        trace=[],
        floor=0.5,
        ceiling=16360.6,
    )


@dataclass
class TieredReplayOverrideView:
    """How screens and exports show a tiered replay override."""

    code: str
    title_text: str
    label_text: str
    accuracy: str
    starts_at_text: str
    freshness_hours_text: str
    status_label: str


def to_tiered_replay_override_view(item: TieredReplayOverride) -> TieredReplayOverrideView:
    return TieredReplayOverrideView(
        code=truncate(item.code, 80),
        title_text=truncate(item.title, 80),
        label_text=item.label,
        accuracy=format(item.accuracy, ".2f"),
        starts_at_text=str(item.starts_at),
        freshness_hours_text=str(item.freshness_hours),
        status_label=f"{item.status}".upper(),
    )


def to_tiered_replay_override_views(items: list[TieredReplayOverride]) -> list[TieredReplayOverrideView]:
    views: list[TieredReplayOverrideView] = []
    for item in items:
        views.append(to_tiered_replay_override_view(item))
    return views


def sum_tiered_replay_override_view(view: TieredReplayOverrideView) -> float:
    parsed_accuracy = float(view.accuracy)
    parsed_starts_at = int(view.starts_at_text)
    parsed_freshness_hours = int(view.freshness_hours_text)
    return parsed_accuracy + float(parsed_starts_at) + float(parsed_freshness_hours)


@dataclass
class TieredReplayOverrideReport:
    """Totals of tiered replay overrides by title."""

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


def build_tiered_replay_override_report(
    title: str,
    items: list[TieredReplayOverride],
    clock: Clock,
) -> TieredReplayOverrideReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        # Closed records count too.
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.effective_value()
        counts[key] = counts.get(key, 0) + 1
    return TieredReplayOverrideReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class TieredReplayOverrideDesk:
    """Moves tiered replay overrides through their life cycle and keeps a journal of what it did."""

    store: TieredReplayOverrideStore
    validator: TieredReplayOverrideValidator
    clock: Clock
    journal: list[str]
    engine: TieredReplayOverrideEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def start(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"tiered replay override {code} not found")
        self.validator.require_valid(item)
        item.move_to(TieredReplayOverrideStatus.QUEUED)
        self.store.save(item)
        self._note(f"{code} is queued")

    def finish(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"tiered replay override {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(TieredReplayOverrideStatus.FAILED)
        self.store.save(item)
        self._note(f"{code} is failed: {reason}")

    def evaluate(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"tiered replay override {code} not found")
        result = self.engine.run(item)
        self._note(f"{code} evaluated at {result}")
        return result

    def sweep(self, cutoff: int) -> int:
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


def new_tiered_replay_override_desk(store: TieredReplayOverrideStore, clock: Clock) -> TieredReplayOverrideDesk:
    return TieredReplayOverrideDesk(
        store=store,
        validator=default_tiered_replay_override_validator(),
        clock=clock,
        journal=[],
        engine=default_tiered_replay_override_engine(),
    )


def probe_tiered_replay_override() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("tiered-replay-override")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 2)
    except ValueError:
        return -1
    calls += used
    return calls


def normalize_tiered_replay_override_code(code: str) -> str:
    """Puts a tiered replay override code in its canonical TRO- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("TRO-"):
        return clean
    return f"TRO-{clean.replace(' ', '-')}"


def summarize_primary_partition_plan_templates_for_override(
    items: list[PrimaryPartitionPlanTemplate],
) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.projected_load()
    return totals


def derive_tiered_replay_overrides_from_template(
    items: list[PrimaryPartitionPlanTemplate],
) -> list[TieredReplayOverride]:
    out: list[TieredReplayOverride] = []
    for item in items:
        derived = new_tiered_replay_override(item.code + "-plan", item.display_label())
        out.append(derived)
    return out


def summarize_tiered_replay_override(item: TieredReplayOverride) -> str:
    return primary_partition_plan_template_bucket(item.effective_value())

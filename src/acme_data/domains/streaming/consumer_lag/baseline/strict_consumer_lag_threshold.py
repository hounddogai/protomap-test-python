"""Strict consumer lag thresholds: the record, its validation rules, stores, calculation, views, reports, workflow, and
policies.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take, unique_strings
from acme_data.kit.numbers import percent
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class StrictConsumerLagThresholdStatus(StrEnum):
    """Where a strict consumer lag threshold is in its life cycle."""

    IDLE = "idle"
    WARMING = "warming"
    READY = "ready"
    DRAINING = "draining"
    STOPPED = "stopped"


@dataclass
class StrictConsumerLagThreshold:
    """A strict consumer lag threshold. Its code is unique within a tenant."""

    code: str
    title: str
    floor_value: float
    approved: bool
    minimum: float
    ratio: float
    summary: str
    status: StrictConsumerLagThresholdStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case StrictConsumerLagThresholdStatus.STOPPED:
                return True
        return False

    def can_move_to(self, next_: StrictConsumerLagThresholdStatus) -> bool:
        match self.status:
            case StrictConsumerLagThresholdStatus.IDLE:
                match next_:
                    case StrictConsumerLagThresholdStatus.DRAINING:
                        return True
                return False
            case StrictConsumerLagThresholdStatus.WARMING:
                match next_:
                    case StrictConsumerLagThresholdStatus.DRAINING:
                        return True
                return False
            case StrictConsumerLagThresholdStatus.READY:
                match next_:
                    case StrictConsumerLagThresholdStatus.DRAINING | StrictConsumerLagThresholdStatus.STOPPED:
                        return True
                return False
            case StrictConsumerLagThresholdStatus.DRAINING:
                match next_:
                    case StrictConsumerLagThresholdStatus.STOPPED:
                        return True
                return False
        return False

    def move_to(self, next_: StrictConsumerLagThresholdStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"strict consumer lag threshold {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code} [{self.title}]"

    def weighted_total(self) -> float:
        return round(self.minimum - self.floor_value, 2)

    def copy(self) -> StrictConsumerLagThreshold:
        return StrictConsumerLagThreshold(
            code=self.code,
            title=self.title,
            floor_value=self.floor_value,
            approved=self.approved,
            minimum=self.minimum,
            ratio=self.ratio,
            summary=self.summary,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.title)


def new_strict_consumer_lag_threshold(code: str, title: str) -> StrictConsumerLagThreshold:
    """Starts a strict consumer lag threshold in status idle."""
    return StrictConsumerLagThreshold(
        code=code,
        title=title,
        floor_value=0.0,
        approved=False,
        minimum=0.0,
        ratio=0.0,
        summary="",
        status=StrictConsumerLagThresholdStatus.IDLE,
    )


class StrictConsumerLagThresholdRule(Protocol):
    """A rule a strict consumer lag threshold must pass. Check returns its problems, or none."""

    def check(self, item: StrictConsumerLagThreshold) -> list[str]: ...


@dataclass
class StrictConsumerLagThresholdCodePrefixRule:
    prefix: str

    def check(self, item: StrictConsumerLagThreshold) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class StrictConsumerLagThresholdCodeLengthRule:
    max_length: int

    def check(self, item: StrictConsumerLagThreshold) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class StrictConsumerLagThresholdApprovedGuardRule:
    limit: float

    def check(self, item: StrictConsumerLagThreshold) -> list[str]:
        if item.approved and item.floor_value > self.limit:
            return [f"floor value {item.floor_value} exceeds {self.limit} while approved"]
        return []


@dataclass
class StrictConsumerLagThresholdRequiredCodeRule:
    message: str

    def check(self, item: StrictConsumerLagThreshold) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class StrictConsumerLagThresholdSummaryLengthRule:
    max_length: int

    def check(self, item: StrictConsumerLagThreshold) -> list[str]:
        size = len(item.summary)
        if size > self.max_length:
            return [f"summary is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class StrictConsumerLagThresholdFloorValueRangeRule:
    min: float
    max: float

    def check(self, item: StrictConsumerLagThreshold) -> list[str]:
        value = item.floor_value
        problems: list[str] = []
        if value < self.min:
            problems.append(f"floor value {value} is below {self.min}")
        if value > self.max:
            problems.append(f"floor value {value} is above {self.max}")
        return problems


@dataclass
class StrictConsumerLagThresholdValidator:
    """Runs every rule of a strict consumer lag threshold."""

    rules: list[StrictConsumerLagThresholdRule]

    def validate(self, item: StrictConsumerLagThreshold) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: StrictConsumerLagThreshold) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[StrictConsumerLagThreshold]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_strict_consumer_lag_threshold_validator() -> StrictConsumerLagThresholdValidator:
    return StrictConsumerLagThresholdValidator(
        rules=[StrictConsumerLagThresholdCodePrefixRule(prefix="OPS"), StrictConsumerLagThresholdCodeLengthRule(max_length=16), StrictConsumerLagThresholdApprovedGuardRule(limit=4.3), StrictConsumerLagThresholdRequiredCodeRule(message="strict consumer lag threshold needs an entry"), StrictConsumerLagThresholdSummaryLengthRule(max_length=32), StrictConsumerLagThresholdFloorValueRangeRule(min=0.5, max=116.6)],
    )


class StrictConsumerLagThresholdStore(Protocol):
    """Keeps strict consumer lag thresholds by code."""

    def find(self, code: str) -> StrictConsumerLagThreshold | None: ...

    def save(self, item: StrictConsumerLagThreshold) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[StrictConsumerLagThreshold]: ...


@dataclass
class MemoryStrictConsumerLagThresholdStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, StrictConsumerLagThreshold]
    order: list[str]

    def find(self, code: str) -> StrictConsumerLagThreshold | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: StrictConsumerLagThreshold) -> None:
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

    def list(self) -> list[StrictConsumerLagThreshold]:
        out: list[StrictConsumerLagThreshold] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_strict_consumer_lag_threshold_store() -> StrictConsumerLagThresholdStore:
    return MemoryStrictConsumerLagThresholdStore(items={}, order=[])


@dataclass
class CachedStrictConsumerLagThresholdStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryStrictConsumerLagThresholdStore
    entries: dict[str, StrictConsumerLagThreshold]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> StrictConsumerLagThreshold | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> StrictConsumerLagThreshold | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: StrictConsumerLagThreshold) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[StrictConsumerLagThreshold]:
        return self.inner.list()


def new_cached_strict_consumer_lag_threshold_store(
    inner: MemoryStrictConsumerLagThresholdStore,
    ttl: int,
    clock: Clock,
) -> StrictConsumerLagThresholdStore:
    return CachedStrictConsumerLagThresholdStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class StrictConsumerLagThresholdQuery:
    """Selects strict consumer lag thresholds. Empty fields match all."""

    title: str
    min_floor_value: float
    statuses: list[str]
    limit: int

    def matches(self, item: StrictConsumerLagThreshold) -> bool:
        if self.title != "" and normalize(item.title) != normalize(self.title):
            return False
        if item.floor_value < self.min_floor_value:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[StrictConsumerLagThreshold]) -> list[StrictConsumerLagThreshold]:
        matched: list[StrictConsumerLagThreshold] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_strict_consumer_lag_thresholds(
    store: StrictConsumerLagThresholdStore,
    query: StrictConsumerLagThresholdQuery,
) -> list[StrictConsumerLagThreshold]:
    return query.apply(store.list())


class StrictConsumerLagThresholdModifier(Protocol):
    """One step of the strict consumer lag threshold calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: StrictConsumerLagThreshold, value: float) -> float: ...


@dataclass
class PercentStrictConsumerLagThresholdAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: StrictConsumerLagThreshold, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class TieredStrictConsumerLagThresholdAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: StrictConsumerLagThreshold, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class MinimumStrictConsumerLagThresholdAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: StrictConsumerLagThreshold, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class CapStrictConsumerLagThresholdAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: StrictConsumerLagThreshold, value: float) -> float:
        return min(value, self.cap)


@dataclass
class StrictConsumerLagThresholdEngine:
    """Runs the strict consumer lag threshold steps in order and keeps a trace of each."""

    steps: list[StrictConsumerLagThresholdModifier]
    trace: list[str]
    floor: float
    ceiling: float

    def compute(self, item: StrictConsumerLagThreshold) -> float:
        current = item.weighted_total()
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

    def evaluate_all(self, items: list[StrictConsumerLagThreshold]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.compute(item)
        return results


def default_strict_consumer_lag_threshold_engine() -> StrictConsumerLagThresholdEngine:
    return StrictConsumerLagThresholdEngine(
        steps=[PercentStrictConsumerLagThresholdAdjuster(percent=-15.0), TieredStrictConsumerLagThresholdAdjuster(bounds=[371.0, 1697.0], rates=[0.91, 1.16]), MinimumStrictConsumerLagThresholdAdjuster(minimum=1.8), CapStrictConsumerLagThresholdAdjuster(cap=19739.0)],
        trace=[],
        floor=1.7,
        ceiling=41728.6,
    )


@dataclass
class StrictConsumerLagThresholdView:
    """How screens and exports show a strict consumer lag threshold."""

    code_text: str
    title: str
    floor_value: str
    approved: str
    minimum: str
    ratio_text: str
    summary: str
    status_label: str


def to_strict_consumer_lag_threshold_view(item: StrictConsumerLagThreshold) -> StrictConsumerLagThresholdView:
    return StrictConsumerLagThresholdView(
        code_text=item.code,
        title=item.title,
        floor_value=format(item.floor_value, ".2f"),
        approved=f"{item.approved}",
        minimum=format(item.minimum, ".2f"),
        ratio_text=format(item.ratio, ".2f"),
        summary=truncate(item.summary, 80),
        status_label=f"{item.status}".upper(),
    )


def to_strict_consumer_lag_threshold_views(
    items: list[StrictConsumerLagThreshold],
) -> list[StrictConsumerLagThresholdView]:
    views: list[StrictConsumerLagThresholdView] = []
    for item in items:
        views.append(to_strict_consumer_lag_threshold_view(item))
    return views


def sum_strict_consumer_lag_threshold_view(view: StrictConsumerLagThresholdView) -> float:
    parsed_floor_value = float(view.floor_value)
    parsed_minimum = float(view.minimum)
    parsed_ratio = float(view.ratio_text)
    return parsed_floor_value + parsed_minimum + parsed_ratio


@dataclass
class StrictConsumerLagThresholdReport:
    """Totals of strict consumer lag thresholds by title."""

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


def build_strict_consumer_lag_threshold_report(
    title: str,
    items: list[StrictConsumerLagThreshold],
    clock: Clock,
) -> StrictConsumerLagThresholdReport:
    groups: dict[str, list[StrictConsumerLagThreshold]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[StrictConsumerLagThreshold] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.weighted_total()), 2)
        counts[key] = len(members)
    return StrictConsumerLagThresholdReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class StrictConsumerLagThresholdService:
    """Moves strict consumer lag thresholds through their life cycle and keeps a journal of what it did."""

    store: StrictConsumerLagThresholdStore
    validator: StrictConsumerLagThresholdValidator
    clock: Clock
    journal: list[str]
    engine: StrictConsumerLagThresholdEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def submit(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"strict consumer lag threshold {code} not found")
        self.validator.require_valid(item)
        item.move_to(StrictConsumerLagThresholdStatus.WARMING)
        self.store.save(item)
        self._note(f"{code} is warming")

    def close(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"strict consumer lag threshold {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(StrictConsumerLagThresholdStatus.STOPPED)
        self.store.save(item)
        self._note(f"{code} is stopped: {reason}")

    def evaluate(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"strict consumer lag threshold {code} not found")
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


def new_strict_consumer_lag_threshold_service(
    store: StrictConsumerLagThresholdStore,
    clock: Clock,
) -> StrictConsumerLagThresholdService:
    return StrictConsumerLagThresholdService(
        store=store,
        validator=default_strict_consumer_lag_threshold_validator(),
        clock=clock,
        journal=[],
        engine=default_strict_consumer_lag_threshold_engine(),
    )


def probe_strict_consumer_lag_threshold() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("strict-consumer-lag-threshold")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 2)
    except ValueError:
        return -1
    calls += used
    return calls


def strict_consumer_lag_threshold_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 6049.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 6049.0:
            break
        spent += amount
        accepted += 1
    return accepted


def merge_strict_consumer_lag_threshold_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def normalize_strict_consumer_lag_threshold_code(code: str) -> str:
    """Puts a strict consumer lag threshold code in its canonical SCLT- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("SCLT-"):
        return clean
    return f"SCLT-{clean.replace(' ', '-')}"

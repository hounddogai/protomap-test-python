"""Tiered check run checkpoints: the record, its validation rules, stores, calculation, views, reports, and policies.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take, unique_strings
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp, clamp_float, percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class TieredCheckRunCheckpointStatus(StrEnum):
    """Where a tiered check run checkpoint is in its life cycle."""

    IDLE = "idle"
    WARMING = "warming"
    READY = "ready"
    DRAINING = "draining"
    STOPPED = "stopped"


@dataclass
class TieredCheckRunCheckpoint:
    """The record of a tiered check run checkpoint and its current status."""

    code: str
    title: str
    maximum: float
    quantity: int
    rate: float
    owner_team: str
    description: str
    minimum: float
    status: TieredCheckRunCheckpointStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case TieredCheckRunCheckpointStatus.STOPPED:
                return True
        return False

    def can_move_to(self, next_: TieredCheckRunCheckpointStatus) -> bool:
        match self.status:
            case TieredCheckRunCheckpointStatus.IDLE:
                return next_ == TieredCheckRunCheckpointStatus.STOPPED
            case TieredCheckRunCheckpointStatus.WARMING:
                match next_:
                    case TieredCheckRunCheckpointStatus.DRAINING | TieredCheckRunCheckpointStatus.STOPPED:
                        return True
                return False
            case TieredCheckRunCheckpointStatus.READY:
                return next_ == TieredCheckRunCheckpointStatus.DRAINING or next_ == TieredCheckRunCheckpointStatus.STOPPED
            case TieredCheckRunCheckpointStatus.DRAINING:
                return next_ == TieredCheckRunCheckpointStatus.STOPPED
        return False

    def move_to(self, next_: TieredCheckRunCheckpointStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"tiered check run checkpoint {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{'tiered check run checkpoint'} {self.code}"

    def effective_volume(self) -> float:
        return round(self.minimum + self.maximum, 2)

    def copy(self) -> TieredCheckRunCheckpoint:
        return TieredCheckRunCheckpoint(
            code=self.code,
            title=self.title,
            maximum=self.maximum,
            quantity=self.quantity,
            rate=self.rate,
            owner_team=self.owner_team,
            description=self.description,
            minimum=self.minimum,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.owner_team)


def new_tiered_check_run_checkpoint(code: str, title: str) -> TieredCheckRunCheckpoint:
    """Starts a tiered check run checkpoint in status idle."""
    return TieredCheckRunCheckpoint(
        code=code,
        title=title,
        maximum=0.0,
        quantity=0,
        rate=0.0,
        owner_team="",
        description="",
        minimum=0.0,
        status=TieredCheckRunCheckpointStatus.IDLE,
    )


class TieredCheckRunCheckpointRule(Protocol):
    """A rule a tiered check run checkpoint must pass. Check returns its problems, or none."""

    def check(self, item: TieredCheckRunCheckpoint) -> list[str]: ...


@dataclass
class TieredCheckRunCheckpointRequiredDescriptionRule:
    message: str

    def check(self, item: TieredCheckRunCheckpoint) -> list[str]:
        if item.description.strip() == "":
            return [self.message]
        return []


@dataclass
class TieredCheckRunCheckpointMaximumRangeRule:
    min: float
    max: float

    def check(self, item: TieredCheckRunCheckpoint) -> list[str]:
        value = item.maximum
        if value < self.min or value > self.max:
            return [f"maximum {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class TieredCheckRunCheckpointTitleLengthRule:
    max_length: int

    def check(self, item: TieredCheckRunCheckpoint) -> list[str]:
        size = len(item.title)
        if size > self.max_length:
            return [f"title is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class TieredCheckRunCheckpointRequiredCodeRule:
    message: str

    def check(self, item: TieredCheckRunCheckpoint) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class TieredCheckRunCheckpointValidator:
    """Runs every rule of a tiered check run checkpoint."""

    rules: list[TieredCheckRunCheckpointRule]

    def validate(self, item: TieredCheckRunCheckpoint) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: TieredCheckRunCheckpoint) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[TieredCheckRunCheckpoint]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_tiered_check_run_checkpoint_validator() -> TieredCheckRunCheckpointValidator:
    return TieredCheckRunCheckpointValidator(
        rules=[TieredCheckRunCheckpointRequiredDescriptionRule(message="tiered check run checkpoint needs an entry"), TieredCheckRunCheckpointMaximumRangeRule(min=2.8, max=3686.2), TieredCheckRunCheckpointTitleLengthRule(max_length=16), TieredCheckRunCheckpointRequiredCodeRule(message="tiered check run checkpoint needs this field")],
    )


class TieredCheckRunCheckpointStore(Protocol):
    """Keeps tiered check run checkpoints by code."""

    def find(self, code: str) -> TieredCheckRunCheckpoint | None: ...

    def save(self, item: TieredCheckRunCheckpoint) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[TieredCheckRunCheckpoint]: ...


@dataclass
class MemoryTieredCheckRunCheckpointStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, TieredCheckRunCheckpoint]
    order: list[str]

    def find(self, code: str) -> TieredCheckRunCheckpoint | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: TieredCheckRunCheckpoint) -> None:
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

    def list(self) -> list[TieredCheckRunCheckpoint]:
        out: list[TieredCheckRunCheckpoint] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_tiered_check_run_checkpoint_store() -> TieredCheckRunCheckpointStore:
    return MemoryTieredCheckRunCheckpointStore(items={}, order=[])


@dataclass
class CachedTieredCheckRunCheckpointStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryTieredCheckRunCheckpointStore
    entries: dict[str, TieredCheckRunCheckpoint]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> TieredCheckRunCheckpoint | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> TieredCheckRunCheckpoint | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: TieredCheckRunCheckpoint) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[TieredCheckRunCheckpoint]:
        return self.inner.list()


def new_cached_tiered_check_run_checkpoint_store(
    inner: MemoryTieredCheckRunCheckpointStore,
    ttl: int,
    clock: Clock,
) -> TieredCheckRunCheckpointStore:
    return CachedTieredCheckRunCheckpointStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class TieredCheckRunCheckpointQuery:
    """Selects tiered check run checkpoints. Empty fields match all."""

    owner_team: str
    min_rate: float
    statuses: list[str]
    limit: int

    def matches(self, item: TieredCheckRunCheckpoint) -> bool:
        if self.owner_team != "" and normalize(item.owner_team) != normalize(self.owner_team):
            return False
        if item.rate < self.min_rate:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[TieredCheckRunCheckpoint]) -> list[TieredCheckRunCheckpoint]:
        matched: list[TieredCheckRunCheckpoint] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_tiered_check_run_checkpoints(
    store: TieredCheckRunCheckpointStore,
    query: TieredCheckRunCheckpointQuery,
) -> list[TieredCheckRunCheckpoint]:
    return query.apply(store.list())


class TieredCheckRunCheckpointModifier(Protocol):
    """One step of the tiered check run checkpoint calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: TieredCheckRunCheckpoint, value: float) -> float: ...


@dataclass
class PercentTieredCheckRunCheckpointAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: TieredCheckRunCheckpoint, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class TieredTieredCheckRunCheckpointAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: TieredCheckRunCheckpoint, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class FlaggedTieredCheckRunCheckpointAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: TieredCheckRunCheckpoint, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class RoundingTieredCheckRunCheckpointAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: TieredCheckRunCheckpoint, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class OwnerTeamTieredCheckRunCheckpointAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by owner team"

    def adjust(self, item: TieredCheckRunCheckpoint, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class TieredCheckRunCheckpointRateOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus rate times {self.weight}"

    def adjust(self, item: TieredCheckRunCheckpoint, value: float) -> float:
        return value + item.rate * self.weight


@dataclass
class TieredCheckRunCheckpointEngine:
    """Runs the tiered check run checkpoint steps in order and keeps a trace of each."""

    steps: list[TieredCheckRunCheckpointModifier]
    trace: list[str]
    floor: float
    ceiling: float

    def compute(self, item: TieredCheckRunCheckpoint) -> float:
        current = item.effective_volume()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[TieredCheckRunCheckpoint]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.compute(item)
        return results


def default_tiered_check_run_checkpoint_engine(flags: Registry) -> TieredCheckRunCheckpointEngine:
    return TieredCheckRunCheckpointEngine(
        steps=[PercentTieredCheckRunCheckpointAdjuster(percent=-22.6), TieredTieredCheckRunCheckpointAdjuster(bounds=[2099.0, 7761.0, 8552.0], rates=[0.85, 0.83, 0.84]), FlaggedTieredCheckRunCheckpointAdjuster(flags=flags, flag="tiered-check-run-checkpoint-primary", percent=-0.1), RoundingTieredCheckRunCheckpointAdjuster(step=0.1), OwnerTeamTieredCheckRunCheckpointAdjuster(factors={"east": 1.17, "online": 1.36}), TieredCheckRunCheckpointRateOffsetAdjuster(weight=1.72)],
        trace=[],
        floor=4.5,
        ceiling=31537.4,
    )


@dataclass
class TieredCheckRunCheckpointView:
    """How screens and exports show a tiered check run checkpoint."""

    code: str
    title: str
    maximum_text: str
    quantity: str
    rate: str
    owner_team_text: str
    description: str
    minimum_text: str
    status_label: str


def to_tiered_check_run_checkpoint_view(item: TieredCheckRunCheckpoint) -> TieredCheckRunCheckpointView:
    return TieredCheckRunCheckpointView(
        code=item.code,
        title=item.title,
        maximum_text=format(item.maximum, ".2f"),
        quantity=str(item.quantity),
        rate=format(item.rate, ".2f"),
        owner_team_text=item.owner_team,
        description=item.description,
        minimum_text=format(item.minimum, ".2f"),
        status_label=f"{item.status}".upper(),
    )


def to_tiered_check_run_checkpoint_views(
    items: list[TieredCheckRunCheckpoint],
) -> list[TieredCheckRunCheckpointView]:
    views: list[TieredCheckRunCheckpointView] = []
    for item in items:
        views.append(to_tiered_check_run_checkpoint_view(item))
    return views


def sum_tiered_check_run_checkpoint_view(view: TieredCheckRunCheckpointView) -> float:
    parsed_maximum = float(view.maximum_text)
    parsed_quantity = int(view.quantity)
    parsed_rate = float(view.rate)
    return parsed_maximum + float(parsed_quantity) + parsed_rate


@dataclass
class TieredCheckRunCheckpointReport:
    """Totals of tiered check run checkpoints by owner team."""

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


def build_tiered_check_run_checkpoint_report(
    title: str,
    items: list[TieredCheckRunCheckpoint],
    clock: Clock,
) -> TieredCheckRunCheckpointReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        if item.is_terminal():
            continue
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.effective_volume()
        counts[key] = counts.get(key, 0) + 1
    return TieredCheckRunCheckpointReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def merge_tiered_check_run_checkpoint_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def tiered_check_run_checkpoint_bucket(value: float) -> str:
    lower = round_to(value - 12.5, 25.0)
    return f"{lower}-{lower + 25.0}"


def tiered_check_run_checkpoint_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 99)) * 0.8
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def normalize_tiered_check_run_checkpoint_code(code: str) -> str:
    """Puts a tiered check run checkpoint code in its canonical TCRC- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("TCRC-"):
        return clean
    return f"TCRC-{clean.replace(' ', '-')}"

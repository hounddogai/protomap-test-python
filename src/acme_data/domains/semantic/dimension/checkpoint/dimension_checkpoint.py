"""Dimension checkpoints: the record, its validation rules, stores, calculation, views, reports, workflow, policies,
and what it derives from other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.semantic.dimension.exception.dimension_schedule import dimension_schedule_weight
from acme_data.domains.semantic.dimension.exception.lenient_dimension_exception import LenientDimensionException
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take, unique_strings
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import percent
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class DimensionCheckpointStatus(StrEnum):
    """Where a dimension checkpoint is in its life cycle."""

    CREATED = "created"
    VALIDATED = "validated"
    PUBLISHED = "published"
    RETIRED = "retired"


@dataclass
class DimensionCheckpoint:
    """A dimension checkpoint. Its code is unique within a tenant."""

    code: str
    name: str
    retries: int
    partition: str
    locale: str
    version: int
    score: float
    channel: str
    discount: float
    source: str
    status: DimensionCheckpointStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case DimensionCheckpointStatus.RETIRED:
                return True
        return False

    def can_move_to(self, next_: DimensionCheckpointStatus) -> bool:
        match self.status:
            case DimensionCheckpointStatus.CREATED:
                return next_ == DimensionCheckpointStatus.PUBLISHED or next_ == DimensionCheckpointStatus.RETIRED
            case DimensionCheckpointStatus.VALIDATED:
                match next_:
                    case DimensionCheckpointStatus.PUBLISHED:
                        return True
                return False
            case DimensionCheckpointStatus.PUBLISHED:
                match next_:
                    case DimensionCheckpointStatus.RETIRED:
                        return True
                return False
        return False

    def move_to(self, next_: DimensionCheckpointStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"dimension checkpoint {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.version += 1

    def label(self) -> str:
        return f"{self.code}: {self.name}"

    def adjusted_volume(self) -> float:
        return round(float(self.retries) * self.discount, 2)

    def copy(self) -> DimensionCheckpoint:
        return DimensionCheckpoint(
            code=self.code,
            name=self.name,
            retries=self.retries,
            partition=self.partition,
            locale=self.locale,
            version=self.version,
            score=self.score,
            channel=self.channel,
            discount=self.discount,
            source=self.source,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.locale)


def new_dimension_checkpoint(code: str, name: str) -> DimensionCheckpoint:
    """Starts a dimension checkpoint in status created."""
    return DimensionCheckpoint(
        code=code,
        name=name,
        retries=0,
        partition="",
        locale="",
        version=0,
        score=0.0,
        channel="",
        discount=0.0,
        source="",
        status=DimensionCheckpointStatus.CREATED,
    )


class DimensionCheckpointRule(Protocol):
    """A rule a dimension checkpoint must pass. Check returns its problems, or none."""

    def check(self, item: DimensionCheckpoint) -> list[str]: ...


@dataclass
class DimensionCheckpointDiscountRangeRule:
    min: float
    max: float

    def check(self, item: DimensionCheckpoint) -> list[str]:
        value = item.discount
        if value < self.min or value > self.max:
            return [f"discount {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class DimensionCheckpointNameLengthRule:
    max_length: int

    def check(self, item: DimensionCheckpoint) -> list[str]:
        size = len(item.name)
        if size > self.max_length:
            return [f"name is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class DimensionCheckpointAllowedSourceRule:
    allowed: list[str]

    def check(self, item: DimensionCheckpoint) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.source) in self.allowed:
            return [f"source {item.source} is not allowed"]
        return []


@dataclass
class DimensionCheckpointRequiredLocaleRule:
    message: str

    def check(self, item: DimensionCheckpoint) -> list[str]:
        if item.locale.strip() == "":
            return [self.message]
        return []


@dataclass
class DimensionCheckpointRequiredCodeRule:
    message: str

    def check(self, item: DimensionCheckpoint) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class DimensionCheckpointScoreRangeRule:
    min: float
    max: float

    def check(self, item: DimensionCheckpoint) -> list[str]:
        value = item.score
        if value < self.min or value > self.max:
            return [f"score {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class DimensionCheckpointValidator:
    """Runs every rule of a dimension checkpoint."""

    rules: list[DimensionCheckpointRule]

    def validate(self, item: DimensionCheckpoint) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: DimensionCheckpoint) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[DimensionCheckpoint]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_dimension_checkpoint_validator() -> DimensionCheckpointValidator:
    return DimensionCheckpointValidator(
        rules=[DimensionCheckpointDiscountRangeRule(min=5.3, max=2101.9), DimensionCheckpointNameLengthRule(max_length=80), DimensionCheckpointAllowedSourceRule(allowed=[]), DimensionCheckpointRequiredLocaleRule(message="dimension checkpoint needs this field"), DimensionCheckpointRequiredCodeRule(message="dimension checkpoint needs an entry"), DimensionCheckpointScoreRangeRule(min=3.9, max=2794.1)],
    )


class DimensionCheckpointStore(Protocol):
    """Keeps dimension checkpoints by code."""

    def find(self, code: str) -> DimensionCheckpoint | None: ...

    def save(self, item: DimensionCheckpoint) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[DimensionCheckpoint]: ...


@dataclass
class MemoryDimensionCheckpointStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, DimensionCheckpoint]
    order: list[str]

    def find(self, code: str) -> DimensionCheckpoint | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: DimensionCheckpoint) -> None:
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

    def list(self) -> list[DimensionCheckpoint]:
        out: list[DimensionCheckpoint] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_dimension_checkpoint_store() -> DimensionCheckpointStore:
    return MemoryDimensionCheckpointStore(items={}, order=[])


@dataclass
class CachedDimensionCheckpointStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryDimensionCheckpointStore
    entries: dict[str, DimensionCheckpoint]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> DimensionCheckpoint | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> DimensionCheckpoint | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: DimensionCheckpoint) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[DimensionCheckpoint]:
        return self.inner.list()


def new_cached_dimension_checkpoint_store(
    inner: MemoryDimensionCheckpointStore,
    ttl: int,
    clock: Clock,
) -> DimensionCheckpointStore:
    return CachedDimensionCheckpointStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class DimensionCheckpointQuery:
    """Selects dimension checkpoints. Empty fields match all."""

    locale: str
    min_score: float
    statuses: list[str]
    limit: int

    def matches(self, item: DimensionCheckpoint) -> bool:
        if self.locale != "" and normalize(item.locale) != normalize(self.locale):
            return False
        if item.score < self.min_score:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[DimensionCheckpoint]) -> list[DimensionCheckpoint]:
        matched: list[DimensionCheckpoint] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_dimension_checkpoints(
    store: DimensionCheckpointStore,
    query: DimensionCheckpointQuery,
) -> list[DimensionCheckpoint]:
    return query.apply(store.list())


class DimensionCheckpointAdjuster(Protocol):
    """One step of the dimension checkpoint calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: DimensionCheckpoint, value: float) -> float: ...


@dataclass
class DimensionCheckpointDiscountOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus discount times {self.weight}"

    def adjust(self, item: DimensionCheckpoint, value: float) -> float:
        return value + item.discount * self.weight


@dataclass
class LocaleDimensionCheckpointAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by locale"

    def adjust(self, item: DimensionCheckpoint, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class FlaggedDimensionCheckpointAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: DimensionCheckpoint, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class DimensionCheckpointEngine:
    """Runs the dimension checkpoint steps in order and keeps a trace of each."""

    steps: list[DimensionCheckpointAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def compute(self, item: DimensionCheckpoint) -> float:
        current = item.adjusted_volume()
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

    def evaluate_all(self, items: list[DimensionCheckpoint]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.compute(item)
        return results


def default_dimension_checkpoint_engine(flags: Registry) -> DimensionCheckpointEngine:
    return DimensionCheckpointEngine(
        steps=[DimensionCheckpointDiscountOffsetAdjuster(weight=0.96), LocaleDimensionCheckpointAdjuster(factors={"online": 0.7, "central": 1.08, "north": 1.22}), FlaggedDimensionCheckpointAdjuster(flags=flags, flag="dimension-checkpoint-capped", percent=3.1)],
        trace=[],
        floor=3.5,
        ceiling=49669.9,
    )


@dataclass
class DimensionCheckpointView:
    """How screens and exports show a dimension checkpoint."""

    code: str
    name: str
    retries_text: str
    partition_text: str
    locale: str
    version: str
    score_text: str
    channel: str
    discount_text: str
    source: str
    status_label: str


def to_dimension_checkpoint_view(item: DimensionCheckpoint) -> DimensionCheckpointView:
    return DimensionCheckpointView(
        code=truncate(item.code, 64),
        name=truncate(item.name, 80),
        retries_text=str(item.retries),
        partition_text=truncate(item.partition, 120),
        locale=truncate(item.locale, 40),
        version=str(item.version),
        score_text=format(item.score, ".2f"),
        channel=truncate(item.channel, 40),
        discount_text=format(item.discount, ".2f"),
        source=item.source,
        status_label=f"{item.status}".upper(),
    )


def to_dimension_checkpoint_views(items: list[DimensionCheckpoint]) -> list[DimensionCheckpointView]:
    views: list[DimensionCheckpointView] = []
    for item in items:
        views.append(to_dimension_checkpoint_view(item))
    return views


def sum_dimension_checkpoint_view(view: DimensionCheckpointView) -> float:
    parsed_retries = int(view.retries_text)
    parsed_version = int(view.version)
    parsed_score = float(view.score_text)
    return float(parsed_retries) + float(parsed_version) + parsed_score


@dataclass
class DimensionCheckpointReport:
    """Totals of dimension checkpoints by locale."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["locale", "count", "total", "share"])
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


def build_dimension_checkpoint_report(
    title: str,
    items: list[DimensionCheckpoint],
    clock: Clock,
) -> DimensionCheckpointReport:
    groups: dict[str, list[DimensionCheckpoint]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[DimensionCheckpoint] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.adjusted_volume()), 2)
        counts[key] = len(members)
    return DimensionCheckpointReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class DimensionCheckpointDesk:
    """Moves dimension checkpoints through their life cycle and keeps a journal of what it did."""

    store: DimensionCheckpointStore
    validator: DimensionCheckpointValidator
    clock: Clock
    journal: list[str]
    engine: DimensionCheckpointEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def open(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"dimension checkpoint {code} not found")
        self.validator.require_valid(item)
        item.move_to(DimensionCheckpointStatus.VALIDATED)
        self.store.save(item)
        self._note(f"{code} is validated")

    def finish(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"dimension checkpoint {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(DimensionCheckpointStatus.RETIRED)
        self.store.save(item)
        self._note(f"{code} is retired: {reason}")

    def evaluate(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"dimension checkpoint {code} not found")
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


def new_dimension_checkpoint_desk(
    store: DimensionCheckpointStore,
    clock: Clock,
    flags: Registry,
) -> DimensionCheckpointDesk:
    return DimensionCheckpointDesk(
        store=store,
        validator=default_dimension_checkpoint_validator(),
        clock=clock,
        journal=[],
        engine=default_dimension_checkpoint_engine(flags),
    )


def merge_dimension_checkpoint_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def dimension_checkpoint_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 86247.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 86247.0:
            break
        spent += amount
        accepted += 1
    return accepted


def summarize_lenient_dimension_exceptions_for_checkpoint(
    items: list[LenientDimensionException],
) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.effective_total()
    return totals


def derive_dimension_checkpoints_from_exception(
    items: list[LenientDimensionException],
) -> list[DimensionCheckpoint]:
    out: list[DimensionCheckpoint] = []
    for item in items:
        derived = new_dimension_checkpoint(item.code + "-next", item.label())
        out.append(derived)
    return out


def plan_dimension_checkpoint(item: DimensionCheckpoint) -> float:
    return dimension_schedule_weight(5, True)

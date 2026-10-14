"""Lenient replay preferences: the record, its validation rules, stores, calculation, views, reports, workflow,
policies, and what it derives from other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.streaming.dead_letter.letter_snapshot.default_dead_letter_metric import (
    DefaultDeadLetterMetric,
)
from acme_data.domains.streaming.dead_letter.letter_snapshot.tiered_dead_letter_threshold import (
    classify_tiered_dead_letter_threshold,
)
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp, percent
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class LenientReplayPreferenceStatus(StrEnum):
    """Where a lenient replay preference is in its life cycle."""

    DRAFT = "draft"
    PENDING = "pending"
    ACTIVE = "active"
    SUSPENDED = "suspended"
    CLOSED = "closed"


@dataclass
class LenientReplayPreference:
    """A lenient replay preference. Its code is unique within a tenant."""

    code: str
    title: str
    accuracy: float
    feature_name: str
    dataset_id: str
    minimum: float
    schema_version: int
    discount: float
    column: str
    status: LenientReplayPreferenceStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case LenientReplayPreferenceStatus.CLOSED:
                return True
        return False

    def can_move_to(self, next_: LenientReplayPreferenceStatus) -> bool:
        match self.status:
            case LenientReplayPreferenceStatus.DRAFT:
                return next_ == LenientReplayPreferenceStatus.ACTIVE or next_ == LenientReplayPreferenceStatus.SUSPENDED
            case LenientReplayPreferenceStatus.PENDING:
                match next_:
                    case LenientReplayPreferenceStatus.SUSPENDED | LenientReplayPreferenceStatus.CLOSED:
                        return True
                return False
            case LenientReplayPreferenceStatus.ACTIVE:
                match next_:
                    case LenientReplayPreferenceStatus.SUSPENDED | LenientReplayPreferenceStatus.CLOSED:
                        return True
                return False
            case LenientReplayPreferenceStatus.SUSPENDED:
                match next_:
                    case LenientReplayPreferenceStatus.CLOSED:
                        return True
                return False
        return False

    def move_to(self, next_: LenientReplayPreferenceStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"lenient replay preference {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.schema_version += 1

    def label(self) -> str:
        return f"{self.code} / {self.title}"

    def projected_value(self) -> float:
        return round(self.accuracy - self.discount, 2)

    def copy(self) -> LenientReplayPreference:
        return LenientReplayPreference(
            code=self.code,
            title=self.title,
            accuracy=self.accuracy,
            feature_name=self.feature_name,
            dataset_id=self.dataset_id,
            minimum=self.minimum,
            schema_version=self.schema_version,
            discount=self.discount,
            column=self.column,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.title)


def new_lenient_replay_preference(code: str, title: str) -> LenientReplayPreference:
    """Starts a lenient replay preference in status draft."""
    return LenientReplayPreference(
        code=code,
        title=title,
        accuracy=0.0,
        feature_name="",
        dataset_id="",
        minimum=0.0,
        schema_version=0,
        discount=0.0,
        column="",
        status=LenientReplayPreferenceStatus.DRAFT,
    )


class LenientReplayPreferenceRule(Protocol):
    """A rule a lenient replay preference must pass. Check returns its problems, or none."""

    def check(self, item: LenientReplayPreference) -> list[str]: ...


@dataclass
class LenientReplayPreferenceMinimumRangeRule:
    min: float
    max: float

    def check(self, item: LenientReplayPreference) -> list[str]:
        value = item.minimum
        problems: list[str] = []
        if value < self.min:
            problems.append(f"minimum {value} is below {self.min}")
        if value > self.max:
            problems.append(f"minimum {value} is above {self.max}")
        return problems


@dataclass
class LenientReplayPreferenceCodePrefixRule:
    prefix: str

    def check(self, item: LenientReplayPreference) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class LenientReplayPreferenceRequiredTitleRule:
    message: str

    def check(self, item: LenientReplayPreference) -> list[str]:
        if item.title.strip() == "":
            return [self.message]
        return []


@dataclass
class LenientReplayPreferenceValidator:
    """Runs every rule of a lenient replay preference."""

    rules: list[LenientReplayPreferenceRule]

    def validate(self, item: LenientReplayPreference) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: LenientReplayPreference) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[LenientReplayPreference]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_lenient_replay_preference_validator() -> LenientReplayPreferenceValidator:
    return LenientReplayPreferenceValidator(
        rules=[LenientReplayPreferenceMinimumRangeRule(min=7.0, max=2046.7), LenientReplayPreferenceCodePrefixRule(prefix="Q"), LenientReplayPreferenceRequiredTitleRule(message="lenient replay preference needs a value")],
    )


class LenientReplayPreferenceStore(Protocol):
    """Keeps lenient replay preferences by code."""

    def find(self, code: str) -> LenientReplayPreference | None: ...

    def save(self, item: LenientReplayPreference) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[LenientReplayPreference]: ...


@dataclass
class MemoryLenientReplayPreferenceStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, LenientReplayPreference]
    order: list[str]

    def find(self, code: str) -> LenientReplayPreference | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: LenientReplayPreference) -> None:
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

    def list(self) -> list[LenientReplayPreference]:
        out: list[LenientReplayPreference] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_lenient_replay_preference_store() -> LenientReplayPreferenceStore:
    return MemoryLenientReplayPreferenceStore(items={}, order=[])


@dataclass
class CachedLenientReplayPreferenceStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryLenientReplayPreferenceStore
    entries: dict[str, LenientReplayPreference]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> LenientReplayPreference | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> LenientReplayPreference | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: LenientReplayPreference) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[LenientReplayPreference]:
        return self.inner.list()


def new_cached_lenient_replay_preference_store(
    inner: MemoryLenientReplayPreferenceStore,
    ttl: int,
    clock: Clock,
) -> LenientReplayPreferenceStore:
    return CachedLenientReplayPreferenceStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class LenientReplayPreferenceQuery:
    """Selects lenient replay preferences. Empty fields match all."""

    title: str
    min_discount: float
    statuses: list[str]
    limit: int

    def matches(self, item: LenientReplayPreference) -> bool:
        if self.title != "" and normalize(item.title) != normalize(self.title):
            return False
        if item.discount < self.min_discount:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[LenientReplayPreference]) -> list[LenientReplayPreference]:
        matched: list[LenientReplayPreference] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_lenient_replay_preferences(
    store: LenientReplayPreferenceStore,
    query: LenientReplayPreferenceQuery,
) -> list[LenientReplayPreference]:
    return query.apply(store.list())


class LenientReplayPreferenceFactor(Protocol):
    """One step of the lenient replay preference calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: LenientReplayPreference, value: float) -> float: ...


@dataclass
class CapLenientReplayPreferenceAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: LenientReplayPreference, value: float) -> float:
        return min(value, self.cap)


@dataclass
class TieredLenientReplayPreferenceAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: LenientReplayPreference, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class FlaggedLenientReplayPreferenceAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: LenientReplayPreference, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class LenientReplayPreferenceEngine:
    """Runs the lenient replay preference steps in order and keeps a trace of each."""

    steps: list[LenientReplayPreferenceFactor]
    trace: list[str]
    floor: float
    ceiling: float

    def run(self, item: LenientReplayPreference) -> float:
        current = item.projected_value()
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

    def evaluate_all(self, items: list[LenientReplayPreference]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.run(item)
        return results


def default_lenient_replay_preference_engine(flags: Registry) -> LenientReplayPreferenceEngine:
    return LenientReplayPreferenceEngine(
        steps=[CapLenientReplayPreferenceAdjuster(cap=26643.0), TieredLenientReplayPreferenceAdjuster(bounds=[1678.0, 2152.0, 5438.0, 7527.0], rates=[1.05, 1.01, 1.15, 1.02]), FlaggedLenientReplayPreferenceAdjuster(flags=flags, flag="lenient-replay-preference-regional", percent=7.5)],
        trace=[],
        floor=1.5,
        ceiling=89086.4,
    )


@dataclass
class LenientReplayPreferenceView:
    """How screens and exports show a lenient replay preference."""

    code: str
    title: str
    accuracy: str
    feature_name_text: str
    dataset_id: str
    minimum_text: str
    schema_version_text: str
    discount: str
    column_text: str
    status_label: str


def to_lenient_replay_preference_view(item: LenientReplayPreference) -> LenientReplayPreferenceView:
    return LenientReplayPreferenceView(
        code=item.code,
        title=item.title,
        accuracy=format(item.accuracy, ".2f"),
        feature_name_text=item.feature_name,
        dataset_id=truncate(item.dataset_id, 80),
        minimum_text=format(item.minimum, ".2f"),
        schema_version_text=str(item.schema_version),
        discount=format(item.discount, ".2f"),
        column_text=item.column,
        status_label=f"{item.status}".upper(),
    )


def to_lenient_replay_preference_views(items: list[LenientReplayPreference]) -> list[LenientReplayPreferenceView]:
    views: list[LenientReplayPreferenceView] = []
    for item in items:
        views.append(to_lenient_replay_preference_view(item))
    return views


def sum_lenient_replay_preference_view(view: LenientReplayPreferenceView) -> float:
    parsed_accuracy = float(view.accuracy)
    parsed_minimum = float(view.minimum_text)
    parsed_schema_version = int(view.schema_version_text)
    return parsed_accuracy + parsed_minimum + float(parsed_schema_version)


@dataclass
class LenientReplayPreferenceReport:
    """Totals of lenient replay preferences by title."""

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


def build_lenient_replay_preference_report(
    title: str,
    items: list[LenientReplayPreference],
    clock: Clock,
) -> LenientReplayPreferenceReport:
    groups: dict[str, list[LenientReplayPreference]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[LenientReplayPreference] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.projected_value()), 2)
        counts[key] = len(members)
    return LenientReplayPreferenceReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class LenientReplayPreferenceWorkflow:
    """Moves lenient replay preferences through their life cycle and keeps a journal of what it did."""

    store: LenientReplayPreferenceStore
    validator: LenientReplayPreferenceValidator
    clock: Clock
    journal: list[str]
    engine: LenientReplayPreferenceEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def open(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"lenient replay preference {code} not found")
        self.validator.require_valid(item)
        item.move_to(LenientReplayPreferenceStatus.PENDING)
        self.store.save(item)
        self._note(f"{code} is pending")

    def complete(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"lenient replay preference {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(LenientReplayPreferenceStatus.CLOSED)
        self.store.save(item)
        self._note(f"{code} is closed: {reason}")

    def estimate(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"lenient replay preference {code} not found")
        result = self.engine.run(item)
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


def new_lenient_replay_preference_workflow(
    store: LenientReplayPreferenceStore,
    clock: Clock,
    flags: Registry,
) -> LenientReplayPreferenceWorkflow:
    return LenientReplayPreferenceWorkflow(
        store=store,
        validator=default_lenient_replay_preference_validator(),
        clock=clock,
        journal=[],
        engine=default_lenient_replay_preference_engine(flags),
    )


def lenient_replay_preference_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 300:
        return 0
    return span // 60


def lenient_replay_preference_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 99)) * 0.94
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def summarize_default_dead_letter_metrics_for_preference(items: list[DefaultDeadLetterMetric]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.projected_volume()
    return totals


def derive_lenient_replay_preferences_from_metric(
    items: list[DefaultDeadLetterMetric],
) -> list[LenientReplayPreference]:
    out: list[LenientReplayPreference] = []
    for item in items:
        derived = new_lenient_replay_preference(item.code + "-next", item.display_label())
        out.append(derived)
    return out


def rank_lenient_replay_preference(item: LenientReplayPreference) -> str:
    return classify_tiered_dead_letter_threshold(item.projected_value())

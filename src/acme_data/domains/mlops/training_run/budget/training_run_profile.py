"""Training run profiles: the record, its validation rules, stores, calculation, views, reports, workflow, policies,
and what it derives from other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.mlops.evaluation.forecast.batched_evaluation_forecast import (
    classify_batched_evaluation_forecast,
)
from acme_data.domains.mlops.evaluation.forecast.evaluation_entry import EvaluationEntry
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take
from acme_data.kit.numbers import clamp_float, percent, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class TrainingRunProfileStatus(StrEnum):
    """Where a training run profile is in its life cycle."""

    NEW = "new"
    QUEUED = "queued"
    RUNNING = "running"
    DONE = "done"
    FAILED = "failed"


@dataclass
class TrainingRunProfile:
    """The record of a training run profile and its current status."""

    code: str
    title: str
    version: int
    name: str
    dataset_id: str
    cost: float
    status: TrainingRunProfileStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case TrainingRunProfileStatus.FAILED:
                return True
        return False

    def can_move_to(self, next_: TrainingRunProfileStatus) -> bool:
        match self.status:
            case TrainingRunProfileStatus.NEW:
                match next_:
                    case TrainingRunProfileStatus.QUEUED:
                        return True
                return False
            case TrainingRunProfileStatus.QUEUED:
                return next_ == TrainingRunProfileStatus.DONE or next_ == TrainingRunProfileStatus.FAILED
            case TrainingRunProfileStatus.RUNNING:
                return next_ == TrainingRunProfileStatus.FAILED
            case TrainingRunProfileStatus.DONE:
                match next_:
                    case TrainingRunProfileStatus.FAILED:
                        return True
                return False
        return False

    def move_to(self, next_: TrainingRunProfileStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"training run profile {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.version += 1

    def label(self) -> str:
        return f"{self.code}: {self.title}"

    def weighted_value(self) -> float:
        return round(self.cost + float(self.version), 2)

    def copy(self) -> TrainingRunProfile:
        return TrainingRunProfile(
            code=self.code,
            title=self.title,
            version=self.version,
            name=self.name,
            dataset_id=self.dataset_id,
            cost=self.cost,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.title)


def new_training_run_profile(code: str, title: str) -> TrainingRunProfile:
    """Starts a training run profile in status new."""
    return TrainingRunProfile(
        code=code,
        title=title,
        version=0,
        name="",
        dataset_id="",
        cost=0.0,
        status=TrainingRunProfileStatus.NEW,
    )


class TrainingRunProfileRule(Protocol):
    """A rule a training run profile must pass. Check returns its problems, or none."""

    def check(self, item: TrainingRunProfile) -> list[str]: ...


@dataclass
class TrainingRunProfileTitleLengthRule:
    max_length: int

    def check(self, item: TrainingRunProfile) -> list[str]:
        size = len(item.title)
        if size > self.max_length:
            return [f"title is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class TrainingRunProfileCodePrefixRule:
    prefix: str

    def check(self, item: TrainingRunProfile) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class TrainingRunProfileVersionRangeRule:
    min: int
    max: int

    def check(self, item: TrainingRunProfile) -> list[str]:
        value = item.version
        problems: list[str] = []
        if value < self.min:
            problems.append(f"version {value} is below {self.min}")
        if value > self.max:
            problems.append(f"version {value} is above {self.max}")
        return problems


@dataclass
class TrainingRunProfileValidator:
    """Runs every rule of a training run profile."""

    rules: list[TrainingRunProfileRule]

    def validate(self, item: TrainingRunProfile) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: TrainingRunProfile) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[TrainingRunProfile]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_training_run_profile_validator() -> TrainingRunProfileValidator:
    return TrainingRunProfileValidator(
        rules=[TrainingRunProfileTitleLengthRule(max_length=86400), TrainingRunProfileCodePrefixRule(prefix="Q"), TrainingRunProfileVersionRangeRule(min=80, max=3600)],
    )


class TrainingRunProfileStore(Protocol):
    """Keeps training run profiles by code."""

    def find(self, code: str) -> TrainingRunProfile | None: ...

    def save(self, item: TrainingRunProfile) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[TrainingRunProfile]: ...


@dataclass
class MemoryTrainingRunProfileStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, TrainingRunProfile]
    order: list[str]

    def find(self, code: str) -> TrainingRunProfile | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: TrainingRunProfile) -> None:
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

    def list(self) -> list[TrainingRunProfile]:
        out: list[TrainingRunProfile] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_training_run_profile_store() -> TrainingRunProfileStore:
    return MemoryTrainingRunProfileStore(items={}, order=[])


@dataclass
class CachedTrainingRunProfileStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryTrainingRunProfileStore
    entries: dict[str, TrainingRunProfile]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> TrainingRunProfile | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> TrainingRunProfile | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: TrainingRunProfile) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[TrainingRunProfile]:
        return self.inner.list()


def new_cached_training_run_profile_store(
    inner: MemoryTrainingRunProfileStore,
    ttl: int,
    clock: Clock,
) -> TrainingRunProfileStore:
    return CachedTrainingRunProfileStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class TrainingRunProfileQuery:
    """Selects training run profiles. Empty fields match all."""

    title: str
    min_version: int
    statuses: list[str]
    limit: int

    def matches(self, item: TrainingRunProfile) -> bool:
        if self.title != "" and normalize(item.title) != normalize(self.title):
            return False
        if item.version < self.min_version:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[TrainingRunProfile]) -> list[TrainingRunProfile]:
        matched: list[TrainingRunProfile] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_training_run_profiles(
    store: TrainingRunProfileStore,
    query: TrainingRunProfileQuery,
) -> list[TrainingRunProfile]:
    return query.apply(store.list())


class TrainingRunProfileAdjuster(Protocol):
    """One step of the training run profile calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: TrainingRunProfile, value: float) -> float: ...


@dataclass
class RoundingTrainingRunProfileAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: TrainingRunProfile, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class MinimumTrainingRunProfileAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: TrainingRunProfile, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class TieredTrainingRunProfileAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: TrainingRunProfile, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class TitleTrainingRunProfileAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by title"

    def adjust(self, item: TrainingRunProfile, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class TrainingRunProfileVersionOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus version times {self.weight}"

    def adjust(self, item: TrainingRunProfile, value: float) -> float:
        return value + float(item.version) * self.weight


@dataclass
class TrainingRunProfileEngine:
    """Runs the training run profile steps in order and keeps a trace of each."""

    steps: list[TrainingRunProfileAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def run(self, item: TrainingRunProfile) -> float:
        current = item.weighted_value()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[TrainingRunProfile]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.run(item)
        return results


def default_training_run_profile_engine() -> TrainingRunProfileEngine:
    return TrainingRunProfileEngine(
        steps=[RoundingTrainingRunProfileAdjuster(step=1.0), MinimumTrainingRunProfileAdjuster(minimum=19.6), TieredTrainingRunProfileAdjuster(bounds=[2740.0, 4978.0, 7398.0], rates=[1.01, 1.08, 1.14]), TitleTrainingRunProfileAdjuster(factors={"east": 0.85}), TrainingRunProfileVersionOffsetAdjuster(weight=1.39)],
        trace=[],
        floor=1.5,
        ceiling=18923.8,
    )


@dataclass
class TrainingRunProfileView:
    """How screens and exports show a training run profile."""

    code_text: str
    title_text: str
    version: str
    name_text: str
    dataset_id: str
    cost_text: str
    status_label: str


def to_training_run_profile_view(item: TrainingRunProfile) -> TrainingRunProfileView:
    return TrainingRunProfileView(
        code_text=truncate(item.code, 120),
        title_text=item.title,
        version=str(item.version),
        name_text=item.name,
        dataset_id=item.dataset_id,
        cost_text=format(item.cost, ".2f"),
        status_label=f"{item.status}".upper(),
    )


def to_training_run_profile_views(items: list[TrainingRunProfile]) -> list[TrainingRunProfileView]:
    views: list[TrainingRunProfileView] = []
    for item in items:
        views.append(to_training_run_profile_view(item))
    return views


def sum_training_run_profile_view(view: TrainingRunProfileView) -> float:
    parsed_version = int(view.version)
    parsed_cost = float(view.cost_text)
    return float(parsed_version) + parsed_cost


@dataclass
class TrainingRunProfileReport:
    """Totals of training run profiles by title."""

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


def build_training_run_profile_report(
    title: str,
    items: list[TrainingRunProfile],
    clock: Clock,
) -> TrainingRunProfileReport:
    groups: dict[str, list[TrainingRunProfile]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[TrainingRunProfile] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.weighted_value()), 2)
        counts[key] = len(members)
    return TrainingRunProfileReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class TrainingRunProfileManager:
    """Moves training run profiles through their life cycle and keeps a journal of what it did."""

    store: TrainingRunProfileStore
    validator: TrainingRunProfileValidator
    clock: Clock
    journal: list[str]
    engine: TrainingRunProfileEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def advance(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"training run profile {code} not found")
        self.validator.require_valid(item)
        item.move_to(TrainingRunProfileStatus.QUEUED)
        self.store.save(item)
        self._note(f"{code} is queued")

    def close(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"training run profile {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(TrainingRunProfileStatus.FAILED)
        self.store.save(item)
        self._note(f"{code} is failed: {reason}")

    def estimate(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"training run profile {code} not found")
        result = self.engine.run(item)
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


def new_training_run_profile_manager(store: TrainingRunProfileStore, clock: Clock) -> TrainingRunProfileManager:
    return TrainingRunProfileManager(
        store=store,
        validator=default_training_run_profile_validator(),
        clock=clock,
        journal=[],
        engine=default_training_run_profile_engine(),
    )


def training_run_profile_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 9545.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 9545.0:
            break
        spent += amount
        accepted += 1
    return accepted


def classify_training_run_profile(score: float) -> str:
    """Names the band a training run profile score falls in."""
    if score < 15.9:
        return "ok"
    if score < 64.4:
        return "elevated"
    if score < 81.8:
        return "low"
    return "watch"


def probe_training_run_profile() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("training-run-profile")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 1)
    except ValueError:
        return -1
    calls += used
    return calls


def training_run_profile_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    # No grace period.
    return span // 60


def summarize_evaluation_entries_for_profile(items: list[EvaluationEntry]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.projected_value()
    return totals


def derive_training_run_profiles_from_entry(items: list[EvaluationEntry]) -> list[TrainingRunProfile]:
    out: list[TrainingRunProfile] = []
    for item in items:
        derived = new_training_run_profile(item.code + "-plan", item.display_label())
        out.append(derived)
    return out


def score_training_run_profile(item: TrainingRunProfile) -> str:
    return classify_batched_evaluation_forecast(item.weighted_value())

"""Guardrail targets: the record, its stores, calculation, views, policies, and what it derives from other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.experimentation.analysis.manifests.analysis_forecast import AnalysisForecast
from acme_data.domains.experimentation.analysis.manifests.analysis_mapping import normalize_analysis_mapping_code
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.numbers import clamp_float, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize, truncate


class GuardrailTargetStatus(StrEnum):
    """Where a guardrail target is in its life cycle."""

    NEW = "new"
    QUEUED = "queued"
    RUNNING = "running"
    DONE = "done"
    FAILED = "failed"


@dataclass
class GuardrailTarget:
    """A guardrail target as the guardrail team keeps it."""

    code: str
    label: str
    feature_name: str
    model_id: str
    duration_minutes: int
    description: str
    margin: float
    active: bool
    revision: int
    timezone: str
    status: GuardrailTargetStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case GuardrailTargetStatus.FAILED:
                return True
        return False

    def can_move_to(self, next_: GuardrailTargetStatus) -> bool:
        match self.status:
            case GuardrailTargetStatus.NEW:
                match next_:
                    case GuardrailTargetStatus.DONE | GuardrailTargetStatus.FAILED:
                        return True
                return False
            case GuardrailTargetStatus.QUEUED:
                return next_ == GuardrailTargetStatus.DONE
            case GuardrailTargetStatus.RUNNING:
                return next_ == GuardrailTargetStatus.DONE or next_ == GuardrailTargetStatus.FAILED
            case GuardrailTargetStatus.DONE:
                return next_ == GuardrailTargetStatus.FAILED
        return False

    def move_to(self, next_: GuardrailTargetStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"guardrail target {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.revision += 1

    def display_label(self) -> str:
        return f"{'guardrail target'} {self.code}"

    def net_exposure(self) -> float:
        return round(float(self.revision) + float(self.duration_minutes), 2)

    def copy(self) -> GuardrailTarget:
        return GuardrailTarget(
            code=self.code,
            label=self.label,
            feature_name=self.feature_name,
            model_id=self.model_id,
            duration_minutes=self.duration_minutes,
            description=self.description,
            margin=self.margin,
            active=self.active,
            revision=self.revision,
            timezone=self.timezone,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.label)


def new_guardrail_target(code: str, label: str) -> GuardrailTarget:
    """Starts a guardrail target in status new."""
    return GuardrailTarget(
        code=code,
        label=label,
        feature_name="",
        model_id="",
        duration_minutes=0,
        description="",
        margin=0.0,
        active=False,
        revision=0,
        timezone="",
        status=GuardrailTargetStatus.NEW,
    )


class GuardrailTargetStore(Protocol):
    """Keeps guardrail targets by code."""

    def find(self, code: str) -> GuardrailTarget | None: ...

    def save(self, item: GuardrailTarget) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[GuardrailTarget]: ...


@dataclass
class MemoryGuardrailTargetStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, GuardrailTarget]
    order: list[str]

    def find(self, code: str) -> GuardrailTarget | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: GuardrailTarget) -> None:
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

    def list(self) -> list[GuardrailTarget]:
        out: list[GuardrailTarget] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_guardrail_target_store() -> GuardrailTargetStore:
    return MemoryGuardrailTargetStore(items={}, order=[])


@dataclass
class CachedGuardrailTargetStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryGuardrailTargetStore
    entries: dict[str, GuardrailTarget]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> GuardrailTarget | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> GuardrailTarget | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: GuardrailTarget) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[GuardrailTarget]:
        return self.inner.list()


def new_cached_guardrail_target_store(
    inner: MemoryGuardrailTargetStore,
    ttl: int,
    clock: Clock,
) -> GuardrailTargetStore:
    return CachedGuardrailTargetStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class GuardrailTargetQuery:
    """Selects guardrail targets. Empty fields match all."""

    label: str
    min_duration_minutes: int
    statuses: list[str]
    limit: int

    def matches(self, item: GuardrailTarget) -> bool:
        if self.label != "" and normalize(item.label) != normalize(self.label):
            return False
        if item.duration_minutes < self.min_duration_minutes:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[GuardrailTarget]) -> list[GuardrailTarget]:
        matched: list[GuardrailTarget] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_guardrail_targets(store: GuardrailTargetStore, query: GuardrailTargetQuery) -> list[GuardrailTarget]:
    return query.apply(store.list())


class GuardrailTargetAdjuster(Protocol):
    """One step of the guardrail target calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: GuardrailTarget, value: float) -> float: ...


@dataclass
class RoundingGuardrailTargetAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: GuardrailTarget, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class PercentGuardrailTargetAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: GuardrailTarget, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class TieredGuardrailTargetAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: GuardrailTarget, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class GuardrailTargetMarginOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus margin times {self.weight}"

    def adjust(self, item: GuardrailTarget, value: float) -> float:
        return value + item.margin * self.weight


@dataclass
class MinimumGuardrailTargetAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: GuardrailTarget, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class GuardrailTargetEngine:
    """Runs the guardrail target steps in order and keeps a trace of each."""

    steps: list[GuardrailTargetAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def compute(self, item: GuardrailTarget) -> float:
        current = item.net_exposure()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[GuardrailTarget]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.compute(item)
        return results


def default_guardrail_target_engine() -> GuardrailTargetEngine:
    return GuardrailTargetEngine(
        steps=[RoundingGuardrailTargetAdjuster(step=0.1), PercentGuardrailTargetAdjuster(percent=-17.5), TieredGuardrailTargetAdjuster(bounds=[7137.0, 8346.0], rates=[0.83, 0.87]), GuardrailTargetMarginOffsetAdjuster(weight=0.84), MinimumGuardrailTargetAdjuster(minimum=14.8)],
        trace=[],
        floor=4.2,
        ceiling=3174.7,
    )


@dataclass
class GuardrailTargetView:
    """How screens and exports show a guardrail target."""

    code: str
    label: str
    feature_name_text: str
    model_id: str
    duration_minutes: str
    description: str
    margin_text: str
    active_text: str
    revision_text: str
    timezone_text: str
    status_label: str


def to_guardrail_target_view(item: GuardrailTarget) -> GuardrailTargetView:
    return GuardrailTargetView(
        code=item.code,
        label=truncate(item.label, 40),
        feature_name_text=item.feature_name,
        model_id=item.model_id,
        duration_minutes=str(item.duration_minutes),
        description=item.description,
        margin_text=format(item.margin, ".2f"),
        active_text=f"{item.active}",
        revision_text=str(item.revision),
        timezone_text=item.timezone,
        status_label=f"{item.status}".upper(),
    )


def to_guardrail_target_views(items: list[GuardrailTarget]) -> list[GuardrailTargetView]:
    views: list[GuardrailTargetView] = []
    for item in items:
        views.append(to_guardrail_target_view(item))
    return views


def sum_guardrail_target_view(view: GuardrailTargetView) -> float:
    parsed_duration_minutes = int(view.duration_minutes)
    parsed_margin = float(view.margin_text)
    parsed_revision = int(view.revision_text)
    return float(parsed_duration_minutes) + parsed_margin + float(parsed_revision)


def guardrail_target_bucket(value: float) -> str:
    lower = round_to(value - 50.0, 100.0)
    return f"{lower}-{lower + 100.0}"


def probe_guardrail_target() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("guardrail-target")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 2)
    except ValueError:
        return -1
    calls += used
    return calls


def guardrail_target_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 83844.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 83844.0:
            break
        spent += amount
        accepted += 1
    return accepted


def summarize_analysis_forecasts_for_target(items: list[AnalysisForecast]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.effective_exposure()
    return totals


def derive_guardrail_targets_from_forecast(items: list[AnalysisForecast]) -> list[GuardrailTarget]:
    out: list[GuardrailTarget] = []
    for item in items:
        derived = new_guardrail_target(item.code + "-copy", item.display_label())
        out.append(derived)
    return out


def allocate_guardrail_target(item: GuardrailTarget) -> str:
    return normalize_analysis_mapping_code(item.code)

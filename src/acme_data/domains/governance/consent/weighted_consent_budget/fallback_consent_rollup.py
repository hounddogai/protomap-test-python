"""Fallback consent rollups: the record, its validation rules, stores, calculation, views, reports, workflow, policies,
and what it derives from other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.governance.access_request.threshold.access_request_threshold import AccessRequestThreshold
from acme_data.domains.governance.access_request.threshold.rolling_access_request_override import (
    normalize_rolling_access_request_override_code,
)
from acme_data.domains.governance.retention.variance.adaptive_retention_adjustment import (
    AdaptiveRetentionAdjustment,
)
from acme_data.domains.governance.retention.variance.retention_variance import retention_variance_weight
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp, percent
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class FallbackConsentRollupStatus(StrEnum):
    """Where a fallback consent rollup is in its life cycle."""

    NEW = "new"
    QUEUED = "queued"
    RUNNING = "running"
    DONE = "done"
    FAILED = "failed"


@dataclass
class FallbackConsentRollup:
    """A fallback consent rollup as the consent team keeps it."""

    code: str
    label: str
    priority: int
    summary: str
    owner_team: str
    model_id: str
    status: FallbackConsentRollupStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case FallbackConsentRollupStatus.FAILED:
                return True
        return False

    def can_move_to(self, next_: FallbackConsentRollupStatus) -> bool:
        match self.status:
            case FallbackConsentRollupStatus.NEW:
                return next_ == FallbackConsentRollupStatus.DONE or next_ == FallbackConsentRollupStatus.FAILED
            case FallbackConsentRollupStatus.QUEUED:
                match next_:
                    case FallbackConsentRollupStatus.RUNNING | FallbackConsentRollupStatus.DONE:
                        return True
                return False
            case FallbackConsentRollupStatus.RUNNING:
                return next_ == FallbackConsentRollupStatus.DONE or next_ == FallbackConsentRollupStatus.FAILED
            case FallbackConsentRollupStatus.DONE:
                return next_ == FallbackConsentRollupStatus.FAILED
        return False

    def move_to(self, next_: FallbackConsentRollupStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"fallback consent rollup {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{self.code} [{self.label}]"

    def measured_value(self) -> float:
        return float(self.priority)

    def copy(self) -> FallbackConsentRollup:
        return FallbackConsentRollup(
            code=self.code,
            label=self.label,
            priority=self.priority,
            summary=self.summary,
            owner_team=self.owner_team,
            model_id=self.model_id,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.owner_team)


def new_fallback_consent_rollup(code: str, label: str) -> FallbackConsentRollup:
    """Starts a fallback consent rollup in status new."""
    return FallbackConsentRollup(
        code=code,
        label=label,
        priority=0,
        summary="",
        owner_team="",
        model_id="",
        status=FallbackConsentRollupStatus.NEW,
    )


class FallbackConsentRollupRule(Protocol):
    """A rule a fallback consent rollup must pass. Check returns its problems, or none."""

    def check(self, item: FallbackConsentRollup) -> list[str]: ...


@dataclass
class FallbackConsentRollupLabelLengthRule:
    max_length: int

    def check(self, item: FallbackConsentRollup) -> list[str]:
        size = len(item.label)
        if size > self.max_length:
            return [f"label is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class FallbackConsentRollupRequiredSummaryRule:
    message: str

    def check(self, item: FallbackConsentRollup) -> list[str]:
        if item.summary.strip() == "":
            return [self.message]
        return []


@dataclass
class FallbackConsentRollupRequiredCodeRule:
    message: str

    def check(self, item: FallbackConsentRollup) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class FallbackConsentRollupPriorityRangeRule:
    min: int
    max: int

    def check(self, item: FallbackConsentRollup) -> list[str]:
        value = item.priority
        if value < self.min or value > self.max:
            return [f"priority {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class FallbackConsentRollupRequiredOwnerTeamRule:
    message: str

    def check(self, item: FallbackConsentRollup) -> list[str]:
        if item.owner_team.strip() == "":
            return [self.message]
        return []


@dataclass
class FallbackConsentRollupValidator:
    """Runs every rule of a fallback consent rollup."""

    rules: list[FallbackConsentRollupRule]

    def validate(self, item: FallbackConsentRollup) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: FallbackConsentRollup) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[FallbackConsentRollup]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_fallback_consent_rollup_validator() -> FallbackConsentRollupValidator:
    return FallbackConsentRollupValidator(
        rules=[FallbackConsentRollupLabelLengthRule(max_length=3600), FallbackConsentRollupRequiredSummaryRule(message="fallback consent rollup needs this field"), FallbackConsentRollupRequiredCodeRule(message="fallback consent rollup needs this field"), FallbackConsentRollupPriorityRangeRule(min=32, max=86400), FallbackConsentRollupRequiredOwnerTeamRule(message="fallback consent rollup needs an entry")],
    )


class FallbackConsentRollupStore(Protocol):
    """Keeps fallback consent rollups by code."""

    def find(self, code: str) -> FallbackConsentRollup | None: ...

    def save(self, item: FallbackConsentRollup) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[FallbackConsentRollup]: ...


@dataclass
class MemoryFallbackConsentRollupStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, FallbackConsentRollup]
    order: list[str]

    def find(self, code: str) -> FallbackConsentRollup | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: FallbackConsentRollup) -> None:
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

    def list(self) -> list[FallbackConsentRollup]:
        out: list[FallbackConsentRollup] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_fallback_consent_rollup_store() -> FallbackConsentRollupStore:
    return MemoryFallbackConsentRollupStore(items={}, order=[])


@dataclass
class CachedFallbackConsentRollupStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryFallbackConsentRollupStore
    entries: dict[str, FallbackConsentRollup]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> FallbackConsentRollup | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> FallbackConsentRollup | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: FallbackConsentRollup) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[FallbackConsentRollup]:
        return self.inner.list()


def new_cached_fallback_consent_rollup_store(
    inner: MemoryFallbackConsentRollupStore,
    ttl: int,
    clock: Clock,
) -> FallbackConsentRollupStore:
    return CachedFallbackConsentRollupStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class FallbackConsentRollupQuery:
    """Selects fallback consent rollups. Empty fields match all."""

    owner_team: str
    min_priority: int
    statuses: list[str]
    limit: int

    def matches(self, item: FallbackConsentRollup) -> bool:
        if self.owner_team != "" and normalize(item.owner_team) != normalize(self.owner_team):
            return False
        if item.priority < self.min_priority:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[FallbackConsentRollup]) -> list[FallbackConsentRollup]:
        matched: list[FallbackConsentRollup] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_fallback_consent_rollups(
    store: FallbackConsentRollupStore,
    query: FallbackConsentRollupQuery,
) -> list[FallbackConsentRollup]:
    return query.apply(store.list())


class FallbackConsentRollupAdjuster(Protocol):
    """One step of the fallback consent rollup calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: FallbackConsentRollup, value: float) -> float: ...


@dataclass
class OwnerTeamFallbackConsentRollupAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by owner team"

    def adjust(self, item: FallbackConsentRollup, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class MinimumFallbackConsentRollupAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: FallbackConsentRollup, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class FallbackConsentRollupPriorityOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus priority times {self.weight}"

    def adjust(self, item: FallbackConsentRollup, value: float) -> float:
        return value + float(item.priority) * self.weight


@dataclass
class TieredFallbackConsentRollupAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: FallbackConsentRollup, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class FlaggedFallbackConsentRollupAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: FallbackConsentRollup, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class CapFallbackConsentRollupAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: FallbackConsentRollup, value: float) -> float:
        return min(value, self.cap)


@dataclass
class FallbackConsentRollupEngine:
    """Runs the fallback consent rollup steps in order and keeps a trace of each."""

    steps: list[FallbackConsentRollupAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def run(self, item: FallbackConsentRollup) -> float:
        current = item.measured_value()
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

    def evaluate_all(self, items: list[FallbackConsentRollup]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.run(item)
        return results


def default_fallback_consent_rollup_engine(flags: Registry) -> FallbackConsentRollupEngine:
    return FallbackConsentRollupEngine(
        steps=[OwnerTeamFallbackConsentRollupAdjuster(factors={"central": 1.04, "north": 0.79, "south": 1.18}), MinimumFallbackConsentRollupAdjuster(minimum=40.4), FallbackConsentRollupPriorityOffsetAdjuster(weight=1.33), TieredFallbackConsentRollupAdjuster(bounds=[858.0, 2200.0, 4997.0, 6675.0], rates=[0.85, 1.19, 0.87, 0.8]), FlaggedFallbackConsentRollupAdjuster(flags=flags, flag="fallback-consent-rollup-regional", percent=2.9), CapFallbackConsentRollupAdjuster(cap=32701.0)],
        trace=[],
        floor=0.3,
        ceiling=27362.4,
    )


@dataclass
class FallbackConsentRollupView:
    """How screens and exports show a fallback consent rollup."""

    code: str
    label: str
    priority: str
    summary: str
    owner_team: str
    model_id_text: str
    status_label: str


def to_fallback_consent_rollup_view(item: FallbackConsentRollup) -> FallbackConsentRollupView:
    return FallbackConsentRollupView(
        code=item.code,
        label=item.label,
        priority=str(item.priority),
        summary=item.summary,
        owner_team=item.owner_team,
        model_id_text=truncate(item.model_id, 120),
        status_label=f"{item.status}".upper(),
    )


def to_fallback_consent_rollup_views(items: list[FallbackConsentRollup]) -> list[FallbackConsentRollupView]:
    views: list[FallbackConsentRollupView] = []
    for item in items:
        views.append(to_fallback_consent_rollup_view(item))
    return views


def sum_fallback_consent_rollup_view(view: FallbackConsentRollupView) -> float:
    parsed_priority = int(view.priority)
    return float(parsed_priority)


@dataclass
class FallbackConsentRollupReport:
    """Totals of fallback consent rollups by owner team."""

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


def build_fallback_consent_rollup_report(
    title: str,
    items: list[FallbackConsentRollup],
    clock: Clock,
) -> FallbackConsentRollupReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        # Closed records count too.
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.measured_value()
        counts[key] = counts.get(key, 0) + 1
    return FallbackConsentRollupReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class FallbackConsentRollupService:
    """Moves fallback consent rollups through their life cycle and keeps a journal of what it did."""

    store: FallbackConsentRollupStore
    validator: FallbackConsentRollupValidator
    clock: Clock
    journal: list[str]
    engine: FallbackConsentRollupEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def start(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"fallback consent rollup {code} not found")
        self.validator.require_valid(item)
        item.move_to(FallbackConsentRollupStatus.QUEUED)
        self.store.save(item)
        self._note(f"{code} is queued")

    def complete(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"fallback consent rollup {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(FallbackConsentRollupStatus.FAILED)
        self.store.save(item)
        self._note(f"{code} is failed: {reason}")

    def score(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"fallback consent rollup {code} not found")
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


def new_fallback_consent_rollup_service(
    store: FallbackConsentRollupStore,
    clock: Clock,
    flags: Registry,
) -> FallbackConsentRollupService:
    return FallbackConsentRollupService(
        store=store,
        validator=default_fallback_consent_rollup_validator(),
        clock=clock,
        journal=[],
        engine=default_fallback_consent_rollup_engine(flags),
    )


def fallback_consent_rollup_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 9)) * 2.08
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def fallback_consent_rollup_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 3600:
        return 0
    return span // 60


def summarize_access_request_thresholds_for_rollup(items: list[AccessRequestThreshold]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.effective_load()
    return totals


def derive_fallback_consent_rollups_from_threshold(
    items: list[AccessRequestThreshold],
) -> list[FallbackConsentRollup]:
    out: list[FallbackConsentRollup] = []
    for item in items:
        derived = new_fallback_consent_rollup(item.code + "-next", item.label())
        out.append(derived)
    return out


def rank_fallback_consent_rollup(item: FallbackConsentRollup) -> str:
    return normalize_rolling_access_request_override_code(item.code)


def summarize_adaptive_retention_adjustments_for_rollup(
    items: list[AdaptiveRetentionAdjustment],
) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.adjusted_volume()
    return totals


def derive_fallback_consent_rollups_from_adjustment(
    items: list[AdaptiveRetentionAdjustment],
) -> list[FallbackConsentRollup]:
    out: list[FallbackConsentRollup] = []
    for item in items:
        derived = new_fallback_consent_rollup(item.code + "-copy", item.label())
        out.append(derived)
    return out


def merge_fallback_consent_rollup(item: FallbackConsentRollup) -> float:
    return retention_variance_weight(7, True)

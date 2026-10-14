"""Primary retention metrics: the record, its validation rules, stores, calculation, views, workflow, and policies.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp_float, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize


class PrimaryRetentionMetricStatus(StrEnum):
    """Where a primary retention metric is in its life cycle."""

    PROPOSED = "proposed"
    APPROVED = "approved"
    REJECTED = "rejected"
    WITHDRAWN = "withdrawn"


@dataclass
class PrimaryRetentionMetric:
    """One primary retention metric, with what the planners need to act on it."""

    code: str
    label: str
    approved: bool
    bytes_scanned: int
    watermark: int
    owner_team: str
    status: PrimaryRetentionMetricStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case PrimaryRetentionMetricStatus.WITHDRAWN:
                return True
        return False

    def can_move_to(self, next_: PrimaryRetentionMetricStatus) -> bool:
        match self.status:
            case PrimaryRetentionMetricStatus.PROPOSED:
                return next_ == PrimaryRetentionMetricStatus.WITHDRAWN
            case PrimaryRetentionMetricStatus.APPROVED:
                match next_:
                    case PrimaryRetentionMetricStatus.REJECTED | PrimaryRetentionMetricStatus.WITHDRAWN:
                        return True
                return False
            case PrimaryRetentionMetricStatus.REJECTED:
                match next_:
                    case PrimaryRetentionMetricStatus.WITHDRAWN:
                        return True
                return False
        return False

    def move_to(self, next_: PrimaryRetentionMetricStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"primary retention metric {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{self.code}: {self.label}"

    def projected_exposure(self) -> float:
        return round(float(self.bytes_scanned) + float(self.watermark), 2)

    def copy(self) -> PrimaryRetentionMetric:
        return PrimaryRetentionMetric(
            code=self.code,
            label=self.label,
            approved=self.approved,
            bytes_scanned=self.bytes_scanned,
            watermark=self.watermark,
            owner_team=self.owner_team,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.owner_team)


def new_primary_retention_metric(code: str, label: str) -> PrimaryRetentionMetric:
    """Starts a primary retention metric in status proposed."""
    return PrimaryRetentionMetric(
        code=code,
        label=label,
        approved=False,
        bytes_scanned=0,
        watermark=0,
        owner_team="",
        status=PrimaryRetentionMetricStatus.PROPOSED,
    )


class PrimaryRetentionMetricRule(Protocol):
    """A rule a primary retention metric must pass. Check returns its problems, or none."""

    def check(self, item: PrimaryRetentionMetric) -> list[str]: ...


@dataclass
class PrimaryRetentionMetricRequiredCodeRule:
    message: str

    def check(self, item: PrimaryRetentionMetric) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class PrimaryRetentionMetricApprovedGuardRule:
    limit: int

    def check(self, item: PrimaryRetentionMetric) -> list[str]:
        if item.approved and item.bytes_scanned > self.limit:
            return [f"bytes scanned {item.bytes_scanned} exceeds {self.limit} while approved"]
        return []


@dataclass
class PrimaryRetentionMetricRequiredLabelRule:
    message: str

    def check(self, item: PrimaryRetentionMetric) -> list[str]:
        if item.label.strip() == "":
            return [self.message]
        return []


@dataclass
class PrimaryRetentionMetricBytesScannedRangeRule:
    min: int
    max: int

    def check(self, item: PrimaryRetentionMetric) -> list[str]:
        value = item.bytes_scanned
        if value < self.min or value > self.max:
            return [f"bytes scanned {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class PrimaryRetentionMetricWatermarkRangeRule:
    min: int
    max: int

    def check(self, item: PrimaryRetentionMetric) -> list[str]:
        value = item.watermark
        problems: list[str] = []
        if value < self.min:
            problems.append(f"watermark {value} is below {self.min}")
        if value > self.max:
            problems.append(f"watermark {value} is above {self.max}")
        return problems


@dataclass
class PrimaryRetentionMetricOwnerTeamLengthRule:
    max_length: int

    def check(self, item: PrimaryRetentionMetric) -> list[str]:
        size = len(item.owner_team)
        if size > self.max_length:
            return [f"owner team is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class PrimaryRetentionMetricValidator:
    """Runs every rule of a primary retention metric."""

    rules: list[PrimaryRetentionMetricRule]

    def validate(self, item: PrimaryRetentionMetric) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: PrimaryRetentionMetric) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[PrimaryRetentionMetric]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_primary_retention_metric_validator() -> PrimaryRetentionMetricValidator:
    return PrimaryRetentionMetricValidator(
        rules=[PrimaryRetentionMetricRequiredCodeRule(message="primary retention metric needs this field"), PrimaryRetentionMetricApprovedGuardRule(limit=120), PrimaryRetentionMetricRequiredLabelRule(message="primary retention metric needs an entry"), PrimaryRetentionMetricBytesScannedRangeRule(min=120, max=86400), PrimaryRetentionMetricWatermarkRangeRule(min=3600, max=86400), PrimaryRetentionMetricOwnerTeamLengthRule(max_length=64)],
    )


class PrimaryRetentionMetricStore(Protocol):
    """Keeps primary retention metrics by code."""

    def find(self, code: str) -> PrimaryRetentionMetric | None: ...

    def save(self, item: PrimaryRetentionMetric) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[PrimaryRetentionMetric]: ...


@dataclass
class MemoryPrimaryRetentionMetricStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, PrimaryRetentionMetric]
    order: list[str]

    def find(self, code: str) -> PrimaryRetentionMetric | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: PrimaryRetentionMetric) -> None:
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

    def list(self) -> list[PrimaryRetentionMetric]:
        out: list[PrimaryRetentionMetric] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_primary_retention_metric_store() -> PrimaryRetentionMetricStore:
    return MemoryPrimaryRetentionMetricStore(items={}, order=[])


@dataclass
class CachedPrimaryRetentionMetricStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryPrimaryRetentionMetricStore
    entries: dict[str, PrimaryRetentionMetric]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> PrimaryRetentionMetric | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> PrimaryRetentionMetric | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: PrimaryRetentionMetric) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[PrimaryRetentionMetric]:
        return self.inner.list()


def new_cached_primary_retention_metric_store(
    inner: MemoryPrimaryRetentionMetricStore,
    ttl: int,
    clock: Clock,
) -> PrimaryRetentionMetricStore:
    return CachedPrimaryRetentionMetricStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class PrimaryRetentionMetricQuery:
    """Selects primary retention metrics. Empty fields match all."""

    owner_team: str
    min_watermark: int
    statuses: list[str]
    limit: int

    def matches(self, item: PrimaryRetentionMetric) -> bool:
        if self.owner_team != "" and normalize(item.owner_team) != normalize(self.owner_team):
            return False
        if item.watermark < self.min_watermark:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[PrimaryRetentionMetric]) -> list[PrimaryRetentionMetric]:
        matched: list[PrimaryRetentionMetric] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_primary_retention_metrics(
    store: PrimaryRetentionMetricStore,
    query: PrimaryRetentionMetricQuery,
) -> list[PrimaryRetentionMetric]:
    return query.apply(store.list())


class PrimaryRetentionMetricStep(Protocol):
    """One step of the primary retention metric calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: PrimaryRetentionMetric, value: float) -> float: ...


@dataclass
class RoundingPrimaryRetentionMetricAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: PrimaryRetentionMetric, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class TieredPrimaryRetentionMetricAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: PrimaryRetentionMetric, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class FlaggedPrimaryRetentionMetricAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: PrimaryRetentionMetric, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class PrimaryRetentionMetricEngine:
    """Runs the primary retention metric steps in order and keeps a trace of each."""

    steps: list[PrimaryRetentionMetricStep]
    trace: list[str]
    floor: float
    ceiling: float

    def run(self, item: PrimaryRetentionMetric) -> float:
        current = item.projected_exposure()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[PrimaryRetentionMetric]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.run(item)
        return results


def default_primary_retention_metric_engine(flags: Registry) -> PrimaryRetentionMetricEngine:
    return PrimaryRetentionMetricEngine(
        steps=[RoundingPrimaryRetentionMetricAdjuster(step=0.5), TieredPrimaryRetentionMetricAdjuster(bounds=[4607.0, 4736.0, 9162.0], rates=[1.02, 1.14, 1.16]), FlaggedPrimaryRetentionMetricAdjuster(flags=flags, flag="primary-retention-metric-scheduled", percent=-9.3)],
        trace=[],
        floor=1.9,
        ceiling=53747.1,
    )


@dataclass
class PrimaryRetentionMetricView:
    """How screens and exports show a primary retention metric."""

    code: str
    label_text: str
    approved: str
    bytes_scanned_text: str
    watermark: str
    owner_team_text: str
    status_label: str


def to_primary_retention_metric_view(item: PrimaryRetentionMetric) -> PrimaryRetentionMetricView:
    return PrimaryRetentionMetricView(
        code=item.code,
        label_text=item.label,
        approved=f"{item.approved}",
        bytes_scanned_text=str(item.bytes_scanned),
        watermark=str(item.watermark),
        owner_team_text=item.owner_team,
        status_label=f"{item.status}".upper(),
    )


def to_primary_retention_metric_views(items: list[PrimaryRetentionMetric]) -> list[PrimaryRetentionMetricView]:
    views: list[PrimaryRetentionMetricView] = []
    for item in items:
        views.append(to_primary_retention_metric_view(item))
    return views


def sum_primary_retention_metric_view(view: PrimaryRetentionMetricView) -> float:
    parsed_bytes_scanned = int(view.bytes_scanned_text)
    parsed_watermark = int(view.watermark)
    return float(parsed_bytes_scanned) + float(parsed_watermark)


@dataclass
class PrimaryRetentionMetricCoordinator:
    """Moves primary retention metrics through their life cycle and keeps a journal of what it did."""

    store: PrimaryRetentionMetricStore
    validator: PrimaryRetentionMetricValidator
    clock: Clock
    journal: list[str]
    engine: PrimaryRetentionMetricEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def submit(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"primary retention metric {code} not found")
        self.validator.require_valid(item)
        item.move_to(PrimaryRetentionMetricStatus.APPROVED)
        self.store.save(item)
        self._note(f"{code} is approved")

    def close(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"primary retention metric {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(PrimaryRetentionMetricStatus.WITHDRAWN)
        self.store.save(item)
        self._note(f"{code} is withdrawn: {reason}")

    def score(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"primary retention metric {code} not found")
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


def new_primary_retention_metric_coordinator(
    store: PrimaryRetentionMetricStore,
    clock: Clock,
    flags: Registry,
) -> PrimaryRetentionMetricCoordinator:
    return PrimaryRetentionMetricCoordinator(
        store=store,
        validator=default_primary_retention_metric_validator(),
        clock=clock,
        journal=[],
        engine=default_primary_retention_metric_engine(flags),
    )


def normalize_primary_retention_metric_code(code: str) -> str:
    """Puts a primary retention metric code in its canonical PRM- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("PRM-"):
        return clean
    return f"PRM-{clean.replace(' ', '-')}"


def primary_retention_metric_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 35558.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 35558.0:
            break
        spent += amount
        accepted += 1
    return accepted


def probe_primary_retention_metric() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("primary-retention-metric")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 2)
    except ValueError:
        return -1
    calls += used
    return calls


def classify_primary_retention_metric(score: float) -> str:
    """Names the band a primary retention metric score falls in."""
    if score < 76.5:
        return "minimal"
    if score < 98.5:
        return "watch"
    return "critical"

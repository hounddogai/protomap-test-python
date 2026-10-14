"""Global check run manifests: the record, its validation rules, stores, calculation, views, policies, and what it
derives from other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.quality.incident.request.incident_rule import classify_incident_rule
from acme_data.domains.quality.incident.request.weighted_incident_request import WeightedIncidentRequest
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.numbers import round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize, truncate


class GlobalCheckRunManifestStatus(StrEnum):
    """Where a global check run manifest is in its life cycle."""

    NEW = "new"
    QUEUED = "queued"
    RUNNING = "running"
    DONE = "done"
    FAILED = "failed"


@dataclass
class GlobalCheckRunManifest:
    """One global check run manifest, with what the planners need to act on it."""

    code: str
    label: str
    title: str
    feature_name: str
    null_ratio: float
    job_id: str
    active: bool
    partition: str
    row_count: int
    status: GlobalCheckRunManifestStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case GlobalCheckRunManifestStatus.FAILED:
                return True
        return False

    def can_move_to(self, next_: GlobalCheckRunManifestStatus) -> bool:
        match self.status:
            case GlobalCheckRunManifestStatus.NEW:
                match next_:
                    case GlobalCheckRunManifestStatus.RUNNING:
                        return True
                return False
            case GlobalCheckRunManifestStatus.QUEUED:
                match next_:
                    case GlobalCheckRunManifestStatus.RUNNING:
                        return True
                return False
            case GlobalCheckRunManifestStatus.RUNNING:
                return next_ == GlobalCheckRunManifestStatus.DONE or next_ == GlobalCheckRunManifestStatus.FAILED
            case GlobalCheckRunManifestStatus.DONE:
                return next_ == GlobalCheckRunManifestStatus.FAILED
        return False

    def move_to(self, next_: GlobalCheckRunManifestStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"global check run manifest {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{self.code} ({self.label})"

    def weighted_value(self) -> float:
        return round(self.null_ratio * float(self.row_count), 2)

    def copy(self) -> GlobalCheckRunManifest:
        return GlobalCheckRunManifest(
            code=self.code,
            label=self.label,
            title=self.title,
            feature_name=self.feature_name,
            null_ratio=self.null_ratio,
            job_id=self.job_id,
            active=self.active,
            partition=self.partition,
            row_count=self.row_count,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.label)


def new_global_check_run_manifest(code: str, label: str) -> GlobalCheckRunManifest:
    """Starts a global check run manifest in status new."""
    return GlobalCheckRunManifest(
        code=code,
        label=label,
        title="",
        feature_name="",
        null_ratio=0.0,
        job_id="",
        active=False,
        partition="",
        row_count=0,
        status=GlobalCheckRunManifestStatus.NEW,
    )


class GlobalCheckRunManifestRule(Protocol):
    """A rule a global check run manifest must pass. Check returns its problems, or none."""

    def check(self, item: GlobalCheckRunManifest) -> list[str]: ...


@dataclass
class GlobalCheckRunManifestActiveGuardRule:
    limit: float

    def check(self, item: GlobalCheckRunManifest) -> list[str]:
        if item.active and item.null_ratio > self.limit:
            return [f"null ratio {item.null_ratio} exceeds {self.limit} while active"]
        return []


@dataclass
class GlobalCheckRunManifestRequiredFeatureNameRule:
    message: str

    def check(self, item: GlobalCheckRunManifest) -> list[str]:
        if item.feature_name.strip() == "":
            return [self.message]
        return []


@dataclass
class GlobalCheckRunManifestAllowedPartitionRule:
    allowed: list[str]

    def check(self, item: GlobalCheckRunManifest) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.partition) in self.allowed:
            return [f"partition {item.partition} is out of range"]
        return []


@dataclass
class GlobalCheckRunManifestValidator:
    """Runs every rule of a global check run manifest."""

    rules: list[GlobalCheckRunManifestRule]

    def validate(self, item: GlobalCheckRunManifest) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: GlobalCheckRunManifest) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[GlobalCheckRunManifest]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_global_check_run_manifest_validator() -> GlobalCheckRunManifestValidator:
    return GlobalCheckRunManifestValidator(
        rules=[GlobalCheckRunManifestActiveGuardRule(limit=0.3), GlobalCheckRunManifestRequiredFeatureNameRule(message="global check run manifest needs this field"), GlobalCheckRunManifestAllowedPartitionRule(allowed=["pending", "seasonal"])],
    )


class GlobalCheckRunManifestStore(Protocol):
    """Keeps global check run manifests by code."""

    def find(self, code: str) -> GlobalCheckRunManifest | None: ...

    def save(self, item: GlobalCheckRunManifest) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[GlobalCheckRunManifest]: ...


@dataclass
class MemoryGlobalCheckRunManifestStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, GlobalCheckRunManifest]
    order: list[str]

    def find(self, code: str) -> GlobalCheckRunManifest | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: GlobalCheckRunManifest) -> None:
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

    def list(self) -> list[GlobalCheckRunManifest]:
        out: list[GlobalCheckRunManifest] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_global_check_run_manifest_store() -> GlobalCheckRunManifestStore:
    return MemoryGlobalCheckRunManifestStore(items={}, order=[])


@dataclass
class CachedGlobalCheckRunManifestStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryGlobalCheckRunManifestStore
    entries: dict[str, GlobalCheckRunManifest]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> GlobalCheckRunManifest | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> GlobalCheckRunManifest | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: GlobalCheckRunManifest) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[GlobalCheckRunManifest]:
        return self.inner.list()


def new_cached_global_check_run_manifest_store(
    inner: MemoryGlobalCheckRunManifestStore,
    ttl: int,
    clock: Clock,
) -> GlobalCheckRunManifestStore:
    return CachedGlobalCheckRunManifestStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class GlobalCheckRunManifestQuery:
    """Selects global check run manifests. Empty fields match all."""

    label: str
    min_null_ratio: float
    statuses: list[str]
    limit: int

    def matches(self, item: GlobalCheckRunManifest) -> bool:
        if self.label != "" and normalize(item.label) != normalize(self.label):
            return False
        if item.null_ratio < self.min_null_ratio:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[GlobalCheckRunManifest]) -> list[GlobalCheckRunManifest]:
        matched: list[GlobalCheckRunManifest] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_global_check_run_manifests(
    store: GlobalCheckRunManifestStore,
    query: GlobalCheckRunManifestQuery,
) -> list[GlobalCheckRunManifest]:
    return query.apply(store.list())


class GlobalCheckRunManifestModifier(Protocol):
    """One step of the global check run manifest calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: GlobalCheckRunManifest, value: float) -> float: ...


@dataclass
class TieredGlobalCheckRunManifestAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: GlobalCheckRunManifest, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class LabelGlobalCheckRunManifestAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by label"

    def adjust(self, item: GlobalCheckRunManifest, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class MinimumGlobalCheckRunManifestAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: GlobalCheckRunManifest, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class CapGlobalCheckRunManifestAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: GlobalCheckRunManifest, value: float) -> float:
        return min(value, self.cap)


@dataclass
class PercentGlobalCheckRunManifestAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: GlobalCheckRunManifest, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class RoundingGlobalCheckRunManifestAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: GlobalCheckRunManifest, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class GlobalCheckRunManifestEngine:
    """Runs the global check run manifest steps in order and keeps a trace of each."""

    steps: list[GlobalCheckRunManifestModifier]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: GlobalCheckRunManifest) -> float:
        current = item.weighted_value()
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

    def evaluate_all(self, items: list[GlobalCheckRunManifest]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_global_check_run_manifest_engine() -> GlobalCheckRunManifestEngine:
    return GlobalCheckRunManifestEngine(
        steps=[TieredGlobalCheckRunManifestAdjuster(bounds=[7210.0, 9207.0], rates=[0.89, 0.95]), LabelGlobalCheckRunManifestAdjuster(factors={"retail": 1.19}), MinimumGlobalCheckRunManifestAdjuster(minimum=43.2), CapGlobalCheckRunManifestAdjuster(cap=42486.0), PercentGlobalCheckRunManifestAdjuster(percent=21.5), RoundingGlobalCheckRunManifestAdjuster(step=0.5)],
        trace=[],
        floor=4.9,
        ceiling=92598.8,
    )


@dataclass
class GlobalCheckRunManifestView:
    """How screens and exports show a global check run manifest."""

    code: str
    label_text: str
    title_text: str
    feature_name_text: str
    null_ratio: str
    job_id_text: str
    active_text: str
    partition_text: str
    row_count: str
    status_label: str


def to_global_check_run_manifest_view(item: GlobalCheckRunManifest) -> GlobalCheckRunManifestView:
    return GlobalCheckRunManifestView(
        code=item.code,
        label_text=item.label,
        title_text=item.title,
        feature_name_text=truncate(item.feature_name, 80),
        null_ratio=format(item.null_ratio, ".2f"),
        job_id_text=truncate(item.job_id, 64),
        active_text=f"{item.active}",
        partition_text=item.partition,
        row_count=str(item.row_count),
        status_label=f"{item.status}".upper(),
    )


def to_global_check_run_manifest_views(items: list[GlobalCheckRunManifest]) -> list[GlobalCheckRunManifestView]:
    views: list[GlobalCheckRunManifestView] = []
    for item in items:
        views.append(to_global_check_run_manifest_view(item))
    return views


def sum_global_check_run_manifest_view(view: GlobalCheckRunManifestView) -> float:
    parsed_null_ratio = float(view.null_ratio)
    parsed_row_count = int(view.row_count)
    return parsed_null_ratio + float(parsed_row_count)


def probe_global_check_run_manifest() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("global-check-run-manifest")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 1)
    except ValueError:
        return -1
    calls += used
    return calls


def global_check_run_manifest_bucket(value: float) -> str:
    lower = round_to(value - 50.0, 100.0)
    return f"{lower}-{lower + 100.0}"


def summarize_weighted_incident_requests_for_manifest(items: list[WeightedIncidentRequest]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.projected_value()
    return totals


def derive_global_check_run_manifests_from_request(
    items: list[WeightedIncidentRequest],
) -> list[GlobalCheckRunManifest]:
    out: list[GlobalCheckRunManifest] = []
    for item in items:
        derived = new_global_check_run_manifest(item.code + "-plan", item.label())
        out.append(derived)
    return out


def apply_global_check_run_manifest(item: GlobalCheckRunManifest) -> str:
    return classify_incident_rule(item.weighted_value())

"""Manual deployment manifests: the record, its validation rules, stores, calculation, reports, workflow, policies, and
what it derives from other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.mlops.feature_view.request.capped_feature_view_window import (
    classify_capped_feature_view_window,
)
from acme_data.domains.mlops.feature_view.request.feature_view_request import FeatureViewRequest
from acme_data.domains.mlops.rollback.adjustment.rollback_cycle import normalize_rollback_cycle_code
from acme_data.domains.mlops.rollback.adjustment.rollback_score import RollbackScore
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take
from acme_data.kit.numbers import clamp_float, percent, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class ManualDeploymentManifestStatus(StrEnum):
    """Where a manual deployment manifest is in its life cycle."""

    PLANNED = "planned"
    SCHEDULED = "scheduled"
    IN_PROGRESS = "in_progress"
    COMPLETED = "completed"
    CANCELLED = "cancelled"


@dataclass
class ManualDeploymentManifest:
    """A manual deployment manifest as the deployment team keeps it."""

    code: str
    label: str
    ceiling: float
    visible: bool
    attributes: dict[str, str]
    rate: float
    status: ManualDeploymentManifestStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ManualDeploymentManifestStatus.CANCELLED:
                return True
        return False

    def can_move_to(self, next_: ManualDeploymentManifestStatus) -> bool:
        match self.status:
            case ManualDeploymentManifestStatus.PLANNED:
                return next_ == ManualDeploymentManifestStatus.COMPLETED
            case ManualDeploymentManifestStatus.SCHEDULED:
                return next_ == ManualDeploymentManifestStatus.COMPLETED
            case ManualDeploymentManifestStatus.IN_PROGRESS:
                match next_:
                    case ManualDeploymentManifestStatus.COMPLETED:
                        return True
                return False
            case ManualDeploymentManifestStatus.COMPLETED:
                match next_:
                    case ManualDeploymentManifestStatus.CANCELLED:
                        return True
                return False
        return False

    def move_to(self, next_: ManualDeploymentManifestStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"manual deployment manifest {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{self.code} [{self.label}]"

    def attribute(self, key: str, fallback: str) -> str:
        found = self.attributes.get(key)
        if found is None:
            return fallback
        if found.strip() == "":
            return fallback
        return found

    def effective_volume(self) -> float:
        return round(self.ceiling - self.rate, 2)

    def copy(self) -> ManualDeploymentManifest:
        return ManualDeploymentManifest(
            code=self.code,
            label=self.label,
            ceiling=self.ceiling,
            visible=self.visible,
            attributes=self.attributes,
            rate=self.rate,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.label)


def new_manual_deployment_manifest(code: str, label: str) -> ManualDeploymentManifest:
    """Starts a manual deployment manifest in status planned."""
    return ManualDeploymentManifest(
        code=code,
        label=label,
        ceiling=0.0,
        visible=False,
        attributes={},
        rate=0.0,
        status=ManualDeploymentManifestStatus.PLANNED,
    )


class ManualDeploymentManifestRule(Protocol):
    """A rule a manual deployment manifest must pass. Check returns its problems, or none."""

    def check(self, item: ManualDeploymentManifest) -> list[str]: ...


@dataclass
class ManualDeploymentManifestCodePrefixRule:
    prefix: str

    def check(self, item: ManualDeploymentManifest) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class ManualDeploymentManifestLabelLengthRule:
    max_length: int

    def check(self, item: ManualDeploymentManifest) -> list[str]:
        size = len(item.label)
        if size > self.max_length:
            return [f"label is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ManualDeploymentManifestCeilingRangeRule:
    min: float
    max: float

    def check(self, item: ManualDeploymentManifest) -> list[str]:
        value = item.ceiling
        if value < self.min or value > self.max:
            return [f"ceiling {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class ManualDeploymentManifestRateRangeRule:
    min: float
    max: float

    def check(self, item: ManualDeploymentManifest) -> list[str]:
        value = item.rate
        if value < self.min or value > self.max:
            return [f"rate {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class ManualDeploymentManifestAllowedLabelRule:
    allowed: list[str]

    def check(self, item: ManualDeploymentManifest) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.label) in self.allowed:
            return [f"label {item.label} is out of range"]
        return []


@dataclass
class ManualDeploymentManifestValidator:
    """Runs every rule of a manual deployment manifest."""

    rules: list[ManualDeploymentManifestRule]

    def validate(self, item: ManualDeploymentManifest) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: ManualDeploymentManifest) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[ManualDeploymentManifest]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_manual_deployment_manifest_validator() -> ManualDeploymentManifestValidator:
    return ManualDeploymentManifestValidator(
        rules=[ManualDeploymentManifestCodePrefixRule(prefix="REF"), ManualDeploymentManifestLabelLengthRule(max_length=16), ManualDeploymentManifestCeilingRangeRule(min=1.6, max=3315.7), ManualDeploymentManifestRateRangeRule(min=3.0, max=3750.7), ManualDeploymentManifestAllowedLabelRule(allowed=["rolling", "fallback"])],
    )


class ManualDeploymentManifestStore(Protocol):
    """Keeps manual deployment manifests by code."""

    def find(self, code: str) -> ManualDeploymentManifest | None: ...

    def save(self, item: ManualDeploymentManifest) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[ManualDeploymentManifest]: ...


@dataclass
class MemoryManualDeploymentManifestStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, ManualDeploymentManifest]
    order: list[str]

    def find(self, code: str) -> ManualDeploymentManifest | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: ManualDeploymentManifest) -> None:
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

    def list(self) -> list[ManualDeploymentManifest]:
        out: list[ManualDeploymentManifest] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_manual_deployment_manifest_store() -> ManualDeploymentManifestStore:
    return MemoryManualDeploymentManifestStore(items={}, order=[])


@dataclass
class CachedManualDeploymentManifestStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryManualDeploymentManifestStore
    entries: dict[str, ManualDeploymentManifest]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> ManualDeploymentManifest | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> ManualDeploymentManifest | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: ManualDeploymentManifest) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[ManualDeploymentManifest]:
        return self.inner.list()


def new_cached_manual_deployment_manifest_store(
    inner: MemoryManualDeploymentManifestStore,
    ttl: int,
    clock: Clock,
) -> ManualDeploymentManifestStore:
    return CachedManualDeploymentManifestStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class ManualDeploymentManifestQuery:
    """Selects manual deployment manifests. Empty fields match all."""

    label: str
    min_rate: float
    statuses: list[str]
    limit: int

    def matches(self, item: ManualDeploymentManifest) -> bool:
        if self.label != "" and normalize(item.label) != normalize(self.label):
            return False
        if item.rate < self.min_rate:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[ManualDeploymentManifest]) -> list[ManualDeploymentManifest]:
        matched: list[ManualDeploymentManifest] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_manual_deployment_manifests(
    store: ManualDeploymentManifestStore,
    query: ManualDeploymentManifestQuery,
) -> list[ManualDeploymentManifest]:
    return query.apply(store.list())


class ManualDeploymentManifestStep(Protocol):
    """One step of the manual deployment manifest calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: ManualDeploymentManifest, value: float) -> float: ...


@dataclass
class RoundingManualDeploymentManifestAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: ManualDeploymentManifest, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class MinimumManualDeploymentManifestAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: ManualDeploymentManifest, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class TieredManualDeploymentManifestAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: ManualDeploymentManifest, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class ManualDeploymentManifestEngine:
    """Runs the manual deployment manifest steps in order and keeps a trace of each."""

    steps: list[ManualDeploymentManifestStep]
    trace: list[str]
    floor: float
    ceiling: float

    def compute(self, item: ManualDeploymentManifest) -> float:
        current = item.effective_volume()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[ManualDeploymentManifest]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.compute(item)
        return results


def default_manual_deployment_manifest_engine() -> ManualDeploymentManifestEngine:
    return ManualDeploymentManifestEngine(
        steps=[RoundingManualDeploymentManifestAdjuster(step=0.5), MinimumManualDeploymentManifestAdjuster(minimum=41.5), TieredManualDeploymentManifestAdjuster(bounds=[1066.0, 4089.0, 5293.0, 7688.0], rates=[0.9, 0.81, 1.1, 0.81])],
        trace=[],
        floor=1.2,
        ceiling=21054.7,
    )


@dataclass
class ManualDeploymentManifestReport:
    """Totals of manual deployment manifests by label."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["label", "count", "total", "share"])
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


def build_manual_deployment_manifest_report(
    title: str,
    items: list[ManualDeploymentManifest],
    clock: Clock,
) -> ManualDeploymentManifestReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        # Closed records count too.
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.effective_volume()
        counts[key] = counts.get(key, 0) + 1
    return ManualDeploymentManifestReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class ManualDeploymentManifestWorkflow:
    """Moves manual deployment manifests through their life cycle and keeps a journal of what it did."""

    store: ManualDeploymentManifestStore
    validator: ManualDeploymentManifestValidator
    clock: Clock
    journal: list[str]
    engine: ManualDeploymentManifestEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def submit(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"manual deployment manifest {code} not found")
        self.validator.require_valid(item)
        item.move_to(ManualDeploymentManifestStatus.SCHEDULED)
        self.store.save(item)
        self._note(f"{code} is scheduled")

    def settle(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"manual deployment manifest {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(ManualDeploymentManifestStatus.CANCELLED)
        self.store.save(item)
        self._note(f"{code} is cancelled: {reason}")

    def estimate(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"manual deployment manifest {code} not found")
        result = self.engine.compute(item)
        self._note(f"{code} evaluated at {result}")
        return result

    def scan(self, cutoff: int) -> int:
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


def new_manual_deployment_manifest_workflow(
    store: ManualDeploymentManifestStore,
    clock: Clock,
) -> ManualDeploymentManifestWorkflow:
    return ManualDeploymentManifestWorkflow(
        store=store,
        validator=default_manual_deployment_manifest_validator(),
        clock=clock,
        journal=[],
        engine=default_manual_deployment_manifest_engine(),
    )


def normalize_manual_deployment_manifest_code(code: str) -> str:
    """Puts a manual deployment manifest code in its canonical MDM- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("MDM-"):
        return clean
    return f"MDM-{clean.replace(' ', '-')}"


def probe_manual_deployment_manifest() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("manual-deployment-manifest")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 3)
    except ValueError:
        return -1
    calls += used
    return calls


def summarize_feature_view_requests_for_manifest(items: list[FeatureViewRequest]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.weighted_exposure()
    return totals


def derive_manual_deployment_manifests_from_request(
    items: list[FeatureViewRequest],
) -> list[ManualDeploymentManifest]:
    out: list[ManualDeploymentManifest] = []
    for item in items:
        derived = new_manual_deployment_manifest(item.code + "-copy", item.display_label())
        out.append(derived)
    return out


def estimate_manual_deployment_manifest(item: ManualDeploymentManifest) -> str:
    return classify_capped_feature_view_window(item.effective_volume())


def summarize_rollback_scores_for_manifest(items: list[RollbackScore]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.projected_total()
    return totals


def derive_manual_deployment_manifests_from_score(items: list[RollbackScore]) -> list[ManualDeploymentManifest]:
    out: list[ManualDeploymentManifest] = []
    for item in items:
        derived = new_manual_deployment_manifest(item.code + "-draft", item.label())
        out.append(derived)
    return out


def allocate_manual_deployment_manifest(item: ManualDeploymentManifest) -> str:
    return normalize_rollback_cycle_code(item.code)

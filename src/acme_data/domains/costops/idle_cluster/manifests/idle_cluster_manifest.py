"""Idle cluster manifests: the record, its validation rules, stores, calculation, reports, workflow, policies, and what
it derives from other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.costops.chargeback.plan.chargeback_proposal import chargeback_proposal_weight
from acme_data.domains.costops.chargeback.plan.primary_chargeback_plan import PrimaryChargebackPlan
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take
from acme_data.kit.numbers import clamp_float, percent, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class IdleClusterManifestStatus(StrEnum):
    """Where a idle cluster manifest is in its life cycle."""

    NEW = "new"
    QUEUED = "queued"
    RUNNING = "running"
    DONE = "done"
    FAILED = "failed"


@dataclass
class IdleClusterManifest:
    """One idle cluster manifest, with what the planners need to act on it."""

    code: str
    label: str
    discount: float
    partition: str
    summary: str
    description: str
    row_count: int
    status: IdleClusterManifestStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case IdleClusterManifestStatus.FAILED:
                return True
        return False

    def can_move_to(self, next_: IdleClusterManifestStatus) -> bool:
        match self.status:
            case IdleClusterManifestStatus.NEW:
                match next_:
                    case IdleClusterManifestStatus.QUEUED | IdleClusterManifestStatus.RUNNING:
                        return True
                return False
            case IdleClusterManifestStatus.QUEUED:
                match next_:
                    case IdleClusterManifestStatus.DONE:
                        return True
                return False
            case IdleClusterManifestStatus.RUNNING:
                return next_ == IdleClusterManifestStatus.DONE
            case IdleClusterManifestStatus.DONE:
                return next_ == IdleClusterManifestStatus.FAILED
        return False

    def move_to(self, next_: IdleClusterManifestStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"idle cluster manifest {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{self.code} [{self.label}]"

    def effective_value(self) -> float:
        return round(self.discount + float(self.row_count), 2)

    def copy(self) -> IdleClusterManifest:
        return IdleClusterManifest(
            code=self.code,
            label=self.label,
            discount=self.discount,
            partition=self.partition,
            summary=self.summary,
            description=self.description,
            row_count=self.row_count,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.label)


def new_idle_cluster_manifest(code: str, label: str) -> IdleClusterManifest:
    """Starts a idle cluster manifest in status new."""
    return IdleClusterManifest(
        code=code,
        label=label,
        discount=0.0,
        partition="",
        summary="",
        description="",
        row_count=0,
        status=IdleClusterManifestStatus.NEW,
    )


class IdleClusterManifestRule(Protocol):
    """A rule a idle cluster manifest must pass. Check returns its problems, or none."""

    def check(self, item: IdleClusterManifest) -> list[str]: ...


@dataclass
class IdleClusterManifestRowCountRangeRule:
    min: int
    max: int

    def check(self, item: IdleClusterManifest) -> list[str]:
        value = item.row_count
        if value < self.min or value > self.max:
            return [f"row count {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class IdleClusterManifestSummaryLengthRule:
    max_length: int

    def check(self, item: IdleClusterManifest) -> list[str]:
        size = len(item.summary)
        if size > self.max_length:
            return [f"summary is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class IdleClusterManifestDiscountRangeRule:
    min: float
    max: float

    def check(self, item: IdleClusterManifest) -> list[str]:
        value = item.discount
        if value < self.min or value > self.max:
            return [f"discount {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class IdleClusterManifestPartitionLengthRule:
    max_length: int

    def check(self, item: IdleClusterManifest) -> list[str]:
        size = len(item.partition)
        if size > self.max_length:
            return [f"partition is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class IdleClusterManifestCodeLengthRule:
    max_length: int

    def check(self, item: IdleClusterManifest) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class IdleClusterManifestRequiredLabelRule:
    message: str

    def check(self, item: IdleClusterManifest) -> list[str]:
        if item.label.strip() == "":
            return [self.message]
        return []


@dataclass
class IdleClusterManifestValidator:
    """Runs every rule of a idle cluster manifest."""

    rules: list[IdleClusterManifestRule]

    def validate(self, item: IdleClusterManifest) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: IdleClusterManifest) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[IdleClusterManifest]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_idle_cluster_manifest_validator() -> IdleClusterManifestValidator:
    return IdleClusterManifestValidator(
        rules=[IdleClusterManifestRowCountRangeRule(min=80, max=86400), IdleClusterManifestSummaryLengthRule(max_length=32), IdleClusterManifestDiscountRangeRule(min=2.8, max=3122.5), IdleClusterManifestPartitionLengthRule(max_length=32), IdleClusterManifestCodeLengthRule(max_length=32), IdleClusterManifestRequiredLabelRule(message="idle cluster manifest needs an entry")],
    )


class IdleClusterManifestStore(Protocol):
    """Keeps idle cluster manifests by code."""

    def find(self, code: str) -> IdleClusterManifest | None: ...

    def save(self, item: IdleClusterManifest) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[IdleClusterManifest]: ...


@dataclass
class MemoryIdleClusterManifestStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, IdleClusterManifest]
    order: list[str]

    def find(self, code: str) -> IdleClusterManifest | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: IdleClusterManifest) -> None:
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

    def list(self) -> list[IdleClusterManifest]:
        out: list[IdleClusterManifest] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_idle_cluster_manifest_store() -> IdleClusterManifestStore:
    return MemoryIdleClusterManifestStore(items={}, order=[])


@dataclass
class CachedIdleClusterManifestStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryIdleClusterManifestStore
    entries: dict[str, IdleClusterManifest]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> IdleClusterManifest | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> IdleClusterManifest | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: IdleClusterManifest) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[IdleClusterManifest]:
        return self.inner.list()


def new_cached_idle_cluster_manifest_store(
    inner: MemoryIdleClusterManifestStore,
    ttl: int,
    clock: Clock,
) -> IdleClusterManifestStore:
    return CachedIdleClusterManifestStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class IdleClusterManifestQuery:
    """Selects idle cluster manifests. Empty fields match all."""

    label: str
    min_discount: float
    statuses: list[str]
    limit: int

    def matches(self, item: IdleClusterManifest) -> bool:
        if self.label != "" and normalize(item.label) != normalize(self.label):
            return False
        if item.discount < self.min_discount:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[IdleClusterManifest]) -> list[IdleClusterManifest]:
        matched: list[IdleClusterManifest] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_idle_cluster_manifests(
    store: IdleClusterManifestStore,
    query: IdleClusterManifestQuery,
) -> list[IdleClusterManifest]:
    return query.apply(store.list())


class IdleClusterManifestAdjuster(Protocol):
    """One step of the idle cluster manifest calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: IdleClusterManifest, value: float) -> float: ...


@dataclass
class LabelIdleClusterManifestAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by label"

    def adjust(self, item: IdleClusterManifest, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class PercentIdleClusterManifestAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: IdleClusterManifest, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class TieredIdleClusterManifestAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: IdleClusterManifest, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class IdleClusterManifestEngine:
    """Runs the idle cluster manifest steps in order and keeps a trace of each."""

    steps: list[IdleClusterManifestAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: IdleClusterManifest) -> float:
        current = item.effective_value()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[IdleClusterManifest]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_idle_cluster_manifest_engine() -> IdleClusterManifestEngine:
    return IdleClusterManifestEngine(
        steps=[LabelIdleClusterManifestAdjuster(factors={"central": 0.77}), PercentIdleClusterManifestAdjuster(percent=-19.0), TieredIdleClusterManifestAdjuster(bounds=[1490.0, 3991.0, 6864.0, 8619.0], rates=[1.13, 0.92, 1.01, 1.08])],
        trace=[],
        floor=1.7,
        ceiling=79227.3,
    )


@dataclass
class IdleClusterManifestReport:
    """Totals of idle cluster manifests by label."""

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


def build_idle_cluster_manifest_report(
    title: str,
    items: list[IdleClusterManifest],
    clock: Clock,
) -> IdleClusterManifestReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        # Closed records count too.
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.effective_value()
        counts[key] = counts.get(key, 0) + 1
    return IdleClusterManifestReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class IdleClusterManifestWorkflow:
    """Moves idle cluster manifests through their life cycle and keeps a journal of what it did."""

    store: IdleClusterManifestStore
    validator: IdleClusterManifestValidator
    clock: Clock
    journal: list[str]
    engine: IdleClusterManifestEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def start(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"idle cluster manifest {code} not found")
        self.validator.require_valid(item)
        item.move_to(IdleClusterManifestStatus.QUEUED)
        self.store.save(item)
        self._note(f"{code} is queued")

    def finish(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"idle cluster manifest {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(IdleClusterManifestStatus.FAILED)
        self.store.save(item)
        self._note(f"{code} is failed: {reason}")

    def quote(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"idle cluster manifest {code} not found")
        result = self.engine.evaluate(item)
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


def new_idle_cluster_manifest_workflow(
    store: IdleClusterManifestStore,
    clock: Clock,
) -> IdleClusterManifestWorkflow:
    return IdleClusterManifestWorkflow(
        store=store,
        validator=default_idle_cluster_manifest_validator(),
        clock=clock,
        journal=[],
        engine=default_idle_cluster_manifest_engine(),
    )


def probe_idle_cluster_manifest() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("idle-cluster-manifest")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 5)
    except ValueError:
        return -1
    calls += used
    return calls


def idle_cluster_manifest_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 300:
        return 0
    return span // 60


def normalize_idle_cluster_manifest_code(code: str) -> str:
    """Puts a idle cluster manifest code in its canonical ICM- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("ICM-"):
        return clean
    return f"ICM-{clean.replace(' ', '-')}"


def idle_cluster_manifest_bucket(value: float) -> str:
    lower = round_to(value - 50.0, 100.0)
    return f"{lower}-{lower + 100.0}"


def summarize_primary_chargeback_plans_for_manifest(items: list[PrimaryChargebackPlan]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.effective_volume()
    return totals


def derive_idle_cluster_manifests_from_plan(items: list[PrimaryChargebackPlan]) -> list[IdleClusterManifest]:
    out: list[IdleClusterManifest] = []
    for item in items:
        derived = new_idle_cluster_manifest(item.code + "-copy", item.label())
        out.append(derived)
    return out


def merge_idle_cluster_manifest(item: IdleClusterManifest) -> float:
    return chargeback_proposal_weight(6, True)

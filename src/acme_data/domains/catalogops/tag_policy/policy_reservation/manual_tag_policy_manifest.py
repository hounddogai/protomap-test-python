"""Manual tag policy manifests: the record, its validation rules, stores, calculation, views, reports, workflow, and
policies.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take, unique_strings
from acme_data.kit.numbers import percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class ManualTagPolicyManifestStatus(StrEnum):
    """Where a manual tag policy manifest is in its life cycle."""

    NEW = "new"
    QUEUED = "queued"
    RUNNING = "running"
    DONE = "done"
    FAILED = "failed"


@dataclass
class ManualTagPolicyManifest:
    """The record of a manual tag policy manifest and its current status."""

    code: str
    name: str
    version: int
    priority: int
    margin: float
    reviewer: str
    retries: int
    partition: str
    status: ManualTagPolicyManifestStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ManualTagPolicyManifestStatus.FAILED:
                return True
        return False

    def can_move_to(self, next_: ManualTagPolicyManifestStatus) -> bool:
        match self.status:
            case ManualTagPolicyManifestStatus.NEW:
                match next_:
                    case ManualTagPolicyManifestStatus.RUNNING | ManualTagPolicyManifestStatus.FAILED:
                        return True
                return False
            case ManualTagPolicyManifestStatus.QUEUED:
                return next_ == ManualTagPolicyManifestStatus.FAILED
            case ManualTagPolicyManifestStatus.RUNNING:
                return next_ == ManualTagPolicyManifestStatus.DONE
            case ManualTagPolicyManifestStatus.DONE:
                match next_:
                    case ManualTagPolicyManifestStatus.FAILED:
                        return True
                return False
        return False

    def move_to(self, next_: ManualTagPolicyManifestStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"manual tag policy manifest {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.version += 1

    def label(self) -> str:
        return f"{self.code}: {self.name}"

    def net_load(self) -> float:
        return round(self.margin * float(self.version), 2)

    def copy(self) -> ManualTagPolicyManifest:
        return ManualTagPolicyManifest(
            code=self.code,
            name=self.name,
            version=self.version,
            priority=self.priority,
            margin=self.margin,
            reviewer=self.reviewer,
            retries=self.retries,
            partition=self.partition,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.name)


def new_manual_tag_policy_manifest(code: str, name: str) -> ManualTagPolicyManifest:
    """Starts a manual tag policy manifest in status new."""
    return ManualTagPolicyManifest(
        code=code,
        name=name,
        version=0,
        priority=0,
        margin=0.0,
        reviewer="",
        retries=0,
        partition="",
        status=ManualTagPolicyManifestStatus.NEW,
    )


class ManualTagPolicyManifestRule(Protocol):
    """A rule a manual tag policy manifest must pass. Check returns its problems, or none."""

    def check(self, item: ManualTagPolicyManifest) -> list[str]: ...


@dataclass
class ManualTagPolicyManifestMarginRangeRule:
    min: float
    max: float

    def check(self, item: ManualTagPolicyManifest) -> list[str]:
        value = item.margin
        if value < self.min or value > self.max:
            return [f"margin {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class ManualTagPolicyManifestPriorityRangeRule:
    min: int
    max: int

    def check(self, item: ManualTagPolicyManifest) -> list[str]:
        value = item.priority
        if value < self.min or value > self.max:
            return [f"priority {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class ManualTagPolicyManifestRequiredNameRule:
    message: str

    def check(self, item: ManualTagPolicyManifest) -> list[str]:
        if item.name.strip() == "":
            return [self.message]
        return []


@dataclass
class ManualTagPolicyManifestCodePrefixRule:
    prefix: str

    def check(self, item: ManualTagPolicyManifest) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class ManualTagPolicyManifestValidator:
    """Runs every rule of a manual tag policy manifest."""

    rules: list[ManualTagPolicyManifestRule]

    def validate(self, item: ManualTagPolicyManifest) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: ManualTagPolicyManifest) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[ManualTagPolicyManifest]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_manual_tag_policy_manifest_validator() -> ManualTagPolicyManifestValidator:
    return ManualTagPolicyManifestValidator(
        rules=[ManualTagPolicyManifestMarginRangeRule(min=1.3, max=1425.6), ManualTagPolicyManifestPriorityRangeRule(min=255, max=255), ManualTagPolicyManifestRequiredNameRule(message="manual tag policy manifest needs an entry"), ManualTagPolicyManifestCodePrefixRule(prefix="OPS")],
    )


class ManualTagPolicyManifestStore(Protocol):
    """Keeps manual tag policy manifests by code."""

    def find(self, code: str) -> ManualTagPolicyManifest | None: ...

    def save(self, item: ManualTagPolicyManifest) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[ManualTagPolicyManifest]: ...


@dataclass
class MemoryManualTagPolicyManifestStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, ManualTagPolicyManifest]
    order: list[str]

    def find(self, code: str) -> ManualTagPolicyManifest | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: ManualTagPolicyManifest) -> None:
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

    def list(self) -> list[ManualTagPolicyManifest]:
        out: list[ManualTagPolicyManifest] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_manual_tag_policy_manifest_store() -> ManualTagPolicyManifestStore:
    return MemoryManualTagPolicyManifestStore(items={}, order=[])


@dataclass
class CachedManualTagPolicyManifestStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryManualTagPolicyManifestStore
    entries: dict[str, ManualTagPolicyManifest]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> ManualTagPolicyManifest | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> ManualTagPolicyManifest | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: ManualTagPolicyManifest) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[ManualTagPolicyManifest]:
        return self.inner.list()


def new_cached_manual_tag_policy_manifest_store(
    inner: MemoryManualTagPolicyManifestStore,
    ttl: int,
    clock: Clock,
) -> ManualTagPolicyManifestStore:
    return CachedManualTagPolicyManifestStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class ManualTagPolicyManifestQuery:
    """Selects manual tag policy manifests. Empty fields match all."""

    name: str
    min_retries: int
    statuses: list[str]
    limit: int

    def matches(self, item: ManualTagPolicyManifest) -> bool:
        if self.name != "" and normalize(item.name) != normalize(self.name):
            return False
        if item.retries < self.min_retries:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[ManualTagPolicyManifest]) -> list[ManualTagPolicyManifest]:
        matched: list[ManualTagPolicyManifest] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_manual_tag_policy_manifests(
    store: ManualTagPolicyManifestStore,
    query: ManualTagPolicyManifestQuery,
) -> list[ManualTagPolicyManifest]:
    return query.apply(store.list())


class ManualTagPolicyManifestAdjuster(Protocol):
    """One step of the manual tag policy manifest calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: ManualTagPolicyManifest, value: float) -> float: ...


@dataclass
class PercentManualTagPolicyManifestAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: ManualTagPolicyManifest, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class TieredManualTagPolicyManifestAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: ManualTagPolicyManifest, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class NameManualTagPolicyManifestAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by name"

    def adjust(self, item: ManualTagPolicyManifest, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class ManualTagPolicyManifestEngine:
    """Runs the manual tag policy manifest steps in order and keeps a trace of each."""

    steps: list[ManualTagPolicyManifestAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def compute(self, item: ManualTagPolicyManifest) -> float:
        current = item.net_load()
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

    def evaluate_all(self, items: list[ManualTagPolicyManifest]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.compute(item)
        return results


def default_manual_tag_policy_manifest_engine() -> ManualTagPolicyManifestEngine:
    return ManualTagPolicyManifestEngine(
        steps=[PercentManualTagPolicyManifestAdjuster(percent=7.3), TieredManualTagPolicyManifestAdjuster(bounds=[3589.0, 5530.0, 9767.0], rates=[1.07, 1.16, 1.03]), NameManualTagPolicyManifestAdjuster(factors={"north": 0.87, "east": 1.0, "south": 0.73})],
        trace=[],
        floor=4.2,
        ceiling=41736.8,
    )


@dataclass
class ManualTagPolicyManifestView:
    """How screens and exports show a manual tag policy manifest."""

    code: str
    name: str
    version_text: str
    priority_text: str
    margin: str
    reviewer_text: str
    retries: str
    partition_text: str
    status_label: str


def to_manual_tag_policy_manifest_view(item: ManualTagPolicyManifest) -> ManualTagPolicyManifestView:
    return ManualTagPolicyManifestView(
        code=item.code,
        name=truncate(item.name, 120),
        version_text=str(item.version),
        priority_text=str(item.priority),
        margin=format(item.margin, ".2f"),
        reviewer_text=item.reviewer,
        retries=str(item.retries),
        partition_text=item.partition,
        status_label=f"{item.status}".upper(),
    )


def to_manual_tag_policy_manifest_views(items: list[ManualTagPolicyManifest]) -> list[ManualTagPolicyManifestView]:
    views: list[ManualTagPolicyManifestView] = []
    for item in items:
        views.append(to_manual_tag_policy_manifest_view(item))
    return views


def sum_manual_tag_policy_manifest_view(view: ManualTagPolicyManifestView) -> float:
    parsed_version = int(view.version_text)
    parsed_priority = int(view.priority_text)
    parsed_margin = float(view.margin)
    return float(parsed_version) + float(parsed_priority) + parsed_margin


@dataclass
class ManualTagPolicyManifestReport:
    """Totals of manual tag policy manifests by name."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["name", "count", "total", "share"])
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


def build_manual_tag_policy_manifest_report(
    title: str,
    items: list[ManualTagPolicyManifest],
    clock: Clock,
) -> ManualTagPolicyManifestReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        # Closed records count too.
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.net_load()
        counts[key] = counts.get(key, 0) + 1
    return ManualTagPolicyManifestReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class ManualTagPolicyManifestCoordinator:
    """Moves manual tag policy manifests through their life cycle and keeps a journal of what it did."""

    store: ManualTagPolicyManifestStore
    validator: ManualTagPolicyManifestValidator
    clock: Clock
    journal: list[str]
    engine: ManualTagPolicyManifestEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def open(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"manual tag policy manifest {code} not found")
        self.validator.require_valid(item)
        item.move_to(ManualTagPolicyManifestStatus.QUEUED)
        self.store.save(item)
        self._note(f"{code} is queued")

    def settle(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"manual tag policy manifest {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(ManualTagPolicyManifestStatus.FAILED)
        self.store.save(item)
        self._note(f"{code} is failed: {reason}")

    def evaluate(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"manual tag policy manifest {code} not found")
        result = self.engine.compute(item)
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


def new_manual_tag_policy_manifest_coordinator(
    store: ManualTagPolicyManifestStore,
    clock: Clock,
) -> ManualTagPolicyManifestCoordinator:
    return ManualTagPolicyManifestCoordinator(
        store=store,
        validator=default_manual_tag_policy_manifest_validator(),
        clock=clock,
        journal=[],
        engine=default_manual_tag_policy_manifest_engine(),
    )


def manual_tag_policy_manifest_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 3600:
        return 0
    return span // 3600


def manual_tag_policy_manifest_bucket(value: float) -> str:
    lower = round_to(value - 12.5, 25.0)
    return f"{lower}-{lower + 25.0}"


def classify_manual_tag_policy_manifest(score: float) -> str:
    """Names the band a manual tag policy manifest score falls in."""
    if score < 52.7:
        return "minimal"
    if score < 70.1:
        return "medium"
    if score < 89.0:
        return "low"
    return "elevated"


def merge_manual_tag_policy_manifest_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)

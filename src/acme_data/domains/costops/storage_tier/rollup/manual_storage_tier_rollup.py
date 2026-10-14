"""Manual storage tier rollups: the record, its validation rules, stores, calculation, views, reports, policies, and
what it derives from other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.costops.chargeback.baseline.batched_chargeback_policy import BatchedChargebackPolicy
from acme_data.domains.costops.chargeback.baseline.primary_chargeback_baseline import (
    classify_primary_chargeback_baseline,
)
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take, unique_strings
from acme_data.kit.numbers import percent
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class ManualStorageTierRollupStatus(StrEnum):
    """Where a manual storage tier rollup is in its life cycle."""

    NEW = "new"
    QUEUED = "queued"
    RUNNING = "running"
    DONE = "done"
    FAILED = "failed"


@dataclass
class ManualStorageTierRollup:
    """A manual storage tier rollup. Its code is unique within a tenant."""

    code: str
    label: str
    column: str
    notes: str
    revision: int
    capacity: int
    null_ratio: float
    score: float
    tags: list[str]
    status: ManualStorageTierRollupStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ManualStorageTierRollupStatus.FAILED:
                return True
        return False

    def can_move_to(self, next_: ManualStorageTierRollupStatus) -> bool:
        match self.status:
            case ManualStorageTierRollupStatus.NEW:
                match next_:
                    case ManualStorageTierRollupStatus.QUEUED | ManualStorageTierRollupStatus.RUNNING:
                        return True
                return False
            case ManualStorageTierRollupStatus.QUEUED:
                match next_:
                    case ManualStorageTierRollupStatus.RUNNING:
                        return True
                return False
            case ManualStorageTierRollupStatus.RUNNING:
                return next_ == ManualStorageTierRollupStatus.DONE
            case ManualStorageTierRollupStatus.DONE:
                return next_ == ManualStorageTierRollupStatus.FAILED
        return False

    def move_to(self, next_: ManualStorageTierRollupStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"manual storage tier rollup {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.revision += 1

    def display_label(self) -> str:
        return f"{self.code} ({self.label})"

    def has_tag(self, tag: str) -> bool:
        for candidate in self.tags:
            if normalize(candidate) == normalize(tag):
                return True
        return False

    def effective_load(self) -> float:
        return round(self.score + self.null_ratio, 2)

    def copy(self) -> ManualStorageTierRollup:
        return ManualStorageTierRollup(
            code=self.code,
            label=self.label,
            column=self.column,
            notes=self.notes,
            revision=self.revision,
            capacity=self.capacity,
            null_ratio=self.null_ratio,
            score=self.score,
            tags=self.tags,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.label)


def new_manual_storage_tier_rollup(code: str, label: str) -> ManualStorageTierRollup:
    """Starts a manual storage tier rollup in status new."""
    return ManualStorageTierRollup(
        code=code,
        label=label,
        column="",
        notes="",
        revision=0,
        capacity=0,
        null_ratio=0.0,
        score=0.0,
        tags=[],
        status=ManualStorageTierRollupStatus.NEW,
    )


class ManualStorageTierRollupRule(Protocol):
    """A rule a manual storage tier rollup must pass. Check returns its problems, or none."""

    def check(self, item: ManualStorageTierRollup) -> list[str]: ...


@dataclass
class ManualStorageTierRollupRequiredColumnRule:
    message: str

    def check(self, item: ManualStorageTierRollup) -> list[str]:
        if item.column.strip() == "":
            return [self.message]
        return []


@dataclass
class ManualStorageTierRollupRequiredNotesRule:
    message: str

    def check(self, item: ManualStorageTierRollup) -> list[str]:
        if item.notes.strip() == "":
            return [self.message]
        return []


@dataclass
class ManualStorageTierRollupCapacityRangeRule:
    min: int
    max: int

    def check(self, item: ManualStorageTierRollup) -> list[str]:
        value = item.capacity
        if value < self.min or value > self.max:
            return [f"capacity {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class ManualStorageTierRollupAllowedNotesRule:
    allowed: list[str]

    def check(self, item: ManualStorageTierRollup) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.notes) in self.allowed:
            return [f"notes {item.notes} is unknown"]
        return []


@dataclass
class ManualStorageTierRollupTagsLimitRule:
    max_count: int
    banned: list[str]

    def check(self, item: ManualStorageTierRollup) -> list[str]:
        problems: list[str] = []
        if len(item.tags) > self.max_count:
            problems.append(f"has {len(item.tags)} tags, at most {self.max_count} allowed")
        for tag in item.tags:
            if tag in self.banned:
                problems.append(f"tag {tag} is not allowed")
        return problems


@dataclass
class ManualStorageTierRollupValidator:
    """Runs every rule of a manual storage tier rollup."""

    rules: list[ManualStorageTierRollupRule]

    def validate(self, item: ManualStorageTierRollup) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: ManualStorageTierRollup) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[ManualStorageTierRollup]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_manual_storage_tier_rollup_validator() -> ManualStorageTierRollupValidator:
    return ManualStorageTierRollupValidator(
        rules=[ManualStorageTierRollupRequiredColumnRule(message="manual storage tier rollup needs an entry"), ManualStorageTierRollupRequiredNotesRule(message="manual storage tier rollup needs a value"), ManualStorageTierRollupCapacityRangeRule(min=64, max=80), ManualStorageTierRollupAllowedNotesRule(allowed=["legacy"]), ManualStorageTierRollupTagsLimitRule(max_count=1000, banned=["scheduled", "global", "batched"])],
    )


class ManualStorageTierRollupStore(Protocol):
    """Keeps manual storage tier rollups by code."""

    def find(self, code: str) -> ManualStorageTierRollup | None: ...

    def save(self, item: ManualStorageTierRollup) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[ManualStorageTierRollup]: ...


@dataclass
class MemoryManualStorageTierRollupStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, ManualStorageTierRollup]
    order: list[str]

    def find(self, code: str) -> ManualStorageTierRollup | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: ManualStorageTierRollup) -> None:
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

    def list(self) -> list[ManualStorageTierRollup]:
        out: list[ManualStorageTierRollup] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_manual_storage_tier_rollup_store() -> ManualStorageTierRollupStore:
    return MemoryManualStorageTierRollupStore(items={}, order=[])


@dataclass
class CachedManualStorageTierRollupStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryManualStorageTierRollupStore
    entries: dict[str, ManualStorageTierRollup]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> ManualStorageTierRollup | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> ManualStorageTierRollup | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: ManualStorageTierRollup) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[ManualStorageTierRollup]:
        return self.inner.list()


def new_cached_manual_storage_tier_rollup_store(
    inner: MemoryManualStorageTierRollupStore,
    ttl: int,
    clock: Clock,
) -> ManualStorageTierRollupStore:
    return CachedManualStorageTierRollupStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class ManualStorageTierRollupQuery:
    """Selects manual storage tier rollups. Empty fields match all."""

    label: str
    min_score: float
    statuses: list[str]
    limit: int

    def matches(self, item: ManualStorageTierRollup) -> bool:
        if self.label != "" and normalize(item.label) != normalize(self.label):
            return False
        if item.score < self.min_score:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[ManualStorageTierRollup]) -> list[ManualStorageTierRollup]:
        matched: list[ManualStorageTierRollup] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_manual_storage_tier_rollups(
    store: ManualStorageTierRollupStore,
    query: ManualStorageTierRollupQuery,
) -> list[ManualStorageTierRollup]:
    return query.apply(store.list())


class ManualStorageTierRollupModifier(Protocol):
    """One step of the manual storage tier rollup calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: ManualStorageTierRollup, value: float) -> float: ...


@dataclass
class TieredManualStorageTierRollupAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: ManualStorageTierRollup, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class ManualStorageTierRollupCapacityOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus capacity times {self.weight}"

    def adjust(self, item: ManualStorageTierRollup, value: float) -> float:
        return value + float(item.capacity) * self.weight


@dataclass
class LabelManualStorageTierRollupAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by label"

    def adjust(self, item: ManualStorageTierRollup, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class ManualStorageTierRollupEngine:
    """Runs the manual storage tier rollup steps in order and keeps a trace of each."""

    steps: list[ManualStorageTierRollupModifier]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: ManualStorageTierRollup) -> float:
        current = item.effective_load()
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

    def evaluate_all(self, items: list[ManualStorageTierRollup]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_manual_storage_tier_rollup_engine() -> ManualStorageTierRollupEngine:
    return ManualStorageTierRollupEngine(
        steps=[TieredManualStorageTierRollupAdjuster(bounds=[1599.0, 4066.0, 7069.0], rates=[0.87, 1.19, 0.99]), ManualStorageTierRollupCapacityOffsetAdjuster(weight=0.44), LabelManualStorageTierRollupAdjuster(factors={"west": 1.36, "central": 0.84})],
        trace=[],
        floor=2.4,
        ceiling=49145.3,
    )


@dataclass
class ManualStorageTierRollupView:
    """How screens and exports show a manual storage tier rollup."""

    code: str
    label: str
    column_text: str
    notes: str
    revision_text: str
    capacity: str
    null_ratio: str
    score_text: str
    status_label: str


def to_manual_storage_tier_rollup_view(item: ManualStorageTierRollup) -> ManualStorageTierRollupView:
    return ManualStorageTierRollupView(
        code=item.code,
        label=item.label,
        column_text=item.column,
        notes=item.notes,
        revision_text=str(item.revision),
        capacity=str(item.capacity),
        null_ratio=format(item.null_ratio, ".2f"),
        score_text=format(item.score, ".2f"),
        status_label=f"{item.status}".upper(),
    )


def to_manual_storage_tier_rollup_views(items: list[ManualStorageTierRollup]) -> list[ManualStorageTierRollupView]:
    views: list[ManualStorageTierRollupView] = []
    for item in items:
        views.append(to_manual_storage_tier_rollup_view(item))
    return views


def sum_manual_storage_tier_rollup_view(view: ManualStorageTierRollupView) -> float:
    parsed_revision = int(view.revision_text)
    parsed_capacity = int(view.capacity)
    parsed_null_ratio = float(view.null_ratio)
    return float(parsed_revision) + float(parsed_capacity) + parsed_null_ratio


@dataclass
class ManualStorageTierRollupReport:
    """Totals of manual storage tier rollups by label."""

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


def build_manual_storage_tier_rollup_report(
    title: str,
    items: list[ManualStorageTierRollup],
    clock: Clock,
) -> ManualStorageTierRollupReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        if item.is_terminal():
            continue
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.effective_load()
        counts[key] = counts.get(key, 0) + 1
    return ManualStorageTierRollupReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def normalize_manual_storage_tier_rollup_code(code: str) -> str:
    """Puts a manual storage tier rollup code in its canonical MSTR- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("MSTR-"):
        return clean
    return f"MSTR-{clean.replace(' ', '-')}"


def classify_manual_storage_tier_rollup(score: float) -> str:
    """Names the band a manual storage tier rollup score falls in."""
    if score < 27.9:
        return "high"
    if score < 53.1:
        return "minimal"
    if score < 81.7:
        return "ok"
    return "elevated"


def merge_manual_storage_tier_rollup_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def manual_storage_tier_rollup_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 97670.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 97670.0:
            break
        spent += amount
        accepted += 1
    return accepted


def summarize_batched_chargeback_policies_for_rollup(items: list[BatchedChargebackPolicy]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.net_value()
    return totals


def derive_manual_storage_tier_rollups_from_policy(
    items: list[BatchedChargebackPolicy],
) -> list[ManualStorageTierRollup]:
    out: list[ManualStorageTierRollup] = []
    for item in items:
        derived = new_manual_storage_tier_rollup(item.code + "-plan", item.label())
        out.append(derived)
    return out


def rank_manual_storage_tier_rollup(item: ManualStorageTierRollup) -> str:
    return classify_primary_chargeback_baseline(item.effective_load())

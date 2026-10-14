"""Adaptive variant snapshots: the record, its validation rules, stores, calculation, views, reports, workflow, and
policies.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp, clamp_float, percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class AdaptiveVariantSnapshotStatus(StrEnum):
    """Where a adaptive variant snapshot is in its life cycle."""

    NEW = "new"
    QUEUED = "queued"
    RUNNING = "running"
    DONE = "done"
    FAILED = "failed"


@dataclass
class AdaptiveVariantSnapshot:
    """One adaptive variant snapshot, with what the planners need to act on it."""

    code: str
    label: str
    drift: float
    dataset_id: str
    external_ref: str
    status: AdaptiveVariantSnapshotStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case AdaptiveVariantSnapshotStatus.FAILED:
                return True
        return False

    def can_move_to(self, next_: AdaptiveVariantSnapshotStatus) -> bool:
        match self.status:
            case AdaptiveVariantSnapshotStatus.NEW:
                return next_ == AdaptiveVariantSnapshotStatus.FAILED
            case AdaptiveVariantSnapshotStatus.QUEUED:
                match next_:
                    case AdaptiveVariantSnapshotStatus.DONE | AdaptiveVariantSnapshotStatus.FAILED:
                        return True
                return False
            case AdaptiveVariantSnapshotStatus.RUNNING:
                match next_:
                    case AdaptiveVariantSnapshotStatus.DONE:
                        return True
                return False
            case AdaptiveVariantSnapshotStatus.DONE:
                return next_ == AdaptiveVariantSnapshotStatus.FAILED
        return False

    def move_to(self, next_: AdaptiveVariantSnapshotStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"adaptive variant snapshot {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{self.code} / {self.label}"

    def measured_value(self) -> float:
        return self.drift

    def copy(self) -> AdaptiveVariantSnapshot:
        return AdaptiveVariantSnapshot(
            code=self.code,
            label=self.label,
            drift=self.drift,
            dataset_id=self.dataset_id,
            external_ref=self.external_ref,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.label)


def new_adaptive_variant_snapshot(code: str, label: str) -> AdaptiveVariantSnapshot:
    """Starts a adaptive variant snapshot in status new."""
    return AdaptiveVariantSnapshot(
        code=code,
        label=label,
        drift=0.0,
        dataset_id="",
        external_ref="",
        status=AdaptiveVariantSnapshotStatus.NEW,
    )


class AdaptiveVariantSnapshotRule(Protocol):
    """A rule a adaptive variant snapshot must pass. Check returns its problems, or none."""

    def check(self, item: AdaptiveVariantSnapshot) -> list[str]: ...


@dataclass
class AdaptiveVariantSnapshotRequiredCodeRule:
    message: str

    def check(self, item: AdaptiveVariantSnapshot) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class AdaptiveVariantSnapshotCodePrefixRule:
    prefix: str

    def check(self, item: AdaptiveVariantSnapshot) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class AdaptiveVariantSnapshotExternalRefLengthRule:
    max_length: int

    def check(self, item: AdaptiveVariantSnapshot) -> list[str]:
        size = len(item.external_ref)
        if size > self.max_length:
            return [f"external ref is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class AdaptiveVariantSnapshotAllowedCodeRule:
    allowed: list[str]

    def check(self, item: AdaptiveVariantSnapshot) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.code) in self.allowed:
            return [f"code {item.code} is blocked"]
        return []


@dataclass
class AdaptiveVariantSnapshotLabelLengthRule:
    max_length: int

    def check(self, item: AdaptiveVariantSnapshot) -> list[str]:
        size = len(item.label)
        if size > self.max_length:
            return [f"label is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class AdaptiveVariantSnapshotValidator:
    """Runs every rule of a adaptive variant snapshot."""

    rules: list[AdaptiveVariantSnapshotRule]

    def validate(self, item: AdaptiveVariantSnapshot) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: AdaptiveVariantSnapshot) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[AdaptiveVariantSnapshot]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_adaptive_variant_snapshot_validator() -> AdaptiveVariantSnapshotValidator:
    return AdaptiveVariantSnapshotValidator(
        rules=[AdaptiveVariantSnapshotRequiredCodeRule(message="adaptive variant snapshot needs a value"), AdaptiveVariantSnapshotCodePrefixRule(prefix="REF"), AdaptiveVariantSnapshotExternalRefLengthRule(max_length=32), AdaptiveVariantSnapshotAllowedCodeRule(allowed=["lenient", "legacy"]), AdaptiveVariantSnapshotLabelLengthRule(max_length=255)],
    )


class AdaptiveVariantSnapshotStore(Protocol):
    """Keeps adaptive variant snapshots by code."""

    def find(self, code: str) -> AdaptiveVariantSnapshot | None: ...

    def save(self, item: AdaptiveVariantSnapshot) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[AdaptiveVariantSnapshot]: ...


@dataclass
class MemoryAdaptiveVariantSnapshotStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, AdaptiveVariantSnapshot]
    order: list[str]

    def find(self, code: str) -> AdaptiveVariantSnapshot | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: AdaptiveVariantSnapshot) -> None:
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

    def list(self) -> list[AdaptiveVariantSnapshot]:
        out: list[AdaptiveVariantSnapshot] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_adaptive_variant_snapshot_store() -> AdaptiveVariantSnapshotStore:
    return MemoryAdaptiveVariantSnapshotStore(items={}, order=[])


@dataclass
class CachedAdaptiveVariantSnapshotStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryAdaptiveVariantSnapshotStore
    entries: dict[str, AdaptiveVariantSnapshot]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> AdaptiveVariantSnapshot | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> AdaptiveVariantSnapshot | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: AdaptiveVariantSnapshot) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[AdaptiveVariantSnapshot]:
        return self.inner.list()


def new_cached_adaptive_variant_snapshot_store(
    inner: MemoryAdaptiveVariantSnapshotStore,
    ttl: int,
    clock: Clock,
) -> AdaptiveVariantSnapshotStore:
    return CachedAdaptiveVariantSnapshotStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class AdaptiveVariantSnapshotQuery:
    """Selects adaptive variant snapshots. Empty fields match all."""

    label: str
    min_drift: float
    statuses: list[str]
    limit: int

    def matches(self, item: AdaptiveVariantSnapshot) -> bool:
        if self.label != "" and normalize(item.label) != normalize(self.label):
            return False
        if item.drift < self.min_drift:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[AdaptiveVariantSnapshot]) -> list[AdaptiveVariantSnapshot]:
        matched: list[AdaptiveVariantSnapshot] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_adaptive_variant_snapshots(
    store: AdaptiveVariantSnapshotStore,
    query: AdaptiveVariantSnapshotQuery,
) -> list[AdaptiveVariantSnapshot]:
    return query.apply(store.list())


class AdaptiveVariantSnapshotAdjuster(Protocol):
    """One step of the adaptive variant snapshot calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: AdaptiveVariantSnapshot, value: float) -> float: ...


@dataclass
class AdaptiveVariantSnapshotDriftOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus drift times {self.weight}"

    def adjust(self, item: AdaptiveVariantSnapshot, value: float) -> float:
        return value + item.drift * self.weight


@dataclass
class MinimumAdaptiveVariantSnapshotAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: AdaptiveVariantSnapshot, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class LabelAdaptiveVariantSnapshotAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by label"

    def adjust(self, item: AdaptiveVariantSnapshot, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class FlaggedAdaptiveVariantSnapshotAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: AdaptiveVariantSnapshot, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class AdaptiveVariantSnapshotEngine:
    """Runs the adaptive variant snapshot steps in order and keeps a trace of each."""

    steps: list[AdaptiveVariantSnapshotAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: AdaptiveVariantSnapshot) -> float:
        current = item.measured_value()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[AdaptiveVariantSnapshot]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_adaptive_variant_snapshot_engine(flags: Registry) -> AdaptiveVariantSnapshotEngine:
    return AdaptiveVariantSnapshotEngine(
        steps=[AdaptiveVariantSnapshotDriftOffsetAdjuster(weight=1.01), MinimumAdaptiveVariantSnapshotAdjuster(minimum=22.8), LabelAdaptiveVariantSnapshotAdjuster(factors={"north": 0.71}), FlaggedAdaptiveVariantSnapshotAdjuster(flags=flags, flag="adaptive-variant-snapshot-manual", percent=9.6)],
        trace=[],
        floor=0.7,
        ceiling=72606.4,
    )


@dataclass
class AdaptiveVariantSnapshotView:
    """How screens and exports show a adaptive variant snapshot."""

    code: str
    label: str
    drift_text: str
    dataset_id: str
    external_ref: str
    status_label: str


def to_adaptive_variant_snapshot_view(item: AdaptiveVariantSnapshot) -> AdaptiveVariantSnapshotView:
    return AdaptiveVariantSnapshotView(
        code=item.code,
        label=item.label,
        drift_text=format(item.drift, ".2f"),
        dataset_id=truncate(item.dataset_id, 80),
        external_ref=item.external_ref,
        status_label=f"{item.status}".upper(),
    )


def to_adaptive_variant_snapshot_views(items: list[AdaptiveVariantSnapshot]) -> list[AdaptiveVariantSnapshotView]:
    views: list[AdaptiveVariantSnapshotView] = []
    for item in items:
        views.append(to_adaptive_variant_snapshot_view(item))
    return views


def sum_adaptive_variant_snapshot_view(view: AdaptiveVariantSnapshotView) -> float:
    parsed_drift = float(view.drift_text)
    return parsed_drift


@dataclass
class AdaptiveVariantSnapshotReport:
    """Totals of adaptive variant snapshots by label."""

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


def build_adaptive_variant_snapshot_report(
    title: str,
    items: list[AdaptiveVariantSnapshot],
    clock: Clock,
) -> AdaptiveVariantSnapshotReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        # Closed records count too.
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.measured_value()
        counts[key] = counts.get(key, 0) + 1
    return AdaptiveVariantSnapshotReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class AdaptiveVariantSnapshotDesk:
    """Moves adaptive variant snapshots through their life cycle and keeps a journal of what it did."""

    store: AdaptiveVariantSnapshotStore
    validator: AdaptiveVariantSnapshotValidator
    clock: Clock
    journal: list[str]
    engine: AdaptiveVariantSnapshotEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def submit(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"adaptive variant snapshot {code} not found")
        self.validator.require_valid(item)
        item.move_to(AdaptiveVariantSnapshotStatus.QUEUED)
        self.store.save(item)
        self._note(f"{code} is queued")

    def finish(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"adaptive variant snapshot {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(AdaptiveVariantSnapshotStatus.FAILED)
        self.store.save(item)
        self._note(f"{code} is failed: {reason}")

    def estimate(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"adaptive variant snapshot {code} not found")
        result = self.engine.evaluate(item)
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


def new_adaptive_variant_snapshot_desk(
    store: AdaptiveVariantSnapshotStore,
    clock: Clock,
    flags: Registry,
) -> AdaptiveVariantSnapshotDesk:
    return AdaptiveVariantSnapshotDesk(
        store=store,
        validator=default_adaptive_variant_snapshot_validator(),
        clock=clock,
        journal=[],
        engine=default_adaptive_variant_snapshot_engine(flags),
    )


def classify_adaptive_variant_snapshot(score: float) -> str:
    """Names the band a adaptive variant snapshot score falls in."""
    if score < 53.4:
        return "high"
    if score < 55.7:
        return "critical"
    if score < 90.8:
        return "ok"
    return "low"


def adaptive_variant_snapshot_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 9)) * 0.61
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def normalize_adaptive_variant_snapshot_code(code: str) -> str:
    """Puts a adaptive variant snapshot code in its canonical AVS- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("AVS-"):
        return clean
    return f"AVS-{clean.replace(' ', '-')}"


def adaptive_variant_snapshot_bucket(value: float) -> str:
    lower = round_to(value - 50.0, 100.0)
    return f"{lower}-{lower + 100.0}"

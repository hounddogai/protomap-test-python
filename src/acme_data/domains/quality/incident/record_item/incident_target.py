"""Incident targets: the record, its validation rules, stores, calculation, views, reports, workflow, policies, and
what it derives from other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.quality.profile.draft.lenient_profile_snapshot import (
    LenientProfileSnapshot,
    lenient_profile_snapshot_weight,
)
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class IncidentTargetStatus(StrEnum):
    """Where a incident target is in its life cycle."""

    IDLE = "idle"
    WARMING = "warming"
    READY = "ready"
    DRAINING = "draining"
    STOPPED = "stopped"


@dataclass
class IncidentTarget:
    """One incident target, with what the planners need to act on it."""

    code: str
    label: str
    external_ref: str
    weight: float
    attempts: int
    threshold: float
    watermark: int
    source: str
    revision: int
    owner_id: str
    status: IncidentTargetStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case IncidentTargetStatus.STOPPED:
                return True
        return False

    def can_move_to(self, next_: IncidentTargetStatus) -> bool:
        match self.status:
            case IncidentTargetStatus.IDLE:
                return next_ == IncidentTargetStatus.WARMING
            case IncidentTargetStatus.WARMING:
                return next_ == IncidentTargetStatus.READY or next_ == IncidentTargetStatus.STOPPED
            case IncidentTargetStatus.READY:
                match next_:
                    case IncidentTargetStatus.DRAINING | IncidentTargetStatus.STOPPED:
                        return True
                return False
            case IncidentTargetStatus.DRAINING:
                match next_:
                    case IncidentTargetStatus.STOPPED:
                        return True
                return False
        return False

    def move_to(self, next_: IncidentTargetStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"incident target {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.revision += 1

    def display_label(self) -> str:
        return f"{self.code}: {self.label}"

    def adjusted_exposure(self) -> float:
        return round(float(self.watermark) - float(self.attempts), 2)

    def copy(self) -> IncidentTarget:
        return IncidentTarget(
            code=self.code,
            label=self.label,
            external_ref=self.external_ref,
            weight=self.weight,
            attempts=self.attempts,
            threshold=self.threshold,
            watermark=self.watermark,
            source=self.source,
            revision=self.revision,
            owner_id=self.owner_id,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.source)


def new_incident_target(code: str, label: str) -> IncidentTarget:
    """Starts a incident target in status idle."""
    return IncidentTarget(
        code=code,
        label=label,
        external_ref="",
        weight=0.0,
        attempts=0,
        threshold=0.0,
        watermark=0,
        source="",
        revision=0,
        owner_id="",
        status=IncidentTargetStatus.IDLE,
    )


class IncidentTargetRule(Protocol):
    """A rule a incident target must pass. Check returns its problems, or none."""

    def check(self, item: IncidentTarget) -> list[str]: ...


@dataclass
class IncidentTargetWeightRangeRule:
    min: float
    max: float

    def check(self, item: IncidentTarget) -> list[str]:
        value = item.weight
        if value < self.min or value > self.max:
            return [f"weight {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class IncidentTargetExternalRefLengthRule:
    max_length: int

    def check(self, item: IncidentTarget) -> list[str]:
        size = len(item.external_ref)
        if size > self.max_length:
            return [f"external ref is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class IncidentTargetCodePrefixRule:
    prefix: str

    def check(self, item: IncidentTarget) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class IncidentTargetCodeLengthRule:
    max_length: int

    def check(self, item: IncidentTarget) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class IncidentTargetSourceLengthRule:
    max_length: int

    def check(self, item: IncidentTarget) -> list[str]:
        size = len(item.source)
        if size > self.max_length:
            return [f"source is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class IncidentTargetValidator:
    """Runs every rule of a incident target."""

    rules: list[IncidentTargetRule]

    def validate(self, item: IncidentTarget) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: IncidentTarget) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[IncidentTarget]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_incident_target_validator() -> IncidentTargetValidator:
    return IncidentTargetValidator(
        rules=[IncidentTargetWeightRangeRule(min=9.2, max=2009.5), IncidentTargetExternalRefLengthRule(max_length=16), IncidentTargetCodePrefixRule(prefix="Q"), IncidentTargetCodeLengthRule(max_length=3600), IncidentTargetSourceLengthRule(max_length=1000)],
    )


class IncidentTargetStore(Protocol):
    """Keeps incident targets by code."""

    def find(self, code: str) -> IncidentTarget | None: ...

    def save(self, item: IncidentTarget) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[IncidentTarget]: ...


@dataclass
class MemoryIncidentTargetStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, IncidentTarget]
    order: list[str]

    def find(self, code: str) -> IncidentTarget | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: IncidentTarget) -> None:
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

    def list(self) -> list[IncidentTarget]:
        out: list[IncidentTarget] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_incident_target_store() -> IncidentTargetStore:
    return MemoryIncidentTargetStore(items={}, order=[])


@dataclass
class CachedIncidentTargetStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryIncidentTargetStore
    entries: dict[str, IncidentTarget]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> IncidentTarget | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> IncidentTarget | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: IncidentTarget) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[IncidentTarget]:
        return self.inner.list()


def new_cached_incident_target_store(
    inner: MemoryIncidentTargetStore,
    ttl: int,
    clock: Clock,
) -> IncidentTargetStore:
    return CachedIncidentTargetStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class IncidentTargetQuery:
    """Selects incident targets. Empty fields match all."""

    source: str
    min_revision: int
    statuses: list[str]
    limit: int

    def matches(self, item: IncidentTarget) -> bool:
        if self.source != "" and normalize(item.source) != normalize(self.source):
            return False
        if item.revision < self.min_revision:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[IncidentTarget]) -> list[IncidentTarget]:
        matched: list[IncidentTarget] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_incident_targets(store: IncidentTargetStore, query: IncidentTargetQuery) -> list[IncidentTarget]:
    return query.apply(store.list())


class IncidentTargetStep(Protocol):
    """One step of the incident target calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: IncidentTarget, value: float) -> float: ...


@dataclass
class CapIncidentTargetAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: IncidentTarget, value: float) -> float:
        return min(value, self.cap)


@dataclass
class IncidentTargetThresholdOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus threshold times {self.weight}"

    def adjust(self, item: IncidentTarget, value: float) -> float:
        return value + item.threshold * self.weight


@dataclass
class SourceIncidentTargetAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by source"

    def adjust(self, item: IncidentTarget, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class RoundingIncidentTargetAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: IncidentTarget, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class FlaggedIncidentTargetAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: IncidentTarget, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class MinimumIncidentTargetAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: IncidentTarget, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class IncidentTargetEngine:
    """Runs the incident target steps in order and keeps a trace of each."""

    steps: list[IncidentTargetStep]
    trace: list[str]
    floor: float
    ceiling: float

    def run(self, item: IncidentTarget) -> float:
        current = item.adjusted_exposure()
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

    def evaluate_all(self, items: list[IncidentTarget]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.run(item)
        return results


def default_incident_target_engine(flags: Registry) -> IncidentTargetEngine:
    return IncidentTargetEngine(
        steps=[CapIncidentTargetAdjuster(cap=9340.0), IncidentTargetThresholdOffsetAdjuster(weight=0.2), SourceIncidentTargetAdjuster(factors={"retail": 0.7, "west": 0.83, "east": 0.94}), RoundingIncidentTargetAdjuster(step=0.1), FlaggedIncidentTargetAdjuster(flags=flags, flag="incident-target-scheduled", percent=3.6), MinimumIncidentTargetAdjuster(minimum=43.7)],
        trace=[],
        floor=0.6,
        ceiling=63717.1,
    )


@dataclass
class IncidentTargetView:
    """How screens and exports show a incident target."""

    code: str
    label: str
    external_ref_text: str
    weight: str
    attempts: str
    threshold: str
    watermark: str
    source_text: str
    revision: str
    owner_id_text: str
    status_label: str


def to_incident_target_view(item: IncidentTarget) -> IncidentTargetView:
    return IncidentTargetView(
        code=item.code,
        label=item.label,
        external_ref_text=item.external_ref,
        weight=format(item.weight, ".2f"),
        attempts=str(item.attempts),
        threshold=format(item.threshold, ".2f"),
        watermark=str(item.watermark),
        source_text=item.source,
        revision=str(item.revision),
        owner_id_text=item.owner_id,
        status_label=f"{item.status}".upper(),
    )


def to_incident_target_views(items: list[IncidentTarget]) -> list[IncidentTargetView]:
    views: list[IncidentTargetView] = []
    for item in items:
        views.append(to_incident_target_view(item))
    return views


def sum_incident_target_view(view: IncidentTargetView) -> float:
    parsed_weight = float(view.weight)
    parsed_attempts = int(view.attempts)
    parsed_threshold = float(view.threshold)
    return parsed_weight + float(parsed_attempts) + parsed_threshold


@dataclass
class IncidentTargetReport:
    """Totals of incident targets by source."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["source", "count", "total", "share"])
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


def build_incident_target_report(title: str, items: list[IncidentTarget], clock: Clock) -> IncidentTargetReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        if item.is_terminal():
            continue
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.adjusted_exposure()
        counts[key] = counts.get(key, 0) + 1
    return IncidentTargetReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class IncidentTargetDesk:
    """Moves incident targets through their life cycle and keeps a journal of what it did."""

    store: IncidentTargetStore
    validator: IncidentTargetValidator
    clock: Clock
    journal: list[str]
    engine: IncidentTargetEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def open(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"incident target {code} not found")
        self.validator.require_valid(item)
        item.move_to(IncidentTargetStatus.WARMING)
        self.store.save(item)
        self._note(f"{code} is warming")

    def close(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"incident target {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(IncidentTargetStatus.STOPPED)
        self.store.save(item)
        self._note(f"{code} is stopped: {reason}")

    def evaluate(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"incident target {code} not found")
        result = self.engine.run(item)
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


def new_incident_target_desk(store: IncidentTargetStore, clock: Clock, flags: Registry) -> IncidentTargetDesk:
    return IncidentTargetDesk(
        store=store,
        validator=default_incident_target_validator(),
        clock=clock,
        journal=[],
        engine=default_incident_target_engine(flags),
    )


def classify_incident_target(score: float) -> str:
    """Names the band a incident target score falls in."""
    if score < 24.0:
        return "medium"
    if score < 42.3:
        return "ok"
    if score < 47.7:
        return "high"
    return "minimal"


def incident_target_bucket(value: float) -> str:
    lower = round_to(value - 50.0, 100.0)
    return f"{lower}-{lower + 100.0}"


def summarize_lenient_profile_snapshots_for_target(items: list[LenientProfileSnapshot]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.projected_exposure()
    return totals


def derive_incident_targets_from_snapshot(items: list[LenientProfileSnapshot]) -> list[IncidentTarget]:
    out: list[IncidentTarget] = []
    for item in items:
        derived = new_incident_target(item.code + "-copy", item.label())
        out.append(derived)
    return out


def estimate_incident_target(item: IncidentTarget) -> float:
    return lenient_profile_snapshot_weight(2, True)

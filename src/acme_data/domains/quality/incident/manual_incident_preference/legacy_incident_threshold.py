"""Legacy incident thresholds: the record, its validation rules, stores, calculation, views, reports, workflow,
policies, and what it derives from other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.quality.quarantine.quarantine_bundle.global_quarantine_bundle import (
    global_quarantine_bundle_bucket,
)
from acme_data.domains.quality.quarantine.quarantine_bundle.quarantine_score import QuarantineScore
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take
from acme_data.kit.numbers import percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class LegacyIncidentThresholdStatus(StrEnum):
    """Where a legacy incident threshold is in its life cycle."""

    DRAFT = "draft"
    PENDING = "pending"
    ACTIVE = "active"
    SUSPENDED = "suspended"
    CLOSED = "closed"


@dataclass
class LegacyIncidentThreshold:
    """One legacy incident threshold, with what the planners need to act on it."""

    code: str
    label: str
    title: str
    dataset_id: str
    channel: str
    feature_name: str
    cost: float
    external_ref: str
    checksum: str
    version: int
    status: LegacyIncidentThresholdStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case LegacyIncidentThresholdStatus.CLOSED:
                return True
        return False

    def can_move_to(self, next_: LegacyIncidentThresholdStatus) -> bool:
        match self.status:
            case LegacyIncidentThresholdStatus.DRAFT:
                return next_ == LegacyIncidentThresholdStatus.ACTIVE
            case LegacyIncidentThresholdStatus.PENDING:
                return next_ == LegacyIncidentThresholdStatus.SUSPENDED
            case LegacyIncidentThresholdStatus.ACTIVE:
                return next_ == LegacyIncidentThresholdStatus.SUSPENDED or next_ == LegacyIncidentThresholdStatus.CLOSED
            case LegacyIncidentThresholdStatus.SUSPENDED:
                match next_:
                    case LegacyIncidentThresholdStatus.CLOSED:
                        return True
                return False
        return False

    def move_to(self, next_: LegacyIncidentThresholdStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"legacy incident threshold {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.version += 1

    def display_label(self) -> str:
        return f"{self.code} [{self.label}]"

    def net_value(self) -> float:
        return round(float(self.version) * self.cost, 2)

    def copy(self) -> LegacyIncidentThreshold:
        return LegacyIncidentThreshold(
            code=self.code,
            label=self.label,
            title=self.title,
            dataset_id=self.dataset_id,
            channel=self.channel,
            feature_name=self.feature_name,
            cost=self.cost,
            external_ref=self.external_ref,
            checksum=self.checksum,
            version=self.version,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.channel)


def new_legacy_incident_threshold(code: str, label: str) -> LegacyIncidentThreshold:
    """Starts a legacy incident threshold in status draft."""
    return LegacyIncidentThreshold(
        code=code,
        label=label,
        title="",
        dataset_id="",
        channel="",
        feature_name="",
        cost=0.0,
        external_ref="",
        checksum="",
        version=0,
        status=LegacyIncidentThresholdStatus.DRAFT,
    )


class LegacyIncidentThresholdRule(Protocol):
    """A rule a legacy incident threshold must pass. Check returns its problems, or none."""

    def check(self, item: LegacyIncidentThreshold) -> list[str]: ...


@dataclass
class LegacyIncidentThresholdTitleLengthRule:
    max_length: int

    def check(self, item: LegacyIncidentThreshold) -> list[str]:
        size = len(item.title)
        if size > self.max_length:
            return [f"title is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class LegacyIncidentThresholdCodeLengthRule:
    max_length: int

    def check(self, item: LegacyIncidentThreshold) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class LegacyIncidentThresholdRequiredDatasetIdRule:
    message: str

    def check(self, item: LegacyIncidentThreshold) -> list[str]:
        if item.dataset_id.strip() == "":
            return [self.message]
        return []


@dataclass
class LegacyIncidentThresholdRequiredLabelRule:
    message: str

    def check(self, item: LegacyIncidentThreshold) -> list[str]:
        if item.label.strip() == "":
            return [self.message]
        return []


@dataclass
class LegacyIncidentThresholdCostRangeRule:
    min: float
    max: float

    def check(self, item: LegacyIncidentThreshold) -> list[str]:
        value = item.cost
        problems: list[str] = []
        if value < self.min:
            problems.append(f"cost {value} is below {self.min}")
        if value > self.max:
            problems.append(f"cost {value} is above {self.max}")
        return problems


@dataclass
class LegacyIncidentThresholdLabelLengthRule:
    max_length: int

    def check(self, item: LegacyIncidentThreshold) -> list[str]:
        size = len(item.label)
        if size > self.max_length:
            return [f"label is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class LegacyIncidentThresholdValidator:
    """Runs every rule of a legacy incident threshold."""

    rules: list[LegacyIncidentThresholdRule]

    def validate(self, item: LegacyIncidentThreshold) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: LegacyIncidentThreshold) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[LegacyIncidentThreshold]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_legacy_incident_threshold_validator() -> LegacyIncidentThresholdValidator:
    return LegacyIncidentThresholdValidator(
        rules=[LegacyIncidentThresholdTitleLengthRule(max_length=120), LegacyIncidentThresholdCodeLengthRule(max_length=64), LegacyIncidentThresholdRequiredDatasetIdRule(message="legacy incident threshold needs a value"), LegacyIncidentThresholdRequiredLabelRule(message="legacy incident threshold needs this field"), LegacyIncidentThresholdCostRangeRule(min=0.2, max=3752.4), LegacyIncidentThresholdLabelLengthRule(max_length=3600)],
    )


class LegacyIncidentThresholdStore(Protocol):
    """Keeps legacy incident thresholds by code."""

    def find(self, code: str) -> LegacyIncidentThreshold | None: ...

    def save(self, item: LegacyIncidentThreshold) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[LegacyIncidentThreshold]: ...


@dataclass
class MemoryLegacyIncidentThresholdStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, LegacyIncidentThreshold]
    order: list[str]

    def find(self, code: str) -> LegacyIncidentThreshold | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: LegacyIncidentThreshold) -> None:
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

    def list(self) -> list[LegacyIncidentThreshold]:
        out: list[LegacyIncidentThreshold] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_legacy_incident_threshold_store() -> LegacyIncidentThresholdStore:
    return MemoryLegacyIncidentThresholdStore(items={}, order=[])


@dataclass
class CachedLegacyIncidentThresholdStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryLegacyIncidentThresholdStore
    entries: dict[str, LegacyIncidentThreshold]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> LegacyIncidentThreshold | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> LegacyIncidentThreshold | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: LegacyIncidentThreshold) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[LegacyIncidentThreshold]:
        return self.inner.list()


def new_cached_legacy_incident_threshold_store(
    inner: MemoryLegacyIncidentThresholdStore,
    ttl: int,
    clock: Clock,
) -> LegacyIncidentThresholdStore:
    return CachedLegacyIncidentThresholdStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class LegacyIncidentThresholdQuery:
    """Selects legacy incident thresholds. Empty fields match all."""

    channel: str
    min_version: int
    statuses: list[str]
    limit: int

    def matches(self, item: LegacyIncidentThreshold) -> bool:
        if self.channel != "" and normalize(item.channel) != normalize(self.channel):
            return False
        if item.version < self.min_version:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[LegacyIncidentThreshold]) -> list[LegacyIncidentThreshold]:
        matched: list[LegacyIncidentThreshold] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_legacy_incident_thresholds(
    store: LegacyIncidentThresholdStore,
    query: LegacyIncidentThresholdQuery,
) -> list[LegacyIncidentThreshold]:
    return query.apply(store.list())


class LegacyIncidentThresholdAdjuster(Protocol):
    """One step of the legacy incident threshold calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: LegacyIncidentThreshold, value: float) -> float: ...


@dataclass
class LegacyIncidentThresholdVersionOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus version times {self.weight}"

    def adjust(self, item: LegacyIncidentThreshold, value: float) -> float:
        return value + float(item.version) * self.weight


@dataclass
class CapLegacyIncidentThresholdAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: LegacyIncidentThreshold, value: float) -> float:
        return min(value, self.cap)


@dataclass
class RoundingLegacyIncidentThresholdAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: LegacyIncidentThreshold, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class MinimumLegacyIncidentThresholdAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: LegacyIncidentThreshold, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class TieredLegacyIncidentThresholdAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: LegacyIncidentThreshold, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class PercentLegacyIncidentThresholdAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: LegacyIncidentThreshold, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class LegacyIncidentThresholdEngine:
    """Runs the legacy incident threshold steps in order and keeps a trace of each."""

    steps: list[LegacyIncidentThresholdAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def compute(self, item: LegacyIncidentThreshold) -> float:
        current = item.net_value()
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

    def evaluate_all(self, items: list[LegacyIncidentThreshold]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.compute(item)
        return results


def default_legacy_incident_threshold_engine() -> LegacyIncidentThresholdEngine:
    return LegacyIncidentThresholdEngine(
        steps=[LegacyIncidentThresholdVersionOffsetAdjuster(weight=0.4), CapLegacyIncidentThresholdAdjuster(cap=25300.0), RoundingLegacyIncidentThresholdAdjuster(step=1.0), MinimumLegacyIncidentThresholdAdjuster(minimum=40.4), TieredLegacyIncidentThresholdAdjuster(bounds=[2930.0, 4242.0, 5370.0], rates=[1.09, 1.15, 1.08]), PercentLegacyIncidentThresholdAdjuster(percent=15.0)],
        trace=[],
        floor=2.3,
        ceiling=54871.2,
    )


@dataclass
class LegacyIncidentThresholdView:
    """How screens and exports show a legacy incident threshold."""

    code_text: str
    label_text: str
    title: str
    dataset_id: str
    channel: str
    feature_name: str
    cost_text: str
    external_ref: str
    checksum: str
    version: str
    status_label: str


def to_legacy_incident_threshold_view(item: LegacyIncidentThreshold) -> LegacyIncidentThresholdView:
    return LegacyIncidentThresholdView(
        code_text=item.code,
        label_text=truncate(item.label, 40),
        title=item.title,
        dataset_id=item.dataset_id,
        channel=item.channel,
        feature_name=item.feature_name,
        cost_text=format(item.cost, ".2f"),
        external_ref=truncate(item.external_ref, 80),
        checksum=item.checksum,
        version=str(item.version),
        status_label=f"{item.status}".upper(),
    )


def to_legacy_incident_threshold_views(items: list[LegacyIncidentThreshold]) -> list[LegacyIncidentThresholdView]:
    views: list[LegacyIncidentThresholdView] = []
    for item in items:
        views.append(to_legacy_incident_threshold_view(item))
    return views


def sum_legacy_incident_threshold_view(view: LegacyIncidentThresholdView) -> float:
    parsed_cost = float(view.cost_text)
    parsed_version = int(view.version)
    return parsed_cost + float(parsed_version)


@dataclass
class LegacyIncidentThresholdReport:
    """Totals of legacy incident thresholds by channel."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["channel", "count", "total", "share"])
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


def build_legacy_incident_threshold_report(
    title: str,
    items: list[LegacyIncidentThreshold],
    clock: Clock,
) -> LegacyIncidentThresholdReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        # Closed records count too.
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.net_value()
        counts[key] = counts.get(key, 0) + 1
    return LegacyIncidentThresholdReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class LegacyIncidentThresholdService:
    """Moves legacy incident thresholds through their life cycle and keeps a journal of what it did."""

    store: LegacyIncidentThresholdStore
    validator: LegacyIncidentThresholdValidator
    clock: Clock
    journal: list[str]
    engine: LegacyIncidentThresholdEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def advance(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"legacy incident threshold {code} not found")
        self.validator.require_valid(item)
        item.move_to(LegacyIncidentThresholdStatus.PENDING)
        self.store.save(item)
        self._note(f"{code} is pending")

    def retire(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"legacy incident threshold {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(LegacyIncidentThresholdStatus.CLOSED)
        self.store.save(item)
        self._note(f"{code} is closed: {reason}")

    def quote(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"legacy incident threshold {code} not found")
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


def new_legacy_incident_threshold_service(
    store: LegacyIncidentThresholdStore,
    clock: Clock,
) -> LegacyIncidentThresholdService:
    return LegacyIncidentThresholdService(
        store=store,
        validator=default_legacy_incident_threshold_validator(),
        clock=clock,
        journal=[],
        engine=default_legacy_incident_threshold_engine(),
    )


def classify_legacy_incident_threshold(score: float) -> str:
    """Names the band a legacy incident threshold score falls in."""
    if score < 24.9:
        return "critical"
    if score < 86.5:
        return "minimal"
    if score < 89.9:
        return "low"
    return "high"


def legacy_incident_threshold_bucket(value: float) -> str:
    lower = round_to(value - 5.0, 10.0)
    return f"{lower}-{lower + 10.0}"


def legacy_incident_threshold_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 60:
        return 0
    return span // 3600


def summarize_quarantine_scores_for_threshold(items: list[QuarantineScore]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.adjusted_load()
    return totals


def derive_legacy_incident_thresholds_from_score(items: list[QuarantineScore]) -> list[LegacyIncidentThreshold]:
    out: list[LegacyIncidentThreshold] = []
    for item in items:
        derived = new_legacy_incident_threshold(item.code + "-copy", item.display_label())
        out.append(derived)
    return out


def reconcile_legacy_incident_threshold(item: LegacyIncidentThreshold) -> str:
    return global_quarantine_bundle_bucket(item.net_value())

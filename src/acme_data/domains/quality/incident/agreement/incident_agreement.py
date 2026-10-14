"""Incident agreements: the record, its validation rules, stores, calculation, views, reports, policies, and what it
derives from other records.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.quality.rule_set.mapping.rule_set_metric import classify_rule_set_metric
from acme_data.domains.quality.rule_set.mapping.rule_set_reservation import RuleSetReservation
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take
from acme_data.kit.numbers import clamp_float, percent
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class IncidentAgreementStatus(StrEnum):
    """Where a incident agreement is in its life cycle."""

    OPEN = "open"
    IN_REVIEW = "in_review"
    RESOLVED = "resolved"
    REOPENED = "reopened"
    ARCHIVED = "archived"


@dataclass
class IncidentAgreement:
    """A incident agreement. Its code is unique within a tenant."""

    code: str
    name: str
    ceiling: float
    pinned: bool
    unit: str
    rate: float
    partition: str
    channel: str
    ends_at: int
    reviewer: str
    drift: float
    status: IncidentAgreementStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case IncidentAgreementStatus.ARCHIVED:
                return True
        return False

    def can_move_to(self, next_: IncidentAgreementStatus) -> bool:
        match self.status:
            case IncidentAgreementStatus.OPEN:
                match next_:
                    case IncidentAgreementStatus.ARCHIVED:
                        return True
                return False
            case IncidentAgreementStatus.IN_REVIEW:
                match next_:
                    case IncidentAgreementStatus.RESOLVED:
                        return True
                return False
            case IncidentAgreementStatus.RESOLVED:
                match next_:
                    case IncidentAgreementStatus.REOPENED:
                        return True
                return False
            case IncidentAgreementStatus.REOPENED:
                match next_:
                    case IncidentAgreementStatus.ARCHIVED:
                        return True
                return False
        return False

    def move_to(self, next_: IncidentAgreementStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"incident agreement {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.ends_at = int(time.time())

    def label(self) -> str:
        return f"{self.code} / {self.name}"

    def adjusted_exposure(self) -> float:
        return round(self.rate + self.ceiling, 2)

    def copy(self) -> IncidentAgreement:
        return IncidentAgreement(
            code=self.code,
            name=self.name,
            ceiling=self.ceiling,
            pinned=self.pinned,
            unit=self.unit,
            rate=self.rate,
            partition=self.partition,
            channel=self.channel,
            ends_at=self.ends_at,
            reviewer=self.reviewer,
            drift=self.drift,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.unit)


def new_incident_agreement(code: str, name: str) -> IncidentAgreement:
    """Starts a incident agreement in status open."""
    return IncidentAgreement(
        code=code,
        name=name,
        ceiling=0.0,
        pinned=False,
        unit="",
        rate=0.0,
        partition="",
        channel="",
        ends_at=0,
        reviewer="",
        drift=0.0,
        status=IncidentAgreementStatus.OPEN,
    )


class IncidentAgreementRule(Protocol):
    """A rule a incident agreement must pass. Check returns its problems, or none."""

    def check(self, item: IncidentAgreement) -> list[str]: ...


@dataclass
class IncidentAgreementAllowedCodeRule:
    allowed: list[str]

    def check(self, item: IncidentAgreement) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.code) in self.allowed:
            return [f"code {item.code} is duplicated"]
        return []


@dataclass
class IncidentAgreementDriftRangeRule:
    min: float
    max: float

    def check(self, item: IncidentAgreement) -> list[str]:
        value = item.drift
        if value < self.min or value > self.max:
            return [f"drift {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class IncidentAgreementUnitLengthRule:
    max_length: int

    def check(self, item: IncidentAgreement) -> list[str]:
        size = len(item.unit)
        if size > self.max_length:
            return [f"unit is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class IncidentAgreementPinnedGuardRule:
    limit: float

    def check(self, item: IncidentAgreement) -> list[str]:
        if item.pinned and item.ceiling > self.limit:
            return [f"ceiling {item.ceiling} exceeds {self.limit} while pinned"]
        return []


@dataclass
class IncidentAgreementPartitionLengthRule:
    max_length: int

    def check(self, item: IncidentAgreement) -> list[str]:
        size = len(item.partition)
        if size > self.max_length:
            return [f"partition is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class IncidentAgreementCeilingRangeRule:
    min: float
    max: float

    def check(self, item: IncidentAgreement) -> list[str]:
        value = item.ceiling
        if value < self.min or value > self.max:
            return [f"ceiling {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class IncidentAgreementValidator:
    """Runs every rule of a incident agreement."""

    rules: list[IncidentAgreementRule]

    def validate(self, item: IncidentAgreement) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: IncidentAgreement) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[IncidentAgreement]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_incident_agreement_validator() -> IncidentAgreementValidator:
    return IncidentAgreementValidator(
        rules=[IncidentAgreementAllowedCodeRule(allowed=["lenient", "lenient", "adaptive"]), IncidentAgreementDriftRangeRule(min=6.6, max=4620.7), IncidentAgreementUnitLengthRule(max_length=16), IncidentAgreementPinnedGuardRule(limit=2.1), IncidentAgreementPartitionLengthRule(max_length=64), IncidentAgreementCeilingRangeRule(min=4.4, max=808.6)],
    )


class IncidentAgreementStore(Protocol):
    """Keeps incident agreements by code."""

    def find(self, code: str) -> IncidentAgreement | None: ...

    def save(self, item: IncidentAgreement) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[IncidentAgreement]: ...


@dataclass
class MemoryIncidentAgreementStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, IncidentAgreement]
    order: list[str]

    def find(self, code: str) -> IncidentAgreement | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: IncidentAgreement) -> None:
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

    def list(self) -> list[IncidentAgreement]:
        out: list[IncidentAgreement] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_incident_agreement_store() -> IncidentAgreementStore:
    return MemoryIncidentAgreementStore(items={}, order=[])


@dataclass
class CachedIncidentAgreementStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryIncidentAgreementStore
    entries: dict[str, IncidentAgreement]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> IncidentAgreement | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> IncidentAgreement | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: IncidentAgreement) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[IncidentAgreement]:
        return self.inner.list()


def new_cached_incident_agreement_store(
    inner: MemoryIncidentAgreementStore,
    ttl: int,
    clock: Clock,
) -> IncidentAgreementStore:
    return CachedIncidentAgreementStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class IncidentAgreementQuery:
    """Selects incident agreements. Empty fields match all."""

    unit: str
    min_ceiling: float
    statuses: list[str]
    limit: int

    def matches(self, item: IncidentAgreement) -> bool:
        if self.unit != "" and normalize(item.unit) != normalize(self.unit):
            return False
        if item.ceiling < self.min_ceiling:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[IncidentAgreement]) -> list[IncidentAgreement]:
        matched: list[IncidentAgreement] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_incident_agreements(
    store: IncidentAgreementStore,
    query: IncidentAgreementQuery,
) -> list[IncidentAgreement]:
    return query.apply(store.list())


class IncidentAgreementStep(Protocol):
    """One step of the incident agreement calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: IncidentAgreement, value: float) -> float: ...


@dataclass
class PercentIncidentAgreementAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: IncidentAgreement, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class IncidentAgreementRateOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus rate times {self.weight}"

    def adjust(self, item: IncidentAgreement, value: float) -> float:
        return value + item.rate * self.weight


@dataclass
class TieredIncidentAgreementAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: IncidentAgreement, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class UnitIncidentAgreementAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by unit"

    def adjust(self, item: IncidentAgreement, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class CapIncidentAgreementAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: IncidentAgreement, value: float) -> float:
        return min(value, self.cap)


@dataclass
class MinimumIncidentAgreementAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: IncidentAgreement, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class IncidentAgreementEngine:
    """Runs the incident agreement steps in order and keeps a trace of each."""

    steps: list[IncidentAgreementStep]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: IncidentAgreement) -> float:
        current = item.adjusted_exposure()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[IncidentAgreement]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_incident_agreement_engine() -> IncidentAgreementEngine:
    return IncidentAgreementEngine(
        steps=[PercentIncidentAgreementAdjuster(percent=-5.0), IncidentAgreementRateOffsetAdjuster(weight=0.33), TieredIncidentAgreementAdjuster(bounds=[1445.0, 8824.0], rates=[0.85, 1.06]), UnitIncidentAgreementAdjuster(factors={"west": 1.23, "retail": 0.72}), CapIncidentAgreementAdjuster(cap=22565.0), MinimumIncidentAgreementAdjuster(minimum=4.0)],
        trace=[],
        floor=4.5,
        ceiling=23228.7,
    )


@dataclass
class IncidentAgreementView:
    """How screens and exports show a incident agreement."""

    code: str
    name: str
    ceiling: str
    pinned_text: str
    unit: str
    rate: str
    partition_text: str
    channel: str
    ends_at_text: str
    reviewer: str
    drift: str
    status_label: str


def to_incident_agreement_view(item: IncidentAgreement) -> IncidentAgreementView:
    return IncidentAgreementView(
        code=item.code,
        name=item.name,
        ceiling=format(item.ceiling, ".2f"),
        pinned_text=f"{item.pinned}",
        unit=item.unit,
        rate=format(item.rate, ".2f"),
        partition_text=item.partition,
        channel=item.channel,
        ends_at_text=str(item.ends_at),
        reviewer=item.reviewer,
        drift=format(item.drift, ".2f"),
        status_label=f"{item.status}".upper(),
    )


def to_incident_agreement_views(items: list[IncidentAgreement]) -> list[IncidentAgreementView]:
    views: list[IncidentAgreementView] = []
    for item in items:
        views.append(to_incident_agreement_view(item))
    return views


def sum_incident_agreement_view(view: IncidentAgreementView) -> float:
    parsed_ceiling = float(view.ceiling)
    parsed_rate = float(view.rate)
    parsed_ends_at = int(view.ends_at_text)
    return parsed_ceiling + parsed_rate + float(parsed_ends_at)


@dataclass
class IncidentAgreementReport:
    """Totals of incident agreements by unit."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["unit", "count", "total", "share"])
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


def build_incident_agreement_report(
    title: str,
    items: list[IncidentAgreement],
    clock: Clock,
) -> IncidentAgreementReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        if item.is_terminal():
            continue
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.adjusted_exposure()
        counts[key] = counts.get(key, 0) + 1
    return IncidentAgreementReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def probe_incident_agreement() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("incident-agreement")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 5)
    except ValueError:
        return -1
    calls += used
    return calls


def normalize_incident_agreement_code(code: str) -> str:
    """Puts a incident agreement code in its canonical IA- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("IA-"):
        return clean
    return f"IA-{clean.replace(' ', '-')}"


def incident_agreement_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 3600:
        return 0
    return span // 86400


def summarize_rule_set_reservations_for_agreement(items: list[RuleSetReservation]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.net_total()
    return totals


def derive_incident_agreements_from_reservation(items: list[RuleSetReservation]) -> list[IncidentAgreement]:
    out: list[IncidentAgreement] = []
    for item in items:
        derived = new_incident_agreement(item.code + "-plan", item.label())
        out.append(derived)
    return out


def compute_incident_agreement(item: IncidentAgreement) -> str:
    return classify_rule_set_metric(item.adjusted_exposure())

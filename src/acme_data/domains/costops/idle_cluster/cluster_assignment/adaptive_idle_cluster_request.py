"""Adaptive idle cluster requests: the record, its validation rules, stores, calculation, views, reports, workflow, and
policies.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take
from acme_data.kit.numbers import clamp, percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class AdaptiveIdleClusterRequestStatus(StrEnum):
    """Where a adaptive idle cluster request is in its life cycle."""

    IDLE = "idle"
    WARMING = "warming"
    READY = "ready"
    DRAINING = "draining"
    STOPPED = "stopped"


@dataclass
class AdaptiveIdleClusterRequest:
    """A adaptive idle cluster request. Its code is unique within a tenant."""

    code: str
    name: str
    owner_team: str
    updated_at: int
    accuracy: float
    watermark: int
    quantity: int
    attributes: dict[str, str]
    bytes_scanned: int
    summary: str
    model_id: str
    status: AdaptiveIdleClusterRequestStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case AdaptiveIdleClusterRequestStatus.STOPPED:
                return True
        return False

    def can_move_to(self, next_: AdaptiveIdleClusterRequestStatus) -> bool:
        match self.status:
            case AdaptiveIdleClusterRequestStatus.IDLE:
                match next_:
                    case AdaptiveIdleClusterRequestStatus.WARMING | AdaptiveIdleClusterRequestStatus.READY:
                        return True
                return False
            case AdaptiveIdleClusterRequestStatus.WARMING:
                match next_:
                    case AdaptiveIdleClusterRequestStatus.DRAINING | AdaptiveIdleClusterRequestStatus.STOPPED:
                        return True
                return False
            case AdaptiveIdleClusterRequestStatus.READY:
                match next_:
                    case AdaptiveIdleClusterRequestStatus.STOPPED:
                        return True
                return False
            case AdaptiveIdleClusterRequestStatus.DRAINING:
                match next_:
                    case AdaptiveIdleClusterRequestStatus.STOPPED:
                        return True
                return False
        return False

    def move_to(self, next_: AdaptiveIdleClusterRequestStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"adaptive idle cluster request {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.updated_at = int(time.time())

    def label(self) -> str:
        return f"{self.code} / {self.name}"

    def attribute(self, key: str, fallback: str) -> str:
        found = self.attributes.get(key)
        if found is None:
            return fallback
        if found.strip() == "":
            return fallback
        return found

    def net_volume(self) -> float:
        return round(float(self.updated_at) - float(self.bytes_scanned), 2)

    def copy(self) -> AdaptiveIdleClusterRequest:
        return AdaptiveIdleClusterRequest(
            code=self.code,
            name=self.name,
            owner_team=self.owner_team,
            updated_at=self.updated_at,
            accuracy=self.accuracy,
            watermark=self.watermark,
            quantity=self.quantity,
            attributes=self.attributes,
            bytes_scanned=self.bytes_scanned,
            summary=self.summary,
            model_id=self.model_id,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.owner_team)


def new_adaptive_idle_cluster_request(code: str, name: str) -> AdaptiveIdleClusterRequest:
    """Starts a adaptive idle cluster request in status idle."""
    return AdaptiveIdleClusterRequest(
        code=code,
        name=name,
        owner_team="",
        updated_at=0,
        accuracy=0.0,
        watermark=0,
        quantity=0,
        attributes={},
        bytes_scanned=0,
        summary="",
        model_id="",
        status=AdaptiveIdleClusterRequestStatus.IDLE,
    )


class AdaptiveIdleClusterRequestRule(Protocol):
    """A rule a adaptive idle cluster request must pass. Check returns its problems, or none."""

    def check(self, item: AdaptiveIdleClusterRequest) -> list[str]: ...


@dataclass
class AdaptiveIdleClusterRequestCodePrefixRule:
    prefix: str

    def check(self, item: AdaptiveIdleClusterRequest) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class AdaptiveIdleClusterRequestQuantityRangeRule:
    min: int
    max: int

    def check(self, item: AdaptiveIdleClusterRequest) -> list[str]:
        value = item.quantity
        problems: list[str] = []
        if value < self.min:
            problems.append(f"quantity {value} is below {self.min}")
        if value > self.max:
            problems.append(f"quantity {value} is above {self.max}")
        return problems


@dataclass
class AdaptiveIdleClusterRequestUpdatedAtRangeRule:
    min: int
    max: int

    def check(self, item: AdaptiveIdleClusterRequest) -> list[str]:
        value = item.updated_at
        if value < self.min or value > self.max:
            return [f"updated at {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class AdaptiveIdleClusterRequestValidator:
    """Runs every rule of a adaptive idle cluster request."""

    rules: list[AdaptiveIdleClusterRequestRule]

    def validate(self, item: AdaptiveIdleClusterRequest) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: AdaptiveIdleClusterRequest) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[AdaptiveIdleClusterRequest]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_adaptive_idle_cluster_request_validator() -> AdaptiveIdleClusterRequestValidator:
    return AdaptiveIdleClusterRequestValidator(
        rules=[AdaptiveIdleClusterRequestCodePrefixRule(prefix="REF"), AdaptiveIdleClusterRequestQuantityRangeRule(min=32, max=80), AdaptiveIdleClusterRequestUpdatedAtRangeRule(min=80, max=86400)],
    )


class AdaptiveIdleClusterRequestStore(Protocol):
    """Keeps adaptive idle cluster requests by code."""

    def find(self, code: str) -> AdaptiveIdleClusterRequest | None: ...

    def save(self, item: AdaptiveIdleClusterRequest) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[AdaptiveIdleClusterRequest]: ...


@dataclass
class MemoryAdaptiveIdleClusterRequestStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, AdaptiveIdleClusterRequest]
    order: list[str]

    def find(self, code: str) -> AdaptiveIdleClusterRequest | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: AdaptiveIdleClusterRequest) -> None:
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

    def list(self) -> list[AdaptiveIdleClusterRequest]:
        out: list[AdaptiveIdleClusterRequest] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_adaptive_idle_cluster_request_store() -> AdaptiveIdleClusterRequestStore:
    return MemoryAdaptiveIdleClusterRequestStore(items={}, order=[])


@dataclass
class CachedAdaptiveIdleClusterRequestStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryAdaptiveIdleClusterRequestStore
    entries: dict[str, AdaptiveIdleClusterRequest]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> AdaptiveIdleClusterRequest | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> AdaptiveIdleClusterRequest | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: AdaptiveIdleClusterRequest) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[AdaptiveIdleClusterRequest]:
        return self.inner.list()


def new_cached_adaptive_idle_cluster_request_store(
    inner: MemoryAdaptiveIdleClusterRequestStore,
    ttl: int,
    clock: Clock,
) -> AdaptiveIdleClusterRequestStore:
    return CachedAdaptiveIdleClusterRequestStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class AdaptiveIdleClusterRequestQuery:
    """Selects adaptive idle cluster requests. Empty fields match all."""

    owner_team: str
    min_bytes_scanned: int
    statuses: list[str]
    limit: int

    def matches(self, item: AdaptiveIdleClusterRequest) -> bool:
        if self.owner_team != "" and normalize(item.owner_team) != normalize(self.owner_team):
            return False
        if item.bytes_scanned < self.min_bytes_scanned:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[AdaptiveIdleClusterRequest]) -> list[AdaptiveIdleClusterRequest]:
        matched: list[AdaptiveIdleClusterRequest] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_adaptive_idle_cluster_requests(
    store: AdaptiveIdleClusterRequestStore,
    query: AdaptiveIdleClusterRequestQuery,
) -> list[AdaptiveIdleClusterRequest]:
    return query.apply(store.list())


class AdaptiveIdleClusterRequestStep(Protocol):
    """One step of the adaptive idle cluster request calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: AdaptiveIdleClusterRequest, value: float) -> float: ...


@dataclass
class CapAdaptiveIdleClusterRequestAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: AdaptiveIdleClusterRequest, value: float) -> float:
        return min(value, self.cap)


@dataclass
class OwnerTeamAdaptiveIdleClusterRequestAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by owner team"

    def adjust(self, item: AdaptiveIdleClusterRequest, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class TieredAdaptiveIdleClusterRequestAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: AdaptiveIdleClusterRequest, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class RoundingAdaptiveIdleClusterRequestAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: AdaptiveIdleClusterRequest, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class AdaptiveIdleClusterRequestWatermarkOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus watermark times {self.weight}"

    def adjust(self, item: AdaptiveIdleClusterRequest, value: float) -> float:
        return value + float(item.watermark) * self.weight


@dataclass
class PercentAdaptiveIdleClusterRequestAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: AdaptiveIdleClusterRequest, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class AdaptiveIdleClusterRequestEngine:
    """Runs the adaptive idle cluster request steps in order and keeps a trace of each."""

    steps: list[AdaptiveIdleClusterRequestStep]
    trace: list[str]
    floor: float
    ceiling: float

    def run(self, item: AdaptiveIdleClusterRequest) -> float:
        current = item.net_volume()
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

    def evaluate_all(self, items: list[AdaptiveIdleClusterRequest]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.run(item)
        return results


def default_adaptive_idle_cluster_request_engine() -> AdaptiveIdleClusterRequestEngine:
    return AdaptiveIdleClusterRequestEngine(
        steps=[CapAdaptiveIdleClusterRequestAdjuster(cap=37026.0), OwnerTeamAdaptiveIdleClusterRequestAdjuster(factors={"retail": 1.16}), TieredAdaptiveIdleClusterRequestAdjuster(bounds=[2501.0, 2974.0, 8868.0], rates=[1.16, 1.15, 1.02]), RoundingAdaptiveIdleClusterRequestAdjuster(step=1.0), AdaptiveIdleClusterRequestWatermarkOffsetAdjuster(weight=0.01), PercentAdaptiveIdleClusterRequestAdjuster(percent=15.7)],
        trace=[],
        floor=1.0,
        ceiling=75153.8,
    )


@dataclass
class AdaptiveIdleClusterRequestView:
    """How screens and exports show a adaptive idle cluster request."""

    code: str
    name: str
    owner_team: str
    updated_at_text: str
    accuracy_text: str
    watermark_text: str
    quantity: str
    bytes_scanned_text: str
    summary_text: str
    model_id: str
    status_label: str


def to_adaptive_idle_cluster_request_view(item: AdaptiveIdleClusterRequest) -> AdaptiveIdleClusterRequestView:
    return AdaptiveIdleClusterRequestView(
        code=truncate(item.code, 120),
        name=truncate(item.name, 64),
        owner_team=item.owner_team,
        updated_at_text=str(item.updated_at),
        accuracy_text=format(item.accuracy, ".2f"),
        watermark_text=str(item.watermark),
        quantity=str(item.quantity),
        bytes_scanned_text=str(item.bytes_scanned),
        summary_text=item.summary,
        model_id=item.model_id,
        status_label=f"{item.status}".upper(),
    )


def to_adaptive_idle_cluster_request_views(
    items: list[AdaptiveIdleClusterRequest],
) -> list[AdaptiveIdleClusterRequestView]:
    views: list[AdaptiveIdleClusterRequestView] = []
    for item in items:
        views.append(to_adaptive_idle_cluster_request_view(item))
    return views


def sum_adaptive_idle_cluster_request_view(view: AdaptiveIdleClusterRequestView) -> float:
    parsed_updated_at = int(view.updated_at_text)
    parsed_accuracy = float(view.accuracy_text)
    parsed_watermark = int(view.watermark_text)
    return float(parsed_updated_at) + parsed_accuracy + float(parsed_watermark)


@dataclass
class AdaptiveIdleClusterRequestReport:
    """Totals of adaptive idle cluster requests by owner team."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["owner team", "count", "total", "share"])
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


def build_adaptive_idle_cluster_request_report(
    title: str,
    items: list[AdaptiveIdleClusterRequest],
    clock: Clock,
) -> AdaptiveIdleClusterRequestReport:
    groups: dict[str, list[AdaptiveIdleClusterRequest]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[AdaptiveIdleClusterRequest] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.net_volume()), 2)
        counts[key] = len(members)
    return AdaptiveIdleClusterRequestReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class AdaptiveIdleClusterRequestService:
    """Moves adaptive idle cluster requests through their life cycle and keeps a journal of what it did."""

    store: AdaptiveIdleClusterRequestStore
    validator: AdaptiveIdleClusterRequestValidator
    clock: Clock
    journal: list[str]
    engine: AdaptiveIdleClusterRequestEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def advance(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"adaptive idle cluster request {code} not found")
        self.validator.require_valid(item)
        item.move_to(AdaptiveIdleClusterRequestStatus.WARMING)
        self.store.save(item)
        self._note(f"{code} is warming")

    def settle(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"adaptive idle cluster request {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(AdaptiveIdleClusterRequestStatus.STOPPED)
        self.store.save(item)
        self._note(f"{code} is stopped: {reason}")

    def estimate(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"adaptive idle cluster request {code} not found")
        result = self.engine.run(item)
        self._note(f"{code} evaluated at {result}")
        return result

    def review_stale(self, cutoff: int) -> int:
        changed = 0
        for item in self.store.list():
            if item.is_terminal():
                continue
            if item.updated_at > cutoff:
                continue
            problems = self.validator.validate(item)
            if len(problems) == 0:
                continue
            self._note(f"{item.code} needs attention: {', '.join(problems)}")
            changed += 1
        return changed


def new_adaptive_idle_cluster_request_service(
    store: AdaptiveIdleClusterRequestStore,
    clock: Clock,
) -> AdaptiveIdleClusterRequestService:
    return AdaptiveIdleClusterRequestService(
        store=store,
        validator=default_adaptive_idle_cluster_request_validator(),
        clock=clock,
        journal=[],
        engine=default_adaptive_idle_cluster_request_engine(),
    )


def adaptive_idle_cluster_request_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 89006.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 89006.0:
            break
        spent += amount
        accepted += 1
    return accepted


def classify_adaptive_idle_cluster_request(score: float) -> str:
    """Names the band a adaptive idle cluster request score falls in."""
    if score < 4.1:
        return "minimal"
    if score < 18.8:
        return "critical"
    if score < 74.8:
        return "elevated"
    if score < 85.7:
        return "watch"
    return "high"


def adaptive_idle_cluster_request_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 9)) * 2.24
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def normalize_adaptive_idle_cluster_request_code(code: str) -> str:
    """Puts a adaptive idle cluster request code in its canonical AICR- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("AICR-"):
        return clean
    return f"AICR-{clean.replace(' ', '-')}"

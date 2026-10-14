"""Certification slots: the record, its validation rules, stores, calculation, views, reports, workflow, policies, and
what it derives from other records.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.catalogops.steward.entry.steward_request import StewardRequest
from acme_data.domains.catalogops.steward.entry.steward_variance import steward_variance_weight
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take, unique_strings
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import percent, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class CertificationSlotStatus(StrEnum):
    """Where a certification slot is in its life cycle."""

    PLANNED = "planned"
    SCHEDULED = "scheduled"
    IN_PROGRESS = "in_progress"
    COMPLETED = "completed"
    CANCELLED = "cancelled"


@dataclass
class CertificationSlot:
    """A certification slot. Its code is unique within a tenant."""

    code: str
    label: str
    channel: str
    watermark: int
    discount: float
    expires_at: int
    status: CertificationSlotStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case CertificationSlotStatus.CANCELLED:
                return True
        return False

    def can_move_to(self, next_: CertificationSlotStatus) -> bool:
        match self.status:
            case CertificationSlotStatus.PLANNED:
                match next_:
                    case CertificationSlotStatus.SCHEDULED | CertificationSlotStatus.IN_PROGRESS:
                        return True
                return False
            case CertificationSlotStatus.SCHEDULED:
                match next_:
                    case CertificationSlotStatus.CANCELLED:
                        return True
                return False
            case CertificationSlotStatus.IN_PROGRESS:
                match next_:
                    case CertificationSlotStatus.COMPLETED | CertificationSlotStatus.CANCELLED:
                        return True
                return False
            case CertificationSlotStatus.COMPLETED:
                match next_:
                    case CertificationSlotStatus.CANCELLED:
                        return True
                return False
        return False

    def move_to(self, next_: CertificationSlotStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"certification slot {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.expires_at = int(time.time())

    def display_label(self) -> str:
        return f"{self.code}: {self.label}"

    def weighted_total(self) -> float:
        return round(float(self.watermark) - float(self.expires_at), 2)

    def copy(self) -> CertificationSlot:
        return CertificationSlot(
            code=self.code,
            label=self.label,
            channel=self.channel,
            watermark=self.watermark,
            discount=self.discount,
            expires_at=self.expires_at,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.channel)


def new_certification_slot(code: str, label: str) -> CertificationSlot:
    """Starts a certification slot in status planned."""
    return CertificationSlot(
        code=code,
        label=label,
        channel="",
        watermark=0,
        discount=0.0,
        expires_at=0,
        status=CertificationSlotStatus.PLANNED,
    )


class CertificationSlotRule(Protocol):
    """A rule a certification slot must pass. Check returns its problems, or none."""

    def check(self, item: CertificationSlot) -> list[str]: ...


@dataclass
class CertificationSlotAllowedLabelRule:
    allowed: list[str]

    def check(self, item: CertificationSlot) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.label) in self.allowed:
            return [f"label {item.label} is not allowed"]
        return []


@dataclass
class CertificationSlotRequiredCodeRule:
    message: str

    def check(self, item: CertificationSlot) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class CertificationSlotWatermarkRangeRule:
    min: int
    max: int

    def check(self, item: CertificationSlot) -> list[str]:
        value = item.watermark
        if value < self.min or value > self.max:
            return [f"watermark {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class CertificationSlotValidator:
    """Runs every rule of a certification slot."""

    rules: list[CertificationSlotRule]

    def validate(self, item: CertificationSlot) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: CertificationSlot) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[CertificationSlot]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_certification_slot_validator() -> CertificationSlotValidator:
    return CertificationSlotValidator(
        rules=[CertificationSlotAllowedLabelRule(allowed=["fallback", "regional"]), CertificationSlotRequiredCodeRule(message="certification slot needs a value"), CertificationSlotWatermarkRangeRule(min=16, max=86400)],
    )


class CertificationSlotStore(Protocol):
    """Keeps certification slots by code."""

    def find(self, code: str) -> CertificationSlot | None: ...

    def save(self, item: CertificationSlot) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[CertificationSlot]: ...


@dataclass
class MemoryCertificationSlotStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, CertificationSlot]
    order: list[str]

    def find(self, code: str) -> CertificationSlot | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: CertificationSlot) -> None:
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

    def list(self) -> list[CertificationSlot]:
        out: list[CertificationSlot] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_certification_slot_store() -> CertificationSlotStore:
    return MemoryCertificationSlotStore(items={}, order=[])


@dataclass
class CachedCertificationSlotStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryCertificationSlotStore
    entries: dict[str, CertificationSlot]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> CertificationSlot | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> CertificationSlot | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: CertificationSlot) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[CertificationSlot]:
        return self.inner.list()


def new_cached_certification_slot_store(
    inner: MemoryCertificationSlotStore,
    ttl: int,
    clock: Clock,
) -> CertificationSlotStore:
    return CachedCertificationSlotStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class CertificationSlotQuery:
    """Selects certification slots. Empty fields match all."""

    channel: str
    min_watermark: int
    statuses: list[str]
    limit: int

    def matches(self, item: CertificationSlot) -> bool:
        if self.channel != "" and normalize(item.channel) != normalize(self.channel):
            return False
        if item.watermark < self.min_watermark:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[CertificationSlot]) -> list[CertificationSlot]:
        matched: list[CertificationSlot] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_certification_slots(
    store: CertificationSlotStore,
    query: CertificationSlotQuery,
) -> list[CertificationSlot]:
    return query.apply(store.list())


class CertificationSlotFactor(Protocol):
    """One step of the certification slot calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: CertificationSlot, value: float) -> float: ...


@dataclass
class TieredCertificationSlotAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: CertificationSlot, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class MinimumCertificationSlotAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: CertificationSlot, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class RoundingCertificationSlotAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: CertificationSlot, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class FlaggedCertificationSlotAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: CertificationSlot, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class ChannelCertificationSlotAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by channel"

    def adjust(self, item: CertificationSlot, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class CertificationSlotEngine:
    """Runs the certification slot steps in order and keeps a trace of each."""

    steps: list[CertificationSlotFactor]
    trace: list[str]
    floor: float
    ceiling: float

    def price(self, item: CertificationSlot) -> float:
        current = item.weighted_total()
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

    def evaluate_all(self, items: list[CertificationSlot]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.price(item)
        return results


def default_certification_slot_engine(flags: Registry) -> CertificationSlotEngine:
    return CertificationSlotEngine(
        steps=[TieredCertificationSlotAdjuster(bounds=[1329.0, 1677.0], rates=[1.09, 1.19]), MinimumCertificationSlotAdjuster(minimum=16.2), RoundingCertificationSlotAdjuster(step=1.0), FlaggedCertificationSlotAdjuster(flags=flags, flag="certification-slot-default", percent=8.5), ChannelCertificationSlotAdjuster(factors={"retail": 0.84})],
        trace=[],
        floor=2.9,
        ceiling=21489.4,
    )


@dataclass
class CertificationSlotView:
    """How screens and exports show a certification slot."""

    code: str
    label: str
    channel: str
    watermark: str
    discount: str
    expires_at: str
    status_label: str


def to_certification_slot_view(item: CertificationSlot) -> CertificationSlotView:
    return CertificationSlotView(
        code=item.code,
        label=truncate(item.label, 80),
        channel=item.channel,
        watermark=str(item.watermark),
        discount=format(item.discount, ".2f"),
        expires_at=str(item.expires_at),
        status_label=f"{item.status}".upper(),
    )


def to_certification_slot_views(items: list[CertificationSlot]) -> list[CertificationSlotView]:
    views: list[CertificationSlotView] = []
    for item in items:
        views.append(to_certification_slot_view(item))
    return views


def sum_certification_slot_view(view: CertificationSlotView) -> float:
    parsed_watermark = int(view.watermark)
    parsed_discount = float(view.discount)
    parsed_expires_at = int(view.expires_at)
    return float(parsed_watermark) + parsed_discount + float(parsed_expires_at)


@dataclass
class CertificationSlotReport:
    """Totals of certification slots by channel."""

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


def build_certification_slot_report(
    title: str,
    items: list[CertificationSlot],
    clock: Clock,
) -> CertificationSlotReport:
    groups: dict[str, list[CertificationSlot]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[CertificationSlot] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.weighted_total()), 2)
        counts[key] = len(members)
    return CertificationSlotReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class CertificationSlotCoordinator:
    """Moves certification slots through their life cycle and keeps a journal of what it did."""

    store: CertificationSlotStore
    validator: CertificationSlotValidator
    clock: Clock
    journal: list[str]
    engine: CertificationSlotEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def start(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"certification slot {code} not found")
        self.validator.require_valid(item)
        item.move_to(CertificationSlotStatus.SCHEDULED)
        self.store.save(item)
        self._note(f"{code} is scheduled")

    def complete(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"certification slot {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(CertificationSlotStatus.CANCELLED)
        self.store.save(item)
        self._note(f"{code} is cancelled: {reason}")

    def estimate(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"certification slot {code} not found")
        result = self.engine.price(item)
        self._note(f"{code} evaluated at {result}")
        return result

    def scan(self, cutoff: int) -> int:
        changed = 0
        for item in self.store.list():
            if item.is_terminal():
                continue
            if item.expires_at > cutoff:
                continue
            problems = self.validator.validate(item)
            if len(problems) == 0:
                continue
            self._note(f"{item.code} needs attention: {', '.join(problems)}")
            changed += 1
        return changed


def new_certification_slot_coordinator(
    store: CertificationSlotStore,
    clock: Clock,
    flags: Registry,
) -> CertificationSlotCoordinator:
    return CertificationSlotCoordinator(
        store=store,
        validator=default_certification_slot_validator(),
        clock=clock,
        journal=[],
        engine=default_certification_slot_engine(flags),
    )


def classify_certification_slot(score: float) -> str:
    """Names the band a certification slot score falls in."""
    if score < 9.8:
        return "watch"
    if score < 11.9:
        return "ok"
    if score < 49.9:
        return "medium"
    if score < 95.6:
        return "elevated"
    return "critical"


def probe_certification_slot() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("certification-slot")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 5)
    except ValueError:
        return -1
    calls += used
    return calls


def merge_certification_slot_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def summarize_steward_requests_for_slot(items: list[StewardRequest]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.effective_value()
    return totals


def derive_certification_slots_from_request(items: list[StewardRequest]) -> list[CertificationSlot]:
    out: list[CertificationSlot] = []
    for item in items:
        derived = new_certification_slot(item.code + "-plan", item.display_label())
        out.append(derived)
    return out


def rank_certification_slot(item: CertificationSlot) -> float:
    return steward_variance_weight(5, True)

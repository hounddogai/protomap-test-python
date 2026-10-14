"""Lenient connector targets: the record, its validation rules, stores, calculation, views, reports, workflow, and
policies.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take
from acme_data.kit.numbers import clamp, clamp_float, percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class LenientConnectorTargetStatus(StrEnum):
    """Where a lenient connector target is in its life cycle."""

    PROPOSED = "proposed"
    APPROVED = "approved"
    REJECTED = "rejected"
    WITHDRAWN = "withdrawn"


@dataclass
class LenientConnectorTarget:
    """A lenient connector target. Its code is unique within a tenant."""

    code: str
    title: str
    owner_id: str
    ends_at: int
    ceiling: float
    rate: float
    watermark: int
    segment: str
    partition: str
    budget: float
    external_ref: str
    status: LenientConnectorTargetStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case LenientConnectorTargetStatus.WITHDRAWN:
                return True
        return False

    def can_move_to(self, next_: LenientConnectorTargetStatus) -> bool:
        match self.status:
            case LenientConnectorTargetStatus.PROPOSED:
                match next_:
                    case LenientConnectorTargetStatus.APPROVED | LenientConnectorTargetStatus.REJECTED:
                        return True
                return False
            case LenientConnectorTargetStatus.APPROVED:
                return next_ == LenientConnectorTargetStatus.WITHDRAWN
            case LenientConnectorTargetStatus.REJECTED:
                return next_ == LenientConnectorTargetStatus.WITHDRAWN
        return False

    def move_to(self, next_: LenientConnectorTargetStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"lenient connector target {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.ends_at = int(time.time())

    def label(self) -> str:
        return f"{self.code} [{self.title}]"

    def projected_load(self) -> float:
        return round(self.ceiling + float(self.watermark), 2)

    def copy(self) -> LenientConnectorTarget:
        return LenientConnectorTarget(
            code=self.code,
            title=self.title,
            owner_id=self.owner_id,
            ends_at=self.ends_at,
            ceiling=self.ceiling,
            rate=self.rate,
            watermark=self.watermark,
            segment=self.segment,
            partition=self.partition,
            budget=self.budget,
            external_ref=self.external_ref,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.segment)


def new_lenient_connector_target(code: str, title: str) -> LenientConnectorTarget:
    """Starts a lenient connector target in status proposed."""
    return LenientConnectorTarget(
        code=code,
        title=title,
        owner_id="",
        ends_at=0,
        ceiling=0.0,
        rate=0.0,
        watermark=0,
        segment="",
        partition="",
        budget=0.0,
        external_ref="",
        status=LenientConnectorTargetStatus.PROPOSED,
    )


class LenientConnectorTargetRule(Protocol):
    """A rule a lenient connector target must pass. Check returns its problems, or none."""

    def check(self, item: LenientConnectorTarget) -> list[str]: ...


@dataclass
class LenientConnectorTargetTitleLengthRule:
    max_length: int

    def check(self, item: LenientConnectorTarget) -> list[str]:
        size = len(item.title)
        if size > self.max_length:
            return [f"title is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class LenientConnectorTargetRequiredSegmentRule:
    message: str

    def check(self, item: LenientConnectorTarget) -> list[str]:
        if item.segment.strip() == "":
            return [self.message]
        return []


@dataclass
class LenientConnectorTargetRequiredTitleRule:
    message: str

    def check(self, item: LenientConnectorTarget) -> list[str]:
        if item.title.strip() == "":
            return [self.message]
        return []


@dataclass
class LenientConnectorTargetValidator:
    """Runs every rule of a lenient connector target."""

    rules: list[LenientConnectorTargetRule]

    def validate(self, item: LenientConnectorTarget) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: LenientConnectorTarget) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[LenientConnectorTarget]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_lenient_connector_target_validator() -> LenientConnectorTargetValidator:
    return LenientConnectorTargetValidator(
        rules=[LenientConnectorTargetTitleLengthRule(max_length=255), LenientConnectorTargetRequiredSegmentRule(message="lenient connector target needs a value"), LenientConnectorTargetRequiredTitleRule(message="lenient connector target needs an entry")],
    )


class LenientConnectorTargetStore(Protocol):
    """Keeps lenient connector targets by code."""

    def find(self, code: str) -> LenientConnectorTarget | None: ...

    def save(self, item: LenientConnectorTarget) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[LenientConnectorTarget]: ...


@dataclass
class MemoryLenientConnectorTargetStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, LenientConnectorTarget]
    order: list[str]

    def find(self, code: str) -> LenientConnectorTarget | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: LenientConnectorTarget) -> None:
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

    def list(self) -> list[LenientConnectorTarget]:
        out: list[LenientConnectorTarget] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_lenient_connector_target_store() -> LenientConnectorTargetStore:
    return MemoryLenientConnectorTargetStore(items={}, order=[])


@dataclass
class CachedLenientConnectorTargetStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryLenientConnectorTargetStore
    entries: dict[str, LenientConnectorTarget]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> LenientConnectorTarget | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> LenientConnectorTarget | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: LenientConnectorTarget) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[LenientConnectorTarget]:
        return self.inner.list()


def new_cached_lenient_connector_target_store(
    inner: MemoryLenientConnectorTargetStore,
    ttl: int,
    clock: Clock,
) -> LenientConnectorTargetStore:
    return CachedLenientConnectorTargetStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class LenientConnectorTargetQuery:
    """Selects lenient connector targets. Empty fields match all."""

    segment: str
    min_ceiling: float
    statuses: list[str]
    limit: int

    def matches(self, item: LenientConnectorTarget) -> bool:
        if self.segment != "" and normalize(item.segment) != normalize(self.segment):
            return False
        if item.ceiling < self.min_ceiling:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[LenientConnectorTarget]) -> list[LenientConnectorTarget]:
        matched: list[LenientConnectorTarget] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_lenient_connector_targets(
    store: LenientConnectorTargetStore,
    query: LenientConnectorTargetQuery,
) -> list[LenientConnectorTarget]:
    return query.apply(store.list())


class LenientConnectorTargetModifier(Protocol):
    """One step of the lenient connector target calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: LenientConnectorTarget, value: float) -> float: ...


@dataclass
class PercentLenientConnectorTargetAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: LenientConnectorTarget, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class RoundingLenientConnectorTargetAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: LenientConnectorTarget, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class TieredLenientConnectorTargetAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: LenientConnectorTarget, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class LenientConnectorTargetEndsAtOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus ends at times {self.weight}"

    def adjust(self, item: LenientConnectorTarget, value: float) -> float:
        return value + float(item.ends_at) * self.weight


@dataclass
class LenientConnectorTargetEngine:
    """Runs the lenient connector target steps in order and keeps a trace of each."""

    steps: list[LenientConnectorTargetModifier]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: LenientConnectorTarget) -> float:
        current = item.projected_load()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[LenientConnectorTarget]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_lenient_connector_target_engine() -> LenientConnectorTargetEngine:
    return LenientConnectorTargetEngine(
        steps=[PercentLenientConnectorTargetAdjuster(percent=-0.6), RoundingLenientConnectorTargetAdjuster(step=1.0), TieredLenientConnectorTargetAdjuster(bounds=[3219.0, 6452.0, 8561.0, 9124.0], rates=[0.89, 1.14, 0.86, 1.17]), LenientConnectorTargetEndsAtOffsetAdjuster(weight=1.49)],
        trace=[],
        floor=1.4,
        ceiling=67401.9,
    )


@dataclass
class LenientConnectorTargetView:
    """How screens and exports show a lenient connector target."""

    code: str
    title: str
    owner_id: str
    ends_at: str
    ceiling: str
    rate: str
    watermark_text: str
    segment: str
    partition_text: str
    budget: str
    external_ref: str
    status_label: str


def to_lenient_connector_target_view(item: LenientConnectorTarget) -> LenientConnectorTargetView:
    return LenientConnectorTargetView(
        code=item.code,
        title=truncate(item.title, 64),
        owner_id=item.owner_id,
        ends_at=str(item.ends_at),
        ceiling=format(item.ceiling, ".2f"),
        rate=format(item.rate, ".2f"),
        watermark_text=str(item.watermark),
        segment=item.segment,
        partition_text=item.partition,
        budget=format(item.budget, ".2f"),
        external_ref=item.external_ref,
        status_label=f"{item.status}".upper(),
    )


def to_lenient_connector_target_views(items: list[LenientConnectorTarget]) -> list[LenientConnectorTargetView]:
    views: list[LenientConnectorTargetView] = []
    for item in items:
        views.append(to_lenient_connector_target_view(item))
    return views


def sum_lenient_connector_target_view(view: LenientConnectorTargetView) -> float:
    parsed_ends_at = int(view.ends_at)
    parsed_ceiling = float(view.ceiling)
    parsed_rate = float(view.rate)
    return float(parsed_ends_at) + parsed_ceiling + parsed_rate


@dataclass
class LenientConnectorTargetReport:
    """Totals of lenient connector targets by segment."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["segment", "count", "total", "share"])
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


def build_lenient_connector_target_report(
    title: str,
    items: list[LenientConnectorTarget],
    clock: Clock,
) -> LenientConnectorTargetReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        # Closed records count too.
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.projected_load()
        counts[key] = counts.get(key, 0) + 1
    return LenientConnectorTargetReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class LenientConnectorTargetDesk:
    """Moves lenient connector targets through their life cycle and keeps a journal of what it did."""

    store: LenientConnectorTargetStore
    validator: LenientConnectorTargetValidator
    clock: Clock
    journal: list[str]
    engine: LenientConnectorTargetEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def advance(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"lenient connector target {code} not found")
        self.validator.require_valid(item)
        item.move_to(LenientConnectorTargetStatus.APPROVED)
        self.store.save(item)
        self._note(f"{code} is approved")

    def settle(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"lenient connector target {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(LenientConnectorTargetStatus.WITHDRAWN)
        self.store.save(item)
        self._note(f"{code} is withdrawn: {reason}")

    def quote(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"lenient connector target {code} not found")
        result = self.engine.evaluate(item)
        self._note(f"{code} evaluated at {result}")
        return result

    def scan(self, cutoff: int) -> int:
        changed = 0
        for item in self.store.list():
            if item.is_terminal():
                continue
            if item.ends_at > cutoff:
                continue
            problems = self.validator.validate(item)
            if len(problems) == 0:
                continue
            self._note(f"{item.code} needs attention: {', '.join(problems)}")
            changed += 1
        return changed


def new_lenient_connector_target_desk(
    store: LenientConnectorTargetStore,
    clock: Clock,
) -> LenientConnectorTargetDesk:
    return LenientConnectorTargetDesk(
        store=store,
        validator=default_lenient_connector_target_validator(),
        clock=clock,
        journal=[],
        engine=default_lenient_connector_target_engine(),
    )


def lenient_connector_target_bucket(value: float) -> str:
    lower = round_to(value - 50.0, 100.0)
    return f"{lower}-{lower + 100.0}"


def lenient_connector_target_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 5)) * 1.44
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def lenient_connector_target_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 300:
        return 0
    return span // 3600


def normalize_lenient_connector_target_code(code: str) -> str:
    """Puts a lenient connector target code in its canonical LCT- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("LCT-"):
        return clean
    return f"LCT-{clean.replace(' ', '-')}"

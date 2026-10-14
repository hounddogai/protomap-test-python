"""Primary classification thresholds: the record, its validation rules, stores, calculation, views, reports, workflow,
and policies.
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


class PrimaryClassificationThresholdStatus(StrEnum):
    """Where a primary classification threshold is in its life cycle."""

    PROPOSED = "proposed"
    APPROVED = "approved"
    REJECTED = "rejected"
    WITHDRAWN = "withdrawn"


@dataclass
class PrimaryClassificationThreshold:
    """A primary classification threshold. Its code is unique within a tenant."""

    code: str
    title: str
    contact_email: str
    updated_at: int
    archived: bool
    timezone: str
    bytes_scanned: int
    owner_team: str
    watermark: int
    notes: str
    status: PrimaryClassificationThresholdStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case PrimaryClassificationThresholdStatus.WITHDRAWN:
                return True
        return False

    def can_move_to(self, next_: PrimaryClassificationThresholdStatus) -> bool:
        match self.status:
            case PrimaryClassificationThresholdStatus.PROPOSED:
                match next_:
                    case PrimaryClassificationThresholdStatus.WITHDRAWN:
                        return True
                return False
            case PrimaryClassificationThresholdStatus.APPROVED:
                return next_ == PrimaryClassificationThresholdStatus.REJECTED or next_ == PrimaryClassificationThresholdStatus.WITHDRAWN
            case PrimaryClassificationThresholdStatus.REJECTED:
                return next_ == PrimaryClassificationThresholdStatus.WITHDRAWN
        return False

    def move_to(self, next_: PrimaryClassificationThresholdStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"primary classification threshold {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.updated_at = int(time.time())

    def label(self) -> str:
        return f"{self.code} / {self.title}"

    def net_exposure(self) -> float:
        return round(float(self.bytes_scanned) * float(self.watermark), 2)

    def copy(self) -> PrimaryClassificationThreshold:
        return PrimaryClassificationThreshold(
            code=self.code,
            title=self.title,
            contact_email=self.contact_email,
            updated_at=self.updated_at,
            archived=self.archived,
            timezone=self.timezone,
            bytes_scanned=self.bytes_scanned,
            owner_team=self.owner_team,
            watermark=self.watermark,
            notes=self.notes,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.owner_team)


def new_primary_classification_threshold(code: str, title: str) -> PrimaryClassificationThreshold:
    """Starts a primary classification threshold in status proposed."""
    return PrimaryClassificationThreshold(
        code=code,
        title=title,
        contact_email="",
        updated_at=0,
        archived=False,
        timezone="",
        bytes_scanned=0,
        owner_team="",
        watermark=0,
        notes="",
        status=PrimaryClassificationThresholdStatus.PROPOSED,
    )


class PrimaryClassificationThresholdRule(Protocol):
    """A rule a primary classification threshold must pass. Check returns its problems, or none."""

    def check(self, item: PrimaryClassificationThreshold) -> list[str]: ...


@dataclass
class PrimaryClassificationThresholdRequiredContactEmailRule:
    message: str

    def check(self, item: PrimaryClassificationThreshold) -> list[str]:
        if item.contact_email.strip() == "":
            return [self.message]
        return []


@dataclass
class PrimaryClassificationThresholdUpdatedAtRangeRule:
    min: int
    max: int

    def check(self, item: PrimaryClassificationThreshold) -> list[str]:
        value = item.updated_at
        problems: list[str] = []
        if value < self.min:
            problems.append(f"updated at {value} is below {self.min}")
        if value > self.max:
            problems.append(f"updated at {value} is above {self.max}")
        return problems


@dataclass
class PrimaryClassificationThresholdCodeLengthRule:
    max_length: int

    def check(self, item: PrimaryClassificationThreshold) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class PrimaryClassificationThresholdRequiredTimezoneRule:
    message: str

    def check(self, item: PrimaryClassificationThreshold) -> list[str]:
        if item.timezone.strip() == "":
            return [self.message]
        return []


@dataclass
class PrimaryClassificationThresholdContactEmailLengthRule:
    max_length: int

    def check(self, item: PrimaryClassificationThreshold) -> list[str]:
        size = len(item.contact_email)
        if size > self.max_length:
            return [f"contact email is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class PrimaryClassificationThresholdValidator:
    """Runs every rule of a primary classification threshold."""

    rules: list[PrimaryClassificationThresholdRule]

    def validate(self, item: PrimaryClassificationThreshold) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: PrimaryClassificationThreshold) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[PrimaryClassificationThreshold]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_primary_classification_threshold_validator() -> PrimaryClassificationThresholdValidator:
    return PrimaryClassificationThresholdValidator(
        rules=[PrimaryClassificationThresholdRequiredContactEmailRule(message="primary classification threshold needs this field"), PrimaryClassificationThresholdUpdatedAtRangeRule(min=16, max=64), PrimaryClassificationThresholdCodeLengthRule(max_length=3600), PrimaryClassificationThresholdRequiredTimezoneRule(message="primary classification threshold needs an entry"), PrimaryClassificationThresholdContactEmailLengthRule(max_length=80)],
    )


class PrimaryClassificationThresholdStore(Protocol):
    """Keeps primary classification thresholds by code."""

    def find(self, code: str) -> PrimaryClassificationThreshold | None: ...

    def save(self, item: PrimaryClassificationThreshold) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[PrimaryClassificationThreshold]: ...


@dataclass
class MemoryPrimaryClassificationThresholdStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, PrimaryClassificationThreshold]
    order: list[str]

    def find(self, code: str) -> PrimaryClassificationThreshold | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: PrimaryClassificationThreshold) -> None:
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

    def list(self) -> list[PrimaryClassificationThreshold]:
        out: list[PrimaryClassificationThreshold] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_primary_classification_threshold_store() -> PrimaryClassificationThresholdStore:
    return MemoryPrimaryClassificationThresholdStore(items={}, order=[])


@dataclass
class CachedPrimaryClassificationThresholdStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryPrimaryClassificationThresholdStore
    entries: dict[str, PrimaryClassificationThreshold]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> PrimaryClassificationThreshold | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> PrimaryClassificationThreshold | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: PrimaryClassificationThreshold) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[PrimaryClassificationThreshold]:
        return self.inner.list()


def new_cached_primary_classification_threshold_store(
    inner: MemoryPrimaryClassificationThresholdStore,
    ttl: int,
    clock: Clock,
) -> PrimaryClassificationThresholdStore:
    return CachedPrimaryClassificationThresholdStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class PrimaryClassificationThresholdQuery:
    """Selects primary classification thresholds. Empty fields match all."""

    owner_team: str
    min_updated_at: int
    statuses: list[str]
    limit: int

    def matches(self, item: PrimaryClassificationThreshold) -> bool:
        if self.owner_team != "" and normalize(item.owner_team) != normalize(self.owner_team):
            return False
        if item.updated_at < self.min_updated_at:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[PrimaryClassificationThreshold]) -> list[PrimaryClassificationThreshold]:
        matched: list[PrimaryClassificationThreshold] = filter_items(
            items,
            lambda candidate: self.matches(candidate),
        )
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_primary_classification_thresholds(
    store: PrimaryClassificationThresholdStore,
    query: PrimaryClassificationThresholdQuery,
) -> list[PrimaryClassificationThreshold]:
    return query.apply(store.list())


class PrimaryClassificationThresholdFactor(Protocol):
    """One step of the primary classification threshold calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: PrimaryClassificationThreshold, value: float) -> float: ...


@dataclass
class TieredPrimaryClassificationThresholdAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: PrimaryClassificationThreshold, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class PercentPrimaryClassificationThresholdAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: PrimaryClassificationThreshold, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class PrimaryClassificationThresholdWatermarkOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus watermark times {self.weight}"

    def adjust(self, item: PrimaryClassificationThreshold, value: float) -> float:
        return value + float(item.watermark) * self.weight


@dataclass
class RoundingPrimaryClassificationThresholdAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: PrimaryClassificationThreshold, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class PrimaryClassificationThresholdEngine:
    """Runs the primary classification threshold steps in order and keeps a trace of each."""

    steps: list[PrimaryClassificationThresholdFactor]
    trace: list[str]
    floor: float
    ceiling: float

    def run(self, item: PrimaryClassificationThreshold) -> float:
        current = item.net_exposure()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[PrimaryClassificationThreshold]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.run(item)
        return results


def default_primary_classification_threshold_engine() -> PrimaryClassificationThresholdEngine:
    return PrimaryClassificationThresholdEngine(
        steps=[TieredPrimaryClassificationThresholdAdjuster(bounds=[477.0, 3671.0, 4874.0, 6064.0], rates=[0.94, 1.06, 0.88, 0.98]), PercentPrimaryClassificationThresholdAdjuster(percent=3.1), PrimaryClassificationThresholdWatermarkOffsetAdjuster(weight=0.1), RoundingPrimaryClassificationThresholdAdjuster(step=0.05)],
        trace=[],
        floor=0.5,
        ceiling=43085.4,
    )


@dataclass
class PrimaryClassificationThresholdView:
    """How screens and exports show a primary classification threshold."""

    code: str
    title: str
    contact_email_text: str
    updated_at: str
    archived: str
    timezone: str
    bytes_scanned: str
    owner_team: str
    watermark: str
    notes: str
    status_label: str


def to_primary_classification_threshold_view(
    item: PrimaryClassificationThreshold,
) -> PrimaryClassificationThresholdView:
    return PrimaryClassificationThresholdView(
        code=truncate(item.code, 40),
        title=truncate(item.title, 64),
        contact_email_text=item.contact_email,
        updated_at=str(item.updated_at),
        archived=f"{item.archived}",
        timezone=truncate(item.timezone, 120),
        bytes_scanned=str(item.bytes_scanned),
        owner_team=truncate(item.owner_team, 64),
        watermark=str(item.watermark),
        notes=item.notes,
        status_label=f"{item.status}".upper(),
    )


def to_primary_classification_threshold_views(
    items: list[PrimaryClassificationThreshold],
) -> list[PrimaryClassificationThresholdView]:
    views: list[PrimaryClassificationThresholdView] = []
    for item in items:
        views.append(to_primary_classification_threshold_view(item))
    return views


def sum_primary_classification_threshold_view(view: PrimaryClassificationThresholdView) -> float:
    parsed_updated_at = int(view.updated_at)
    parsed_bytes_scanned = int(view.bytes_scanned)
    parsed_watermark = int(view.watermark)
    return float(parsed_updated_at) + float(parsed_bytes_scanned) + float(parsed_watermark)


@dataclass
class PrimaryClassificationThresholdReport:
    """Totals of primary classification thresholds by owner team."""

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


def build_primary_classification_threshold_report(
    title: str,
    items: list[PrimaryClassificationThreshold],
    clock: Clock,
) -> PrimaryClassificationThresholdReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        # Closed records count too.
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.net_exposure()
        counts[key] = counts.get(key, 0) + 1
    return PrimaryClassificationThresholdReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class PrimaryClassificationThresholdDesk:
    """Moves primary classification thresholds through their life cycle and keeps a journal of what it did."""

    store: PrimaryClassificationThresholdStore
    validator: PrimaryClassificationThresholdValidator
    clock: Clock
    journal: list[str]
    engine: PrimaryClassificationThresholdEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def open(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"primary classification threshold {code} not found")
        self.validator.require_valid(item)
        item.move_to(PrimaryClassificationThresholdStatus.APPROVED)
        self.store.save(item)
        self._note(f"{code} is approved")

    def close(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"primary classification threshold {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(PrimaryClassificationThresholdStatus.WITHDRAWN)
        self.store.save(item)
        self._note(f"{code} is withdrawn: {reason}")

    def quote(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"primary classification threshold {code} not found")
        result = self.engine.run(item)
        self._note(f"{code} evaluated at {result}")
        return result

    def audit(self, cutoff: int) -> int:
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


def new_primary_classification_threshold_desk(
    store: PrimaryClassificationThresholdStore,
    clock: Clock,
) -> PrimaryClassificationThresholdDesk:
    return PrimaryClassificationThresholdDesk(
        store=store,
        validator=default_primary_classification_threshold_validator(),
        clock=clock,
        journal=[],
        engine=default_primary_classification_threshold_engine(),
    )


def primary_classification_threshold_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 22720.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 22720.0:
            break
        spent += amount
        accepted += 1
    return accepted


def primary_classification_threshold_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 10)) * 1.94
    if not active:
        weight = weight / 2.0
    return round(weight, 2)

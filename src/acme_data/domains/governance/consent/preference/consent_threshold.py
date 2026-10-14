"""Consent thresholds: the record, its validation rules, stores, calculation, views, reports, workflow, and policies.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp, percent, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class ConsentThresholdStatus(StrEnum):
    """Where a consent threshold is in its life cycle."""

    PLANNED = "planned"
    SCHEDULED = "scheduled"
    IN_PROGRESS = "in_progress"
    COMPLETED = "completed"
    CANCELLED = "cancelled"


@dataclass
class ConsentThreshold:
    """A consent threshold. Its code is unique within a tenant."""

    code: str
    name: str
    ratio: float
    bytes_scanned: int
    tags: list[str]
    visible: bool
    status: ConsentThresholdStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ConsentThresholdStatus.CANCELLED:
                return True
        return False

    def can_move_to(self, next_: ConsentThresholdStatus) -> bool:
        match self.status:
            case ConsentThresholdStatus.PLANNED:
                match next_:
                    case ConsentThresholdStatus.CANCELLED:
                        return True
                return False
            case ConsentThresholdStatus.SCHEDULED:
                match next_:
                    case ConsentThresholdStatus.IN_PROGRESS | ConsentThresholdStatus.CANCELLED:
                        return True
                return False
            case ConsentThresholdStatus.IN_PROGRESS:
                match next_:
                    case ConsentThresholdStatus.COMPLETED | ConsentThresholdStatus.CANCELLED:
                        return True
                return False
            case ConsentThresholdStatus.COMPLETED:
                match next_:
                    case ConsentThresholdStatus.CANCELLED:
                        return True
                return False
        return False

    def move_to(self, next_: ConsentThresholdStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"consent threshold {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code}: {self.name}"

    def has_tag(self, tag: str) -> bool:
        for candidate in self.tags:
            if normalize(candidate) == normalize(tag):
                return True
        return False

    def net_load(self) -> float:
        return round(float(self.bytes_scanned) + self.ratio, 2)

    def copy(self) -> ConsentThreshold:
        return ConsentThreshold(
            code=self.code,
            name=self.name,
            ratio=self.ratio,
            bytes_scanned=self.bytes_scanned,
            tags=self.tags,
            visible=self.visible,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.name)


def new_consent_threshold(code: str, name: str) -> ConsentThreshold:
    """Starts a consent threshold in status planned."""
    return ConsentThreshold(
        code=code,
        name=name,
        ratio=0.0,
        bytes_scanned=0,
        tags=[],
        visible=False,
        status=ConsentThresholdStatus.PLANNED,
    )


class ConsentThresholdRule(Protocol):
    """A rule a consent threshold must pass. Check returns its problems, or none."""

    def check(self, item: ConsentThreshold) -> list[str]: ...


@dataclass
class ConsentThresholdNameLengthRule:
    max_length: int

    def check(self, item: ConsentThreshold) -> list[str]:
        size = len(item.name)
        if size > self.max_length:
            return [f"name is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ConsentThresholdVisibleGuardRule:
    limit: float

    def check(self, item: ConsentThreshold) -> list[str]:
        if item.visible and item.ratio > self.limit:
            return [f"ratio {item.ratio} exceeds {self.limit} while visible"]
        return []


@dataclass
class ConsentThresholdRequiredNameRule:
    message: str

    def check(self, item: ConsentThreshold) -> list[str]:
        if item.name.strip() == "":
            return [self.message]
        return []


@dataclass
class ConsentThresholdValidator:
    """Runs every rule of a consent threshold."""

    rules: list[ConsentThresholdRule]

    def validate(self, item: ConsentThreshold) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: ConsentThreshold) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[ConsentThreshold]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_consent_threshold_validator() -> ConsentThresholdValidator:
    return ConsentThresholdValidator(
        rules=[ConsentThresholdNameLengthRule(max_length=3600), ConsentThresholdVisibleGuardRule(limit=5.7), ConsentThresholdRequiredNameRule(message="consent threshold needs a value")],
    )


class ConsentThresholdStore(Protocol):
    """Keeps consent thresholds by code."""

    def find(self, code: str) -> ConsentThreshold | None: ...

    def save(self, item: ConsentThreshold) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[ConsentThreshold]: ...


@dataclass
class MemoryConsentThresholdStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, ConsentThreshold]
    order: list[str]

    def find(self, code: str) -> ConsentThreshold | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: ConsentThreshold) -> None:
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

    def list(self) -> list[ConsentThreshold]:
        out: list[ConsentThreshold] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_consent_threshold_store() -> ConsentThresholdStore:
    return MemoryConsentThresholdStore(items={}, order=[])


@dataclass
class CachedConsentThresholdStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryConsentThresholdStore
    entries: dict[str, ConsentThreshold]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> ConsentThreshold | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> ConsentThreshold | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: ConsentThreshold) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[ConsentThreshold]:
        return self.inner.list()


def new_cached_consent_threshold_store(
    inner: MemoryConsentThresholdStore,
    ttl: int,
    clock: Clock,
) -> ConsentThresholdStore:
    return CachedConsentThresholdStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class ConsentThresholdQuery:
    """Selects consent thresholds. Empty fields match all."""

    name: str
    min_bytes_scanned: int
    statuses: list[str]
    limit: int

    def matches(self, item: ConsentThreshold) -> bool:
        if self.name != "" and normalize(item.name) != normalize(self.name):
            return False
        if item.bytes_scanned < self.min_bytes_scanned:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[ConsentThreshold]) -> list[ConsentThreshold]:
        matched: list[ConsentThreshold] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_consent_thresholds(store: ConsentThresholdStore, query: ConsentThresholdQuery) -> list[ConsentThreshold]:
    return query.apply(store.list())


class ConsentThresholdFactor(Protocol):
    """One step of the consent threshold calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: ConsentThreshold, value: float) -> float: ...


@dataclass
class MinimumConsentThresholdAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: ConsentThreshold, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class TieredConsentThresholdAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: ConsentThreshold, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class RoundingConsentThresholdAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: ConsentThreshold, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class FlaggedConsentThresholdAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: ConsentThreshold, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class ConsentThresholdBytesScannedOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus bytes scanned times {self.weight}"

    def adjust(self, item: ConsentThreshold, value: float) -> float:
        return value + float(item.bytes_scanned) * self.weight


@dataclass
class NameConsentThresholdAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by name"

    def adjust(self, item: ConsentThreshold, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class ConsentThresholdEngine:
    """Runs the consent threshold steps in order and keeps a trace of each."""

    steps: list[ConsentThresholdFactor]
    trace: list[str]
    floor: float
    ceiling: float

    def price(self, item: ConsentThreshold) -> float:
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

    def evaluate_all(self, items: list[ConsentThreshold]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.price(item)
        return results


def default_consent_threshold_engine(flags: Registry) -> ConsentThresholdEngine:
    return ConsentThresholdEngine(
        steps=[MinimumConsentThresholdAdjuster(minimum=49.2), TieredConsentThresholdAdjuster(bounds=[3154.0, 4756.0, 7287.0], rates=[0.95, 1.09, 0.97]), RoundingConsentThresholdAdjuster(step=5.0), FlaggedConsentThresholdAdjuster(flags=flags, flag="consent-threshold-pending", percent=-1.5), ConsentThresholdBytesScannedOffsetAdjuster(weight=1.13), NameConsentThresholdAdjuster(factors={"east": 1.02, "south": 1.38, "west": 0.82})],
        trace=[],
        floor=4.7,
        ceiling=41391.0,
    )


@dataclass
class ConsentThresholdView:
    """How screens and exports show a consent threshold."""

    code: str
    name_text: str
    ratio: str
    bytes_scanned_text: str
    visible: str
    status_label: str


def to_consent_threshold_view(item: ConsentThreshold) -> ConsentThresholdView:
    return ConsentThresholdView(
        code=item.code,
        name_text=item.name,
        ratio=format(item.ratio, ".2f"),
        bytes_scanned_text=str(item.bytes_scanned),
        visible=f"{item.visible}",
        status_label=f"{item.status}".upper(),
    )


def to_consent_threshold_views(items: list[ConsentThreshold]) -> list[ConsentThresholdView]:
    views: list[ConsentThresholdView] = []
    for item in items:
        views.append(to_consent_threshold_view(item))
    return views


def sum_consent_threshold_view(view: ConsentThresholdView) -> float:
    parsed_ratio = float(view.ratio)
    parsed_bytes_scanned = int(view.bytes_scanned_text)
    return parsed_ratio + float(parsed_bytes_scanned)


@dataclass
class ConsentThresholdReport:
    """Totals of consent thresholds by name."""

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


def build_consent_threshold_report(
    title: str,
    items: list[ConsentThreshold],
    clock: Clock,
) -> ConsentThresholdReport:
    groups: dict[str, list[ConsentThreshold]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[ConsentThreshold] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.net_load()), 2)
        counts[key] = len(members)
    return ConsentThresholdReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class ConsentThresholdService:
    """Moves consent thresholds through their life cycle and keeps a journal of what it did."""

    store: ConsentThresholdStore
    validator: ConsentThresholdValidator
    clock: Clock
    journal: list[str]
    engine: ConsentThresholdEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def advance(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"consent threshold {code} not found")
        self.validator.require_valid(item)
        item.move_to(ConsentThresholdStatus.SCHEDULED)
        self.store.save(item)
        self._note(f"{code} is scheduled")

    def retire(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"consent threshold {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(ConsentThresholdStatus.CANCELLED)
        self.store.save(item)
        self._note(f"{code} is cancelled: {reason}")

    def estimate(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"consent threshold {code} not found")
        result = self.engine.price(item)
        self._note(f"{code} evaluated at {result}")
        return result

    def sweep(self, cutoff: int) -> int:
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


def new_consent_threshold_service(
    store: ConsentThresholdStore,
    clock: Clock,
    flags: Registry,
) -> ConsentThresholdService:
    return ConsentThresholdService(
        store=store,
        validator=default_consent_threshold_validator(),
        clock=clock,
        journal=[],
        engine=default_consent_threshold_engine(flags),
    )


def consent_threshold_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    # No grace period.
    return span // 86400


def probe_consent_threshold() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("consent-threshold")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 3)
    except ValueError:
        return -1
    calls += used
    return calls


def consent_threshold_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 5)) * 1.75
    if not active:
        weight = weight / 2.0
    return round(weight, 2)

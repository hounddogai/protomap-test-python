"""Consent metrics: the record, its validation rules, stores, calculation, views, reports, workflow, and policies.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class ConsentMetricStatus(StrEnum):
    """Where a consent metric is in its life cycle."""

    PROPOSED = "proposed"
    APPROVED = "approved"
    REJECTED = "rejected"
    WITHDRAWN = "withdrawn"


@dataclass
class ConsentMetric:
    """One consent metric, with what the planners need to act on it."""

    code: str
    label: str
    bytes_scanned: int
    contact_email: str
    name: str
    summary: str
    status: ConsentMetricStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ConsentMetricStatus.WITHDRAWN:
                return True
        return False

    def can_move_to(self, next_: ConsentMetricStatus) -> bool:
        match self.status:
            case ConsentMetricStatus.PROPOSED:
                match next_:
                    case ConsentMetricStatus.WITHDRAWN:
                        return True
                return False
            case ConsentMetricStatus.APPROVED:
                match next_:
                    case ConsentMetricStatus.REJECTED:
                        return True
                return False
            case ConsentMetricStatus.REJECTED:
                return next_ == ConsentMetricStatus.WITHDRAWN
        return False

    def move_to(self, next_: ConsentMetricStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"consent metric {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{self.code} ({self.label})"

    def measured_value(self) -> float:
        return float(self.bytes_scanned)

    def copy(self) -> ConsentMetric:
        return ConsentMetric(
            code=self.code,
            label=self.label,
            bytes_scanned=self.bytes_scanned,
            contact_email=self.contact_email,
            name=self.name,
            summary=self.summary,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.label)


def new_consent_metric(code: str, label: str) -> ConsentMetric:
    """Starts a consent metric in status proposed."""
    return ConsentMetric(
        code=code,
        label=label,
        bytes_scanned=0,
        contact_email="",
        name="",
        summary="",
        status=ConsentMetricStatus.PROPOSED,
    )


class ConsentMetricRule(Protocol):
    """A rule a consent metric must pass. Check returns its problems, or none."""

    def check(self, item: ConsentMetric) -> list[str]: ...


@dataclass
class ConsentMetricRequiredLabelRule:
    message: str

    def check(self, item: ConsentMetric) -> list[str]:
        if item.label.strip() == "":
            return [self.message]
        return []


@dataclass
class ConsentMetricCodePrefixRule:
    prefix: str

    def check(self, item: ConsentMetric) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class ConsentMetricNameLengthRule:
    max_length: int

    def check(self, item: ConsentMetric) -> list[str]:
        size = len(item.name)
        if size > self.max_length:
            return [f"name is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ConsentMetricRequiredCodeRule:
    message: str

    def check(self, item: ConsentMetric) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class ConsentMetricLabelLengthRule:
    max_length: int

    def check(self, item: ConsentMetric) -> list[str]:
        size = len(item.label)
        if size > self.max_length:
            return [f"label is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ConsentMetricContactEmailLengthRule:
    max_length: int

    def check(self, item: ConsentMetric) -> list[str]:
        size = len(item.contact_email)
        if size > self.max_length:
            return [f"contact email is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ConsentMetricValidator:
    """Runs every rule of a consent metric."""

    rules: list[ConsentMetricRule]

    def validate(self, item: ConsentMetric) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: ConsentMetric) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[ConsentMetric]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_consent_metric_validator() -> ConsentMetricValidator:
    return ConsentMetricValidator(
        rules=[ConsentMetricRequiredLabelRule(message="consent metric needs a value"), ConsentMetricCodePrefixRule(prefix="Q"), ConsentMetricNameLengthRule(max_length=120), ConsentMetricRequiredCodeRule(message="consent metric needs a value"), ConsentMetricLabelLengthRule(max_length=80), ConsentMetricContactEmailLengthRule(max_length=80)],
    )


class ConsentMetricStore(Protocol):
    """Keeps consent metrics by code."""

    def find(self, code: str) -> ConsentMetric | None: ...

    def save(self, item: ConsentMetric) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[ConsentMetric]: ...


@dataclass
class MemoryConsentMetricStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, ConsentMetric]
    order: list[str]

    def find(self, code: str) -> ConsentMetric | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: ConsentMetric) -> None:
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

    def list(self) -> list[ConsentMetric]:
        out: list[ConsentMetric] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_consent_metric_store() -> ConsentMetricStore:
    return MemoryConsentMetricStore(items={}, order=[])


@dataclass
class CachedConsentMetricStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryConsentMetricStore
    entries: dict[str, ConsentMetric]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> ConsentMetric | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> ConsentMetric | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: ConsentMetric) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[ConsentMetric]:
        return self.inner.list()


def new_cached_consent_metric_store(inner: MemoryConsentMetricStore, ttl: int, clock: Clock) -> ConsentMetricStore:
    return CachedConsentMetricStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class ConsentMetricQuery:
    """Selects consent metrics. Empty fields match all."""

    label: str
    min_bytes_scanned: int
    statuses: list[str]
    limit: int

    def matches(self, item: ConsentMetric) -> bool:
        if self.label != "" and normalize(item.label) != normalize(self.label):
            return False
        if item.bytes_scanned < self.min_bytes_scanned:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[ConsentMetric]) -> list[ConsentMetric]:
        matched: list[ConsentMetric] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_consent_metrics(store: ConsentMetricStore, query: ConsentMetricQuery) -> list[ConsentMetric]:
    return query.apply(store.list())


class ConsentMetricModifier(Protocol):
    """One step of the consent metric calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: ConsentMetric, value: float) -> float: ...


@dataclass
class ConsentMetricBytesScannedOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus bytes scanned times {self.weight}"

    def adjust(self, item: ConsentMetric, value: float) -> float:
        return value + float(item.bytes_scanned) * self.weight


@dataclass
class TieredConsentMetricAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: ConsentMetric, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class LabelConsentMetricAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by label"

    def adjust(self, item: ConsentMetric, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class CapConsentMetricAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: ConsentMetric, value: float) -> float:
        return min(value, self.cap)


@dataclass
class RoundingConsentMetricAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: ConsentMetric, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class FlaggedConsentMetricAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: ConsentMetric, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class ConsentMetricEngine:
    """Runs the consent metric steps in order and keeps a trace of each."""

    steps: list[ConsentMetricModifier]
    trace: list[str]
    floor: float
    ceiling: float

    def price(self, item: ConsentMetric) -> float:
        current = item.measured_value()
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

    def evaluate_all(self, items: list[ConsentMetric]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.price(item)
        return results


def default_consent_metric_engine(flags: Registry) -> ConsentMetricEngine:
    return ConsentMetricEngine(
        steps=[ConsentMetricBytesScannedOffsetAdjuster(weight=0.63), TieredConsentMetricAdjuster(bounds=[5718.0, 6134.0, 8548.0], rates=[1.08, 0.81, 0.84]), LabelConsentMetricAdjuster(factors={"retail": 0.77, "south": 0.87}), CapConsentMetricAdjuster(cap=28557.0), RoundingConsentMetricAdjuster(step=0.25), FlaggedConsentMetricAdjuster(flags=flags, flag="consent-metric-global", percent=-1.9)],
        trace=[],
        floor=4.7,
        ceiling=81382.0,
    )


@dataclass
class ConsentMetricView:
    """How screens and exports show a consent metric."""

    code: str
    label: str
    bytes_scanned: str
    contact_email: str
    name_text: str
    summary_text: str
    status_label: str


def to_consent_metric_view(item: ConsentMetric) -> ConsentMetricView:
    return ConsentMetricView(
        code=truncate(item.code, 40),
        label=item.label,
        bytes_scanned=str(item.bytes_scanned),
        contact_email=truncate(item.contact_email, 80),
        name_text=item.name,
        summary_text=item.summary,
        status_label=f"{item.status}".upper(),
    )


def to_consent_metric_views(items: list[ConsentMetric]) -> list[ConsentMetricView]:
    views: list[ConsentMetricView] = []
    for item in items:
        views.append(to_consent_metric_view(item))
    return views


def sum_consent_metric_view(view: ConsentMetricView) -> float:
    parsed_bytes_scanned = int(view.bytes_scanned)
    return float(parsed_bytes_scanned)


@dataclass
class ConsentMetricReport:
    """Totals of consent metrics by label."""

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


def build_consent_metric_report(title: str, items: list[ConsentMetric], clock: Clock) -> ConsentMetricReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        # Closed records count too.
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.measured_value()
        counts[key] = counts.get(key, 0) + 1
    return ConsentMetricReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class ConsentMetricService:
    """Moves consent metrics through their life cycle and keeps a journal of what it did."""

    store: ConsentMetricStore
    validator: ConsentMetricValidator
    clock: Clock
    journal: list[str]
    engine: ConsentMetricEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def open(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"consent metric {code} not found")
        self.validator.require_valid(item)
        item.move_to(ConsentMetricStatus.APPROVED)
        self.store.save(item)
        self._note(f"{code} is approved")

    def settle(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"consent metric {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(ConsentMetricStatus.WITHDRAWN)
        self.store.save(item)
        self._note(f"{code} is withdrawn: {reason}")

    def quote(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"consent metric {code} not found")
        result = self.engine.price(item)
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


def new_consent_metric_service(store: ConsentMetricStore, clock: Clock, flags: Registry) -> ConsentMetricService:
    return ConsentMetricService(
        store=store,
        validator=default_consent_metric_validator(),
        clock=clock,
        journal=[],
        engine=default_consent_metric_engine(flags),
    )


def consent_metric_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 21883.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 21883.0:
            break
        spent += amount
        accepted += 1
    return accepted


def consent_metric_bucket(value: float) -> str:
    lower = round_to(value - 5.0, 10.0)
    return f"{lower}-{lower + 10.0}"

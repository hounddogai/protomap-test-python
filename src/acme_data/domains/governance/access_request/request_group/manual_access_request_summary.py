"""Manual access request summaries: the record, its validation rules, stores, calculation, views, reports, workflow,
policies, and what it derives from other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.governance.purpose.forecast.purpose_forecast import classify_purpose_forecast
from acme_data.domains.governance.purpose.forecast.purpose_window import PurposeWindow
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take, unique_strings
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp_float, percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class ManualAccessRequestSummaryStatus(StrEnum):
    """Where a manual access request summary is in its life cycle."""

    OPEN = "open"
    IN_REVIEW = "in_review"
    RESOLVED = "resolved"
    REOPENED = "reopened"
    ARCHIVED = "archived"


@dataclass
class ManualAccessRequestSummary:
    """A manual access request summary. Its code is unique within a tenant."""

    code: str
    label: str
    title: str
    capacity: int
    bytes_scanned: int
    unit: str
    job_id: str
    quantity: int
    sample_rate: float
    status: ManualAccessRequestSummaryStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ManualAccessRequestSummaryStatus.ARCHIVED:
                return True
        return False

    def can_move_to(self, next_: ManualAccessRequestSummaryStatus) -> bool:
        match self.status:
            case ManualAccessRequestSummaryStatus.OPEN:
                return next_ == ManualAccessRequestSummaryStatus.IN_REVIEW or next_ == ManualAccessRequestSummaryStatus.RESOLVED
            case ManualAccessRequestSummaryStatus.IN_REVIEW:
                match next_:
                    case ManualAccessRequestSummaryStatus.RESOLVED | ManualAccessRequestSummaryStatus.REOPENED:
                        return True
                return False
            case ManualAccessRequestSummaryStatus.RESOLVED:
                match next_:
                    case ManualAccessRequestSummaryStatus.ARCHIVED:
                        return True
                return False
            case ManualAccessRequestSummaryStatus.REOPENED:
                return next_ == ManualAccessRequestSummaryStatus.ARCHIVED
        return False

    def move_to(self, next_: ManualAccessRequestSummaryStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"manual access request summary {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{'manual access request summary'} {self.code}"

    def projected_value(self) -> float:
        return round(self.sample_rate + float(self.capacity), 2)

    def copy(self) -> ManualAccessRequestSummary:
        return ManualAccessRequestSummary(
            code=self.code,
            label=self.label,
            title=self.title,
            capacity=self.capacity,
            bytes_scanned=self.bytes_scanned,
            unit=self.unit,
            job_id=self.job_id,
            quantity=self.quantity,
            sample_rate=self.sample_rate,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.unit)


def new_manual_access_request_summary(code: str, label: str) -> ManualAccessRequestSummary:
    """Starts a manual access request summary in status open."""
    return ManualAccessRequestSummary(
        code=code,
        label=label,
        title="",
        capacity=0,
        bytes_scanned=0,
        unit="",
        job_id="",
        quantity=0,
        sample_rate=0.0,
        status=ManualAccessRequestSummaryStatus.OPEN,
    )


class ManualAccessRequestSummaryRule(Protocol):
    """A rule a manual access request summary must pass. Check returns its problems, or none."""

    def check(self, item: ManualAccessRequestSummary) -> list[str]: ...


@dataclass
class ManualAccessRequestSummaryRequiredLabelRule:
    message: str

    def check(self, item: ManualAccessRequestSummary) -> list[str]:
        if item.label.strip() == "":
            return [self.message]
        return []


@dataclass
class ManualAccessRequestSummaryBytesScannedRangeRule:
    min: int
    max: int

    def check(self, item: ManualAccessRequestSummary) -> list[str]:
        value = item.bytes_scanned
        problems: list[str] = []
        if value < self.min:
            problems.append(f"bytes scanned {value} is below {self.min}")
        if value > self.max:
            problems.append(f"bytes scanned {value} is above {self.max}")
        return problems


@dataclass
class ManualAccessRequestSummaryRequiredCodeRule:
    message: str

    def check(self, item: ManualAccessRequestSummary) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class ManualAccessRequestSummaryValidator:
    """Runs every rule of a manual access request summary."""

    rules: list[ManualAccessRequestSummaryRule]

    def validate(self, item: ManualAccessRequestSummary) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: ManualAccessRequestSummary) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[ManualAccessRequestSummary]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_manual_access_request_summary_validator() -> ManualAccessRequestSummaryValidator:
    return ManualAccessRequestSummaryValidator(
        rules=[ManualAccessRequestSummaryRequiredLabelRule(message="manual access request summary needs this field"), ManualAccessRequestSummaryBytesScannedRangeRule(min=16, max=64), ManualAccessRequestSummaryRequiredCodeRule(message="manual access request summary needs a value")],
    )


class ManualAccessRequestSummaryStore(Protocol):
    """Keeps manual access request summaries by code."""

    def find(self, code: str) -> ManualAccessRequestSummary | None: ...

    def save(self, item: ManualAccessRequestSummary) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[ManualAccessRequestSummary]: ...


@dataclass
class MemoryManualAccessRequestSummaryStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, ManualAccessRequestSummary]
    order: list[str]

    def find(self, code: str) -> ManualAccessRequestSummary | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: ManualAccessRequestSummary) -> None:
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

    def list(self) -> list[ManualAccessRequestSummary]:
        out: list[ManualAccessRequestSummary] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_manual_access_request_summary_store() -> ManualAccessRequestSummaryStore:
    return MemoryManualAccessRequestSummaryStore(items={}, order=[])


@dataclass
class CachedManualAccessRequestSummaryStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryManualAccessRequestSummaryStore
    entries: dict[str, ManualAccessRequestSummary]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> ManualAccessRequestSummary | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> ManualAccessRequestSummary | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: ManualAccessRequestSummary) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[ManualAccessRequestSummary]:
        return self.inner.list()


def new_cached_manual_access_request_summary_store(
    inner: MemoryManualAccessRequestSummaryStore,
    ttl: int,
    clock: Clock,
) -> ManualAccessRequestSummaryStore:
    return CachedManualAccessRequestSummaryStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class ManualAccessRequestSummaryQuery:
    """Selects manual access request summaries. Empty fields match all."""

    unit: str
    min_quantity: int
    statuses: list[str]
    limit: int

    def matches(self, item: ManualAccessRequestSummary) -> bool:
        if self.unit != "" and normalize(item.unit) != normalize(self.unit):
            return False
        if item.quantity < self.min_quantity:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[ManualAccessRequestSummary]) -> list[ManualAccessRequestSummary]:
        matched: list[ManualAccessRequestSummary] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_manual_access_request_summaries(
    store: ManualAccessRequestSummaryStore,
    query: ManualAccessRequestSummaryQuery,
) -> list[ManualAccessRequestSummary]:
    return query.apply(store.list())


class ManualAccessRequestSummaryModifier(Protocol):
    """One step of the manual access request summary calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: ManualAccessRequestSummary, value: float) -> float: ...


@dataclass
class PercentManualAccessRequestSummaryAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: ManualAccessRequestSummary, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class ManualAccessRequestSummaryQuantityOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus quantity times {self.weight}"

    def adjust(self, item: ManualAccessRequestSummary, value: float) -> float:
        return value + float(item.quantity) * self.weight


@dataclass
class RoundingManualAccessRequestSummaryAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: ManualAccessRequestSummary, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class TieredManualAccessRequestSummaryAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: ManualAccessRequestSummary, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class FlaggedManualAccessRequestSummaryAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: ManualAccessRequestSummary, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class UnitManualAccessRequestSummaryAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by unit"

    def adjust(self, item: ManualAccessRequestSummary, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class ManualAccessRequestSummaryEngine:
    """Runs the manual access request summary steps in order and keeps a trace of each."""

    steps: list[ManualAccessRequestSummaryModifier]
    trace: list[str]
    floor: float
    ceiling: float

    def price(self, item: ManualAccessRequestSummary) -> float:
        current = item.projected_value()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[ManualAccessRequestSummary]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.price(item)
        return results


def default_manual_access_request_summary_engine(flags: Registry) -> ManualAccessRequestSummaryEngine:
    return ManualAccessRequestSummaryEngine(
        steps=[PercentManualAccessRequestSummaryAdjuster(percent=-18.2), ManualAccessRequestSummaryQuantityOffsetAdjuster(weight=0.85), RoundingManualAccessRequestSummaryAdjuster(step=5.0), TieredManualAccessRequestSummaryAdjuster(bounds=[209.0, 905.0, 2694.0], rates=[1.2, 0.83, 0.89]), FlaggedManualAccessRequestSummaryAdjuster(flags=flags, flag="manual-access-request-summary-weighted", percent=-6.6), UnitManualAccessRequestSummaryAdjuster(factors={"online": 0.75, "north": 0.81})],
        trace=[],
        floor=4.5,
        ceiling=71216.8,
    )


@dataclass
class ManualAccessRequestSummaryView:
    """How screens and exports show a manual access request summary."""

    code: str
    label_text: str
    title: str
    capacity_text: str
    bytes_scanned_text: str
    unit: str
    job_id: str
    quantity: str
    sample_rate: str
    status_label: str


def to_manual_access_request_summary_view(item: ManualAccessRequestSummary) -> ManualAccessRequestSummaryView:
    return ManualAccessRequestSummaryView(
        code=item.code,
        label_text=item.label,
        title=item.title,
        capacity_text=str(item.capacity),
        bytes_scanned_text=str(item.bytes_scanned),
        unit=item.unit,
        job_id=item.job_id,
        quantity=str(item.quantity),
        sample_rate=format(item.sample_rate, ".2f"),
        status_label=f"{item.status}".upper(),
    )


def to_manual_access_request_summary_views(
    items: list[ManualAccessRequestSummary],
) -> list[ManualAccessRequestSummaryView]:
    views: list[ManualAccessRequestSummaryView] = []
    for item in items:
        views.append(to_manual_access_request_summary_view(item))
    return views


def sum_manual_access_request_summary_view(view: ManualAccessRequestSummaryView) -> float:
    parsed_capacity = int(view.capacity_text)
    parsed_bytes_scanned = int(view.bytes_scanned_text)
    parsed_quantity = int(view.quantity)
    return float(parsed_capacity) + float(parsed_bytes_scanned) + float(parsed_quantity)


@dataclass
class ManualAccessRequestSummaryReport:
    """Totals of manual access request summaries by unit."""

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


def build_manual_access_request_summary_report(
    title: str,
    items: list[ManualAccessRequestSummary],
    clock: Clock,
) -> ManualAccessRequestSummaryReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        if item.is_terminal():
            continue
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.projected_value()
        counts[key] = counts.get(key, 0) + 1
    return ManualAccessRequestSummaryReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class ManualAccessRequestSummaryWorkflow:
    """Moves manual access request summaries through their life cycle and keeps a journal of what it did."""

    store: ManualAccessRequestSummaryStore
    validator: ManualAccessRequestSummaryValidator
    clock: Clock
    journal: list[str]
    engine: ManualAccessRequestSummaryEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def open(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"manual access request summary {code} not found")
        self.validator.require_valid(item)
        item.move_to(ManualAccessRequestSummaryStatus.IN_REVIEW)
        self.store.save(item)
        self._note(f"{code} is in review")

    def finish(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"manual access request summary {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(ManualAccessRequestSummaryStatus.ARCHIVED)
        self.store.save(item)
        self._note(f"{code} is archived: {reason}")

    def score(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"manual access request summary {code} not found")
        result = self.engine.price(item)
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


def new_manual_access_request_summary_workflow(
    store: ManualAccessRequestSummaryStore,
    clock: Clock,
    flags: Registry,
) -> ManualAccessRequestSummaryWorkflow:
    return ManualAccessRequestSummaryWorkflow(
        store=store,
        validator=default_manual_access_request_summary_validator(),
        clock=clock,
        journal=[],
        engine=default_manual_access_request_summary_engine(flags),
    )


def merge_manual_access_request_summary_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def manual_access_request_summary_bucket(value: float) -> str:
    lower = round_to(value - 12.5, 25.0)
    return f"{lower}-{lower + 25.0}"


def classify_manual_access_request_summary(score: float) -> str:
    """Names the band a manual access request summary score falls in."""
    if score < 95.2:
        return "minimal"
    if score < 95.2:
        return "low"
    return "critical"


def normalize_manual_access_request_summary_code(code: str) -> str:
    """Puts a manual access request summary code in its canonical MARS- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("MARS-"):
        return clean
    return f"MARS-{clean.replace(' ', '-')}"


def summarize_purpose_windows_for_summary(items: list[PurposeWindow]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.net_total()
    return totals


def derive_manual_access_request_summaries_from_window(
    items: list[PurposeWindow],
) -> list[ManualAccessRequestSummary]:
    out: list[ManualAccessRequestSummary] = []
    for item in items:
        derived = new_manual_access_request_summary(item.code + "-copy", item.label())
        out.append(derived)
    return out


def project_manual_access_request_summary(item: ManualAccessRequestSummary) -> str:
    return classify_purpose_forecast(item.projected_value())

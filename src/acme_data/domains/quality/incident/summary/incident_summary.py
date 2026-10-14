"""Incident summaries: the record, its validation rules, stores, calculation, views, reports, workflow, policies, and
what it derives from other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.quality.expectation.window.expectation_allocation import expectation_allocation_bucket
from acme_data.domains.quality.expectation.window.expectation_window import ExpectationWindow
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp, clamp_float, percent
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class IncidentSummaryStatus(StrEnum):
    """Where a incident summary is in its life cycle."""

    IDLE = "idle"
    WARMING = "warming"
    READY = "ready"
    DRAINING = "draining"
    STOPPED = "stopped"


@dataclass
class IncidentSummary:
    """One incident summary, with what the planners need to act on it."""

    code: str
    title: str
    name: str
    partition: str
    owner_id: str
    attributes: dict[str, str]
    summary: str
    weight: float
    region: str
    null_ratio: float
    limit: int
    status: IncidentSummaryStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case IncidentSummaryStatus.STOPPED:
                return True
        return False

    def can_move_to(self, next_: IncidentSummaryStatus) -> bool:
        match self.status:
            case IncidentSummaryStatus.IDLE:
                match next_:
                    case IncidentSummaryStatus.READY:
                        return True
                return False
            case IncidentSummaryStatus.WARMING:
                return next_ == IncidentSummaryStatus.DRAINING or next_ == IncidentSummaryStatus.STOPPED
            case IncidentSummaryStatus.READY:
                match next_:
                    case IncidentSummaryStatus.STOPPED:
                        return True
                return False
            case IncidentSummaryStatus.DRAINING:
                return next_ == IncidentSummaryStatus.STOPPED
        return False

    def move_to(self, next_: IncidentSummaryStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"incident summary {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{'incident summary'} {self.code}"

    def attribute(self, key: str, fallback: str) -> str:
        found = self.attributes.get(key)
        if found is None:
            return fallback
        if found.strip() == "":
            return fallback
        return found

    def weighted_exposure(self) -> float:
        return round(float(self.limit) - self.null_ratio, 2)

    def copy(self) -> IncidentSummary:
        return IncidentSummary(
            code=self.code,
            title=self.title,
            name=self.name,
            partition=self.partition,
            owner_id=self.owner_id,
            attributes=self.attributes,
            summary=self.summary,
            weight=self.weight,
            region=self.region,
            null_ratio=self.null_ratio,
            limit=self.limit,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.region)


def new_incident_summary(code: str, title: str) -> IncidentSummary:
    """Starts a incident summary in status idle."""
    return IncidentSummary(
        code=code,
        title=title,
        name="",
        partition="",
        owner_id="",
        attributes={},
        summary="",
        weight=0.0,
        region="",
        null_ratio=0.0,
        limit=0,
        status=IncidentSummaryStatus.IDLE,
    )


class IncidentSummaryRule(Protocol):
    """A rule a incident summary must pass. Check returns its problems, or none."""

    def check(self, item: IncidentSummary) -> list[str]: ...


@dataclass
class IncidentSummaryNameLengthRule:
    max_length: int

    def check(self, item: IncidentSummary) -> list[str]:
        size = len(item.name)
        if size > self.max_length:
            return [f"name is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class IncidentSummaryNullRatioRangeRule:
    min: float
    max: float

    def check(self, item: IncidentSummary) -> list[str]:
        value = item.null_ratio
        problems: list[str] = []
        if value < self.min:
            problems.append(f"null ratio {value} is below {self.min}")
        if value > self.max:
            problems.append(f"null ratio {value} is above {self.max}")
        return problems


@dataclass
class IncidentSummaryAllowedRegionRule:
    allowed: list[str]

    def check(self, item: IncidentSummary) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.region) in self.allowed:
            return [f"region {item.region} is unknown"]
        return []


@dataclass
class IncidentSummaryRequiredTitleRule:
    message: str

    def check(self, item: IncidentSummary) -> list[str]:
        if item.title.strip() == "":
            return [self.message]
        return []


@dataclass
class IncidentSummaryWeightRangeRule:
    min: float
    max: float

    def check(self, item: IncidentSummary) -> list[str]:
        value = item.weight
        if value < self.min or value > self.max:
            return [f"weight {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class IncidentSummaryValidator:
    """Runs every rule of a incident summary."""

    rules: list[IncidentSummaryRule]

    def validate(self, item: IncidentSummary) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: IncidentSummary) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[IncidentSummary]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_incident_summary_validator() -> IncidentSummaryValidator:
    return IncidentSummaryValidator(
        rules=[IncidentSummaryNameLengthRule(max_length=255), IncidentSummaryNullRatioRangeRule(min=9.3, max=3860.1), IncidentSummaryAllowedRegionRule(allowed=["default", "strict"]), IncidentSummaryRequiredTitleRule(message="incident summary needs a value"), IncidentSummaryWeightRangeRule(min=4.6, max=4877.8)],
    )


class IncidentSummaryStore(Protocol):
    """Keeps incident summaries by code."""

    def find(self, code: str) -> IncidentSummary | None: ...

    def save(self, item: IncidentSummary) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[IncidentSummary]: ...


@dataclass
class MemoryIncidentSummaryStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, IncidentSummary]
    order: list[str]

    def find(self, code: str) -> IncidentSummary | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: IncidentSummary) -> None:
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

    def list(self) -> list[IncidentSummary]:
        out: list[IncidentSummary] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_incident_summary_store() -> IncidentSummaryStore:
    return MemoryIncidentSummaryStore(items={}, order=[])


@dataclass
class CachedIncidentSummaryStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryIncidentSummaryStore
    entries: dict[str, IncidentSummary]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> IncidentSummary | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> IncidentSummary | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: IncidentSummary) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[IncidentSummary]:
        return self.inner.list()


def new_cached_incident_summary_store(
    inner: MemoryIncidentSummaryStore,
    ttl: int,
    clock: Clock,
) -> IncidentSummaryStore:
    return CachedIncidentSummaryStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class IncidentSummaryQuery:
    """Selects incident summaries. Empty fields match all."""

    region: str
    min_limit: int
    statuses: list[str]
    limit: int

    def matches(self, item: IncidentSummary) -> bool:
        if self.region != "" and normalize(item.region) != normalize(self.region):
            return False
        if item.limit < self.min_limit:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[IncidentSummary]) -> list[IncidentSummary]:
        matched: list[IncidentSummary] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_incident_summaries(store: IncidentSummaryStore, query: IncidentSummaryQuery) -> list[IncidentSummary]:
    return query.apply(store.list())


class IncidentSummaryFactor(Protocol):
    """One step of the incident summary calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: IncidentSummary, value: float) -> float: ...


@dataclass
class IncidentSummaryWeightOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus weight times {self.weight}"

    def adjust(self, item: IncidentSummary, value: float) -> float:
        return value + item.weight * self.weight


@dataclass
class CapIncidentSummaryAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: IncidentSummary, value: float) -> float:
        return min(value, self.cap)


@dataclass
class PercentIncidentSummaryAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: IncidentSummary, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class FlaggedIncidentSummaryAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: IncidentSummary, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class IncidentSummaryEngine:
    """Runs the incident summary steps in order and keeps a trace of each."""

    steps: list[IncidentSummaryFactor]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: IncidentSummary) -> float:
        current = item.weighted_exposure()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[IncidentSummary]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_incident_summary_engine(flags: Registry) -> IncidentSummaryEngine:
    return IncidentSummaryEngine(
        steps=[IncidentSummaryWeightOffsetAdjuster(weight=1.76), CapIncidentSummaryAdjuster(cap=32122.0), PercentIncidentSummaryAdjuster(percent=-5.0), FlaggedIncidentSummaryAdjuster(flags=flags, flag="incident-summary-primary", percent=-4.2)],
        trace=[],
        floor=3.6,
        ceiling=35257.0,
    )


@dataclass
class IncidentSummaryView:
    """How screens and exports show a incident summary."""

    code: str
    title: str
    name: str
    partition: str
    owner_id: str
    summary: str
    weight_text: str
    region: str
    null_ratio_text: str
    limit: str
    status_label: str


def to_incident_summary_view(item: IncidentSummary) -> IncidentSummaryView:
    return IncidentSummaryView(
        code=item.code,
        title=truncate(item.title, 40),
        name=item.name,
        partition=item.partition,
        owner_id=truncate(item.owner_id, 64),
        summary=truncate(item.summary, 40),
        weight_text=format(item.weight, ".2f"),
        region=item.region,
        null_ratio_text=format(item.null_ratio, ".2f"),
        limit=str(item.limit),
        status_label=f"{item.status}".upper(),
    )


def to_incident_summary_views(items: list[IncidentSummary]) -> list[IncidentSummaryView]:
    views: list[IncidentSummaryView] = []
    for item in items:
        views.append(to_incident_summary_view(item))
    return views


def sum_incident_summary_view(view: IncidentSummaryView) -> float:
    parsed_weight = float(view.weight_text)
    parsed_null_ratio = float(view.null_ratio_text)
    parsed_limit = int(view.limit)
    return parsed_weight + parsed_null_ratio + float(parsed_limit)


@dataclass
class IncidentSummaryReport:
    """Totals of incident summaries by region."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["region", "count", "total", "share"])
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


def build_incident_summary_report(title: str, items: list[IncidentSummary], clock: Clock) -> IncidentSummaryReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        if item.is_terminal():
            continue
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.weighted_exposure()
        counts[key] = counts.get(key, 0) + 1
    return IncidentSummaryReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class IncidentSummaryDesk:
    """Moves incident summaries through their life cycle and keeps a journal of what it did."""

    store: IncidentSummaryStore
    validator: IncidentSummaryValidator
    clock: Clock
    journal: list[str]
    engine: IncidentSummaryEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def submit(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"incident summary {code} not found")
        self.validator.require_valid(item)
        item.move_to(IncidentSummaryStatus.WARMING)
        self.store.save(item)
        self._note(f"{code} is warming")

    def retire(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"incident summary {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(IncidentSummaryStatus.STOPPED)
        self.store.save(item)
        self._note(f"{code} is stopped: {reason}")

    def quote(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"incident summary {code} not found")
        result = self.engine.evaluate(item)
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


def new_incident_summary_desk(store: IncidentSummaryStore, clock: Clock, flags: Registry) -> IncidentSummaryDesk:
    return IncidentSummaryDesk(
        store=store,
        validator=default_incident_summary_validator(),
        clock=clock,
        journal=[],
        engine=default_incident_summary_engine(flags),
    )


def incident_summary_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 10)) * 1.27
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def normalize_incident_summary_code(code: str) -> str:
    """Puts a incident summary code in its canonical IS- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("IS-"):
        return clean
    return f"IS-{clean.replace(' ', '-')}"


def summarize_expectation_windows_for_summary(items: list[ExpectationWindow]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.projected_volume()
    return totals


def derive_incident_summaries_from_window(items: list[ExpectationWindow]) -> list[IncidentSummary]:
    out: list[IncidentSummary] = []
    for item in items:
        derived = new_incident_summary(item.code + "-next", item.label())
        out.append(derived)
    return out


def derive_incident_summary(item: IncidentSummary) -> str:
    return expectation_allocation_bucket(item.weighted_exposure())

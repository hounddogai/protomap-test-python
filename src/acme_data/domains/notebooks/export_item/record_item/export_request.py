"""Export requests: the record, its validation rules, stores, calculation, views, reports, workflow, and policies.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp, percent
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class ExportRequestStatus(StrEnum):
    """Where a export request is in its life cycle."""

    OPEN = "open"
    IN_REVIEW = "in_review"
    RESOLVED = "resolved"
    REOPENED = "reopened"
    ARCHIVED = "archived"


@dataclass
class ExportRequest:
    """One export request, with what the planners need to act on it."""

    code: str
    title: str
    country: str
    region: str
    category: str
    owner_id: str
    partition: str
    duration_minutes: int
    pinned: bool
    channel: str
    name: str
    status: ExportRequestStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ExportRequestStatus.ARCHIVED:
                return True
        return False

    def can_move_to(self, next_: ExportRequestStatus) -> bool:
        match self.status:
            case ExportRequestStatus.OPEN:
                return next_ == ExportRequestStatus.IN_REVIEW
            case ExportRequestStatus.IN_REVIEW:
                match next_:
                    case ExportRequestStatus.ARCHIVED:
                        return True
                return False
            case ExportRequestStatus.RESOLVED:
                return next_ == ExportRequestStatus.REOPENED or next_ == ExportRequestStatus.ARCHIVED
            case ExportRequestStatus.REOPENED:
                return next_ == ExportRequestStatus.ARCHIVED
        return False

    def move_to(self, next_: ExportRequestStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"export request {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{'export request'} {self.code}"

    def measured_value(self) -> float:
        return float(self.duration_minutes)

    def copy(self) -> ExportRequest:
        return ExportRequest(
            code=self.code,
            title=self.title,
            country=self.country,
            region=self.region,
            category=self.category,
            owner_id=self.owner_id,
            partition=self.partition,
            duration_minutes=self.duration_minutes,
            pinned=self.pinned,
            channel=self.channel,
            name=self.name,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.country)


def new_export_request(code: str, title: str) -> ExportRequest:
    """Starts a export request in status open."""
    return ExportRequest(
        code=code,
        title=title,
        country="",
        region="",
        category="",
        owner_id="",
        partition="",
        duration_minutes=0,
        pinned=False,
        channel="",
        name="",
        status=ExportRequestStatus.OPEN,
    )


class ExportRequestRule(Protocol):
    """A rule a export request must pass. Check returns its problems, or none."""

    def check(self, item: ExportRequest) -> list[str]: ...


@dataclass
class ExportRequestCountryLengthRule:
    max_length: int

    def check(self, item: ExportRequest) -> list[str]:
        size = len(item.country)
        if size > self.max_length:
            return [f"country is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ExportRequestCodePrefixRule:
    prefix: str

    def check(self, item: ExportRequest) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class ExportRequestRequiredCodeRule:
    message: str

    def check(self, item: ExportRequest) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class ExportRequestValidator:
    """Runs every rule of a export request."""

    rules: list[ExportRequestRule]

    def validate(self, item: ExportRequest) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: ExportRequest) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[ExportRequest]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_export_request_validator() -> ExportRequestValidator:
    return ExportRequestValidator(
        rules=[ExportRequestCountryLengthRule(max_length=80), ExportRequestCodePrefixRule(prefix="ACM"), ExportRequestRequiredCodeRule(message="export request needs an entry")],
    )


class ExportRequestStore(Protocol):
    """Keeps export requests by code."""

    def find(self, code: str) -> ExportRequest | None: ...

    def save(self, item: ExportRequest) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[ExportRequest]: ...


@dataclass
class MemoryExportRequestStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, ExportRequest]
    order: list[str]

    def find(self, code: str) -> ExportRequest | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: ExportRequest) -> None:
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

    def list(self) -> list[ExportRequest]:
        out: list[ExportRequest] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_export_request_store() -> ExportRequestStore:
    return MemoryExportRequestStore(items={}, order=[])


@dataclass
class CachedExportRequestStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryExportRequestStore
    entries: dict[str, ExportRequest]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> ExportRequest | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> ExportRequest | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: ExportRequest) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[ExportRequest]:
        return self.inner.list()


def new_cached_export_request_store(inner: MemoryExportRequestStore, ttl: int, clock: Clock) -> ExportRequestStore:
    return CachedExportRequestStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class ExportRequestQuery:
    """Selects export requests. Empty fields match all."""

    country: str
    min_duration_minutes: int
    statuses: list[str]
    limit: int

    def matches(self, item: ExportRequest) -> bool:
        if self.country != "" and normalize(item.country) != normalize(self.country):
            return False
        if item.duration_minutes < self.min_duration_minutes:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[ExportRequest]) -> list[ExportRequest]:
        matched: list[ExportRequest] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_export_requests(store: ExportRequestStore, query: ExportRequestQuery) -> list[ExportRequest]:
    return query.apply(store.list())


class ExportRequestAdjuster(Protocol):
    """One step of the export request calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: ExportRequest, value: float) -> float: ...


@dataclass
class PercentExportRequestAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: ExportRequest, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class CountryExportRequestAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by country"

    def adjust(self, item: ExportRequest, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class TieredExportRequestAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: ExportRequest, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class FlaggedExportRequestAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: ExportRequest, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class ExportRequestEngine:
    """Runs the export request steps in order and keeps a trace of each."""

    steps: list[ExportRequestAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def run(self, item: ExportRequest) -> float:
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

    def evaluate_all(self, items: list[ExportRequest]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.run(item)
        return results


def default_export_request_engine(flags: Registry) -> ExportRequestEngine:
    return ExportRequestEngine(
        steps=[PercentExportRequestAdjuster(percent=23.9), CountryExportRequestAdjuster(factors={"retail": 1.05}), TieredExportRequestAdjuster(bounds=[647.0, 1812.0, 9636.0], rates=[0.87, 1.1, 1.1]), FlaggedExportRequestAdjuster(flags=flags, flag="export-request-fallback", percent=4.4)],
        trace=[],
        floor=0.8,
        ceiling=33667.7,
    )


@dataclass
class ExportRequestView:
    """How screens and exports show a export request."""

    code_text: str
    title: str
    country_text: str
    region: str
    category_text: str
    owner_id_text: str
    partition: str
    duration_minutes: str
    pinned: str
    channel: str
    name_text: str
    status_label: str


def to_export_request_view(item: ExportRequest) -> ExportRequestView:
    return ExportRequestView(
        code_text=item.code,
        title=truncate(item.title, 120),
        country_text=item.country,
        region=item.region,
        category_text=item.category,
        owner_id_text=item.owner_id,
        partition=item.partition,
        duration_minutes=str(item.duration_minutes),
        pinned=f"{item.pinned}",
        channel=truncate(item.channel, 40),
        name_text=item.name,
        status_label=f"{item.status}".upper(),
    )


def to_export_request_views(items: list[ExportRequest]) -> list[ExportRequestView]:
    views: list[ExportRequestView] = []
    for item in items:
        views.append(to_export_request_view(item))
    return views


def sum_export_request_view(view: ExportRequestView) -> float:
    parsed_duration_minutes = int(view.duration_minutes)
    return float(parsed_duration_minutes)


@dataclass
class ExportRequestReport:
    """Totals of export requests by country."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["country", "count", "total", "share"])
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


def build_export_request_report(title: str, items: list[ExportRequest], clock: Clock) -> ExportRequestReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        if item.is_terminal():
            continue
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.measured_value()
        counts[key] = counts.get(key, 0) + 1
    return ExportRequestReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class ExportRequestDesk:
    """Moves export requests through their life cycle and keeps a journal of what it did."""

    store: ExportRequestStore
    validator: ExportRequestValidator
    clock: Clock
    journal: list[str]
    engine: ExportRequestEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def start(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"export request {code} not found")
        self.validator.require_valid(item)
        item.move_to(ExportRequestStatus.IN_REVIEW)
        self.store.save(item)
        self._note(f"{code} is in review")

    def complete(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"export request {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(ExportRequestStatus.ARCHIVED)
        self.store.save(item)
        self._note(f"{code} is archived: {reason}")

    def quote(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"export request {code} not found")
        result = self.engine.run(item)
        self._note(f"{code} evaluated at {result}")
        return result

    def scan(self, cutoff: int) -> int:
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


def new_export_request_desk(store: ExportRequestStore, clock: Clock, flags: Registry) -> ExportRequestDesk:
    return ExportRequestDesk(
        store=store,
        validator=default_export_request_validator(),
        clock=clock,
        journal=[],
        engine=default_export_request_engine(flags),
    )


def classify_export_request(score: float) -> str:
    """Names the band a export request score falls in."""
    if score < 30.4:
        return "watch"
    if score < 70.4:
        return "medium"
    if score < 81.5:
        return "ok"
    if score < 84.3:
        return "critical"
    return "minimal"


def export_request_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 10)) * 1.83
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def export_request_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 46688.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 46688.0:
            break
        spent += amount
        accepted += 1
    return accepted


def normalize_export_request_code(code: str) -> str:
    """Puts a export request code in its canonical ER- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("ER-"):
        return clean
    return f"ER-{clean.replace(' ', '-')}"

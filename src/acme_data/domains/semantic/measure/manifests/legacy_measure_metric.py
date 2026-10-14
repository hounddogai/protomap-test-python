"""Legacy measure metrics: the record, its validation rules, stores, views, reports, workflow, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take, unique_strings
from acme_data.kit.numbers import percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class LegacyMeasureMetricStatus(StrEnum):
    """Where a legacy measure metric is in its life cycle."""

    OPEN = "open"
    IN_REVIEW = "in_review"
    RESOLVED = "resolved"
    REOPENED = "reopened"
    ARCHIVED = "archived"


@dataclass
class LegacyMeasureMetric:
    """The record of a legacy measure metric and its current status."""

    code: str
    label: str
    row_count: int
    freshness_hours: int
    quantity: int
    country: str
    locale: str
    column: str
    bytes_scanned: int
    discount: float
    status: LegacyMeasureMetricStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case LegacyMeasureMetricStatus.ARCHIVED:
                return True
        return False

    def can_move_to(self, next_: LegacyMeasureMetricStatus) -> bool:
        match self.status:
            case LegacyMeasureMetricStatus.OPEN:
                return next_ == LegacyMeasureMetricStatus.RESOLVED
            case LegacyMeasureMetricStatus.IN_REVIEW:
                return next_ == LegacyMeasureMetricStatus.ARCHIVED
            case LegacyMeasureMetricStatus.RESOLVED:
                match next_:
                    case LegacyMeasureMetricStatus.REOPENED | LegacyMeasureMetricStatus.ARCHIVED:
                        return True
                return False
            case LegacyMeasureMetricStatus.REOPENED:
                match next_:
                    case LegacyMeasureMetricStatus.ARCHIVED:
                        return True
                return False
        return False

    def move_to(self, next_: LegacyMeasureMetricStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"legacy measure metric {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{'legacy measure metric'} {self.code}"

    def effective_volume(self) -> float:
        return round(self.discount - float(self.row_count), 2)

    def copy(self) -> LegacyMeasureMetric:
        return LegacyMeasureMetric(
            code=self.code,
            label=self.label,
            row_count=self.row_count,
            freshness_hours=self.freshness_hours,
            quantity=self.quantity,
            country=self.country,
            locale=self.locale,
            column=self.column,
            bytes_scanned=self.bytes_scanned,
            discount=self.discount,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.country)


def new_legacy_measure_metric(code: str, label: str) -> LegacyMeasureMetric:
    """Starts a legacy measure metric in status open."""
    return LegacyMeasureMetric(
        code=code,
        label=label,
        row_count=0,
        freshness_hours=0,
        quantity=0,
        country="",
        locale="",
        column="",
        bytes_scanned=0,
        discount=0.0,
        status=LegacyMeasureMetricStatus.OPEN,
    )


class LegacyMeasureMetricRule(Protocol):
    """A rule a legacy measure metric must pass. Check returns its problems, or none."""

    def check(self, item: LegacyMeasureMetric) -> list[str]: ...


@dataclass
class LegacyMeasureMetricRequiredCountryRule:
    message: str

    def check(self, item: LegacyMeasureMetric) -> list[str]:
        if item.country.strip() == "":
            return [self.message]
        return []


@dataclass
class LegacyMeasureMetricRequiredCodeRule:
    message: str

    def check(self, item: LegacyMeasureMetric) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class LegacyMeasureMetricCountryLengthRule:
    max_length: int

    def check(self, item: LegacyMeasureMetric) -> list[str]:
        size = len(item.country)
        if size > self.max_length:
            return [f"country is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class LegacyMeasureMetricLabelLengthRule:
    max_length: int

    def check(self, item: LegacyMeasureMetric) -> list[str]:
        size = len(item.label)
        if size > self.max_length:
            return [f"label is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class LegacyMeasureMetricCodeLengthRule:
    max_length: int

    def check(self, item: LegacyMeasureMetric) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class LegacyMeasureMetricAllowedColumnRule:
    allowed: list[str]

    def check(self, item: LegacyMeasureMetric) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.column) in self.allowed:
            return [f"column {item.column} is not allowed"]
        return []


@dataclass
class LegacyMeasureMetricValidator:
    """Runs every rule of a legacy measure metric."""

    rules: list[LegacyMeasureMetricRule]

    def validate(self, item: LegacyMeasureMetric) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: LegacyMeasureMetric) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[LegacyMeasureMetric]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_legacy_measure_metric_validator() -> LegacyMeasureMetricValidator:
    return LegacyMeasureMetricValidator(
        rules=[LegacyMeasureMetricRequiredCountryRule(message="legacy measure metric needs this field"), LegacyMeasureMetricRequiredCodeRule(message="legacy measure metric needs an entry"), LegacyMeasureMetricCountryLengthRule(max_length=255), LegacyMeasureMetricLabelLengthRule(max_length=3600), LegacyMeasureMetricCodeLengthRule(max_length=255), LegacyMeasureMetricAllowedColumnRule(allowed=["lenient", "manual", "capped"])],
    )


class LegacyMeasureMetricStore(Protocol):
    """Keeps legacy measure metrics by code."""

    def find(self, code: str) -> LegacyMeasureMetric | None: ...

    def save(self, item: LegacyMeasureMetric) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[LegacyMeasureMetric]: ...


@dataclass
class MemoryLegacyMeasureMetricStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, LegacyMeasureMetric]
    order: list[str]

    def find(self, code: str) -> LegacyMeasureMetric | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: LegacyMeasureMetric) -> None:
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

    def list(self) -> list[LegacyMeasureMetric]:
        out: list[LegacyMeasureMetric] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_legacy_measure_metric_store() -> LegacyMeasureMetricStore:
    return MemoryLegacyMeasureMetricStore(items={}, order=[])


@dataclass
class CachedLegacyMeasureMetricStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryLegacyMeasureMetricStore
    entries: dict[str, LegacyMeasureMetric]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> LegacyMeasureMetric | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> LegacyMeasureMetric | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: LegacyMeasureMetric) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[LegacyMeasureMetric]:
        return self.inner.list()


def new_cached_legacy_measure_metric_store(
    inner: MemoryLegacyMeasureMetricStore,
    ttl: int,
    clock: Clock,
) -> LegacyMeasureMetricStore:
    return CachedLegacyMeasureMetricStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class LegacyMeasureMetricQuery:
    """Selects legacy measure metrics. Empty fields match all."""

    country: str
    min_quantity: int
    statuses: list[str]
    limit: int

    def matches(self, item: LegacyMeasureMetric) -> bool:
        if self.country != "" and normalize(item.country) != normalize(self.country):
            return False
        if item.quantity < self.min_quantity:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[LegacyMeasureMetric]) -> list[LegacyMeasureMetric]:
        matched: list[LegacyMeasureMetric] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_legacy_measure_metrics(
    store: LegacyMeasureMetricStore,
    query: LegacyMeasureMetricQuery,
) -> list[LegacyMeasureMetric]:
    return query.apply(store.list())


@dataclass
class LegacyMeasureMetricView:
    """How screens and exports show a legacy measure metric."""

    code_text: str
    label: str
    row_count: str
    freshness_hours: str
    quantity: str
    country: str
    locale_text: str
    column_text: str
    bytes_scanned: str
    discount_text: str
    status_label: str


def to_legacy_measure_metric_view(item: LegacyMeasureMetric) -> LegacyMeasureMetricView:
    return LegacyMeasureMetricView(
        code_text=item.code,
        label=truncate(item.label, 120),
        row_count=str(item.row_count),
        freshness_hours=str(item.freshness_hours),
        quantity=str(item.quantity),
        country=truncate(item.country, 80),
        locale_text=truncate(item.locale, 120),
        column_text=item.column,
        bytes_scanned=str(item.bytes_scanned),
        discount_text=format(item.discount, ".2f"),
        status_label=f"{item.status}".upper(),
    )


def to_legacy_measure_metric_views(items: list[LegacyMeasureMetric]) -> list[LegacyMeasureMetricView]:
    views: list[LegacyMeasureMetricView] = []
    for item in items:
        views.append(to_legacy_measure_metric_view(item))
    return views


def sum_legacy_measure_metric_view(view: LegacyMeasureMetricView) -> float:
    parsed_row_count = int(view.row_count)
    parsed_freshness_hours = int(view.freshness_hours)
    parsed_quantity = int(view.quantity)
    return float(parsed_row_count) + float(parsed_freshness_hours) + float(parsed_quantity)


@dataclass
class LegacyMeasureMetricReport:
    """Totals of legacy measure metrics by country."""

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


def build_legacy_measure_metric_report(
    title: str,
    items: list[LegacyMeasureMetric],
    clock: Clock,
) -> LegacyMeasureMetricReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        # Closed records count too.
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.effective_volume()
        counts[key] = counts.get(key, 0) + 1
    return LegacyMeasureMetricReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class LegacyMeasureMetricDesk:
    """Moves legacy measure metrics through their life cycle and keeps a journal of what it did."""

    store: LegacyMeasureMetricStore
    validator: LegacyMeasureMetricValidator
    clock: Clock
    journal: list[str]

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def submit(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"legacy measure metric {code} not found")
        self.validator.require_valid(item)
        item.move_to(LegacyMeasureMetricStatus.IN_REVIEW)
        self.store.save(item)
        self._note(f"{code} is in review")

    def close(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"legacy measure metric {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(LegacyMeasureMetricStatus.ARCHIVED)
        self.store.save(item)
        self._note(f"{code} is archived: {reason}")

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


def new_legacy_measure_metric_desk(store: LegacyMeasureMetricStore, clock: Clock) -> LegacyMeasureMetricDesk:
    return LegacyMeasureMetricDesk(
        store=store,
        validator=default_legacy_measure_metric_validator(),
        clock=clock,
        journal=[],
    )


def normalize_legacy_measure_metric_code(code: str) -> str:
    """Puts a legacy measure metric code in its canonical LMM- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("LMM-"):
        return clean
    return f"LMM-{clean.replace(' ', '-')}"


def merge_legacy_measure_metric_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def legacy_measure_metric_bucket(value: float) -> str:
    lower = round_to(value - 2.5, 5.0)
    return f"{lower}-{lower + 5.0}"


def legacy_measure_metric_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 60:
        return 0
    return span // 86400

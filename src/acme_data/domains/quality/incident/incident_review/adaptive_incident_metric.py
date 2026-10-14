"""Adaptive incident metrics: the record, its validation rules, stores, views, reports, workflow, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take, unique_strings
from acme_data.kit.numbers import percent
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class AdaptiveIncidentMetricStatus(StrEnum):
    """Where a adaptive incident metric is in its life cycle."""

    REQUESTED = "requested"
    GRANTED = "granted"
    REVOKED = "revoked"
    EXPIRED = "expired"


@dataclass
class AdaptiveIncidentMetric:
    """A adaptive incident metric as the incident team keeps it."""

    code: str
    label: str
    dataset_id: str
    owner_id: str
    freshness_hours: int
    margin: float
    status: AdaptiveIncidentMetricStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case AdaptiveIncidentMetricStatus.EXPIRED:
                return True
        return False

    def can_move_to(self, next_: AdaptiveIncidentMetricStatus) -> bool:
        match self.status:
            case AdaptiveIncidentMetricStatus.REQUESTED:
                return next_ == AdaptiveIncidentMetricStatus.EXPIRED
            case AdaptiveIncidentMetricStatus.GRANTED:
                match next_:
                    case AdaptiveIncidentMetricStatus.REVOKED | AdaptiveIncidentMetricStatus.EXPIRED:
                        return True
                return False
            case AdaptiveIncidentMetricStatus.REVOKED:
                return next_ == AdaptiveIncidentMetricStatus.EXPIRED
        return False

    def move_to(self, next_: AdaptiveIncidentMetricStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"adaptive incident metric {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{self.code} [{self.label}]"

    def effective_total(self) -> float:
        return round(float(self.freshness_hours) * self.margin, 2)

    def copy(self) -> AdaptiveIncidentMetric:
        return AdaptiveIncidentMetric(
            code=self.code,
            label=self.label,
            dataset_id=self.dataset_id,
            owner_id=self.owner_id,
            freshness_hours=self.freshness_hours,
            margin=self.margin,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.label)


def new_adaptive_incident_metric(code: str, label: str) -> AdaptiveIncidentMetric:
    """Starts a adaptive incident metric in status requested."""
    return AdaptiveIncidentMetric(
        code=code,
        label=label,
        dataset_id="",
        owner_id="",
        freshness_hours=0,
        margin=0.0,
        status=AdaptiveIncidentMetricStatus.REQUESTED,
    )


class AdaptiveIncidentMetricRule(Protocol):
    """A rule a adaptive incident metric must pass. Check returns its problems, or none."""

    def check(self, item: AdaptiveIncidentMetric) -> list[str]: ...


@dataclass
class AdaptiveIncidentMetricRequiredOwnerIdRule:
    message: str

    def check(self, item: AdaptiveIncidentMetric) -> list[str]:
        if item.owner_id.strip() == "":
            return [self.message]
        return []


@dataclass
class AdaptiveIncidentMetricOwnerIdLengthRule:
    max_length: int

    def check(self, item: AdaptiveIncidentMetric) -> list[str]:
        size = len(item.owner_id)
        if size > self.max_length:
            return [f"owner id is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class AdaptiveIncidentMetricRequiredDatasetIdRule:
    message: str

    def check(self, item: AdaptiveIncidentMetric) -> list[str]:
        if item.dataset_id.strip() == "":
            return [self.message]
        return []


@dataclass
class AdaptiveIncidentMetricMarginRangeRule:
    min: float
    max: float

    def check(self, item: AdaptiveIncidentMetric) -> list[str]:
        value = item.margin
        if value < self.min or value > self.max:
            return [f"margin {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class AdaptiveIncidentMetricValidator:
    """Runs every rule of a adaptive incident metric."""

    rules: list[AdaptiveIncidentMetricRule]

    def validate(self, item: AdaptiveIncidentMetric) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: AdaptiveIncidentMetric) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[AdaptiveIncidentMetric]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_adaptive_incident_metric_validator() -> AdaptiveIncidentMetricValidator:
    return AdaptiveIncidentMetricValidator(
        rules=[AdaptiveIncidentMetricRequiredOwnerIdRule(message="adaptive incident metric needs this field"), AdaptiveIncidentMetricOwnerIdLengthRule(max_length=16), AdaptiveIncidentMetricRequiredDatasetIdRule(message="adaptive incident metric needs this field"), AdaptiveIncidentMetricMarginRangeRule(min=2.7, max=1780.4)],
    )


class AdaptiveIncidentMetricStore(Protocol):
    """Keeps adaptive incident metrics by code."""

    def find(self, code: str) -> AdaptiveIncidentMetric | None: ...

    def save(self, item: AdaptiveIncidentMetric) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[AdaptiveIncidentMetric]: ...


@dataclass
class MemoryAdaptiveIncidentMetricStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, AdaptiveIncidentMetric]
    order: list[str]

    def find(self, code: str) -> AdaptiveIncidentMetric | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: AdaptiveIncidentMetric) -> None:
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

    def list(self) -> list[AdaptiveIncidentMetric]:
        out: list[AdaptiveIncidentMetric] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_adaptive_incident_metric_store() -> AdaptiveIncidentMetricStore:
    return MemoryAdaptiveIncidentMetricStore(items={}, order=[])


@dataclass
class CachedAdaptiveIncidentMetricStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryAdaptiveIncidentMetricStore
    entries: dict[str, AdaptiveIncidentMetric]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> AdaptiveIncidentMetric | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> AdaptiveIncidentMetric | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: AdaptiveIncidentMetric) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[AdaptiveIncidentMetric]:
        return self.inner.list()


def new_cached_adaptive_incident_metric_store(
    inner: MemoryAdaptiveIncidentMetricStore,
    ttl: int,
    clock: Clock,
) -> AdaptiveIncidentMetricStore:
    return CachedAdaptiveIncidentMetricStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class AdaptiveIncidentMetricQuery:
    """Selects adaptive incident metrics. Empty fields match all."""

    label: str
    min_margin: float
    statuses: list[str]
    limit: int

    def matches(self, item: AdaptiveIncidentMetric) -> bool:
        if self.label != "" and normalize(item.label) != normalize(self.label):
            return False
        if item.margin < self.min_margin:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[AdaptiveIncidentMetric]) -> list[AdaptiveIncidentMetric]:
        matched: list[AdaptiveIncidentMetric] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_adaptive_incident_metrics(
    store: AdaptiveIncidentMetricStore,
    query: AdaptiveIncidentMetricQuery,
) -> list[AdaptiveIncidentMetric]:
    return query.apply(store.list())


@dataclass
class AdaptiveIncidentMetricView:
    """How screens and exports show a adaptive incident metric."""

    code_text: str
    label: str
    dataset_id_text: str
    owner_id: str
    freshness_hours: str
    margin: str
    status_label: str


def to_adaptive_incident_metric_view(item: AdaptiveIncidentMetric) -> AdaptiveIncidentMetricView:
    return AdaptiveIncidentMetricView(
        code_text=item.code,
        label=item.label,
        dataset_id_text=item.dataset_id,
        owner_id=item.owner_id,
        freshness_hours=str(item.freshness_hours),
        margin=format(item.margin, ".2f"),
        status_label=f"{item.status}".upper(),
    )


def to_adaptive_incident_metric_views(items: list[AdaptiveIncidentMetric]) -> list[AdaptiveIncidentMetricView]:
    views: list[AdaptiveIncidentMetricView] = []
    for item in items:
        views.append(to_adaptive_incident_metric_view(item))
    return views


def sum_adaptive_incident_metric_view(view: AdaptiveIncidentMetricView) -> float:
    parsed_freshness_hours = int(view.freshness_hours)
    parsed_margin = float(view.margin)
    return float(parsed_freshness_hours) + parsed_margin


@dataclass
class AdaptiveIncidentMetricReport:
    """Totals of adaptive incident metrics by label."""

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


def build_adaptive_incident_metric_report(
    title: str,
    items: list[AdaptiveIncidentMetric],
    clock: Clock,
) -> AdaptiveIncidentMetricReport:
    groups: dict[str, list[AdaptiveIncidentMetric]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[AdaptiveIncidentMetric] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.effective_total()), 2)
        counts[key] = len(members)
    return AdaptiveIncidentMetricReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class AdaptiveIncidentMetricCoordinator:
    """Moves adaptive incident metrics through their life cycle and keeps a journal of what it did."""

    store: AdaptiveIncidentMetricStore
    validator: AdaptiveIncidentMetricValidator
    clock: Clock
    journal: list[str]

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def start(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"adaptive incident metric {code} not found")
        self.validator.require_valid(item)
        item.move_to(AdaptiveIncidentMetricStatus.GRANTED)
        self.store.save(item)
        self._note(f"{code} is granted")

    def settle(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"adaptive incident metric {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(AdaptiveIncidentMetricStatus.EXPIRED)
        self.store.save(item)
        self._note(f"{code} is expired: {reason}")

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


def new_adaptive_incident_metric_coordinator(
    store: AdaptiveIncidentMetricStore,
    clock: Clock,
) -> AdaptiveIncidentMetricCoordinator:
    return AdaptiveIncidentMetricCoordinator(
        store=store,
        validator=default_adaptive_incident_metric_validator(),
        clock=clock,
        journal=[],
    )


def classify_adaptive_incident_metric(score: float) -> str:
    """Names the band a adaptive incident metric score falls in."""
    if score < 30.1:
        return "medium"
    if score < 32.7:
        return "ok"
    if score < 93.2:
        return "low"
    return "high"


def merge_adaptive_incident_metric_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def normalize_adaptive_incident_metric_code(code: str) -> str:
    """Puts a adaptive incident metric code in its canonical AIM- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("AIM-"):
        return clean
    return f"AIM-{clean.replace(' ', '-')}"

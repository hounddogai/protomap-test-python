"""Seasonal classification baselines: the record, its validation rules, stores, calculation, views, reports, workflow,
policies, and what it derives from other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.catalogops.certification.strict_certification_batch.pending_certification_assignment import (
    pending_certification_assignment_bucket,
)
from acme_data.domains.catalogops.certification.strict_certification_batch.regional_certification_agreement import (
    RegionalCertificationAgreement,
)
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take, unique_strings
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp, clamp_float, percent
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class SeasonalClassificationBaselineStatus(StrEnum):
    """Where a seasonal classification baseline is in its life cycle."""

    OPEN = "open"
    IN_REVIEW = "in_review"
    RESOLVED = "resolved"
    REOPENED = "reopened"
    ARCHIVED = "archived"


@dataclass
class SeasonalClassificationBaseline:
    """The record of a seasonal classification baseline and its current status."""

    code: str
    name: str
    active: bool
    owner_id: str
    schema_version: int
    window_days: int
    source: str
    accuracy: float
    currency: str
    status: SeasonalClassificationBaselineStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case SeasonalClassificationBaselineStatus.ARCHIVED:
                return True
        return False

    def can_move_to(self, next_: SeasonalClassificationBaselineStatus) -> bool:
        match self.status:
            case SeasonalClassificationBaselineStatus.OPEN:
                return next_ == SeasonalClassificationBaselineStatus.ARCHIVED
            case SeasonalClassificationBaselineStatus.IN_REVIEW:
                return next_ == SeasonalClassificationBaselineStatus.RESOLVED or next_ == SeasonalClassificationBaselineStatus.REOPENED
            case SeasonalClassificationBaselineStatus.RESOLVED:
                match next_:
                    case SeasonalClassificationBaselineStatus.REOPENED | SeasonalClassificationBaselineStatus.ARCHIVED:
                        return True
                return False
            case SeasonalClassificationBaselineStatus.REOPENED:
                match next_:
                    case SeasonalClassificationBaselineStatus.ARCHIVED:
                        return True
                return False
        return False

    def move_to(self, next_: SeasonalClassificationBaselineStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"seasonal classification baseline {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.schema_version += 1

    def label(self) -> str:
        return f"{'seasonal classification baseline'} {self.code}"

    def effective_load(self) -> float:
        return round(self.accuracy - float(self.schema_version), 2)

    def copy(self) -> SeasonalClassificationBaseline:
        return SeasonalClassificationBaseline(
            code=self.code,
            name=self.name,
            active=self.active,
            owner_id=self.owner_id,
            schema_version=self.schema_version,
            window_days=self.window_days,
            source=self.source,
            accuracy=self.accuracy,
            currency=self.currency,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.source)


def new_seasonal_classification_baseline(code: str, name: str) -> SeasonalClassificationBaseline:
    """Starts a seasonal classification baseline in status open."""
    return SeasonalClassificationBaseline(
        code=code,
        name=name,
        active=False,
        owner_id="",
        schema_version=0,
        window_days=0,
        source="",
        accuracy=0.0,
        currency="",
        status=SeasonalClassificationBaselineStatus.OPEN,
    )


class SeasonalClassificationBaselineRule(Protocol):
    """A rule a seasonal classification baseline must pass. Check returns its problems, or none."""

    def check(self, item: SeasonalClassificationBaseline) -> list[str]: ...


@dataclass
class SeasonalClassificationBaselineActiveGuardRule:
    limit: int

    def check(self, item: SeasonalClassificationBaseline) -> list[str]:
        if item.active and item.schema_version > self.limit:
            return [f"schema version {item.schema_version} exceeds {self.limit} while active"]
        return []


@dataclass
class SeasonalClassificationBaselineRequiredSourceRule:
    message: str

    def check(self, item: SeasonalClassificationBaseline) -> list[str]:
        if item.source.strip() == "":
            return [self.message]
        return []


@dataclass
class SeasonalClassificationBaselineSourceLengthRule:
    max_length: int

    def check(self, item: SeasonalClassificationBaseline) -> list[str]:
        size = len(item.source)
        if size > self.max_length:
            return [f"source is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class SeasonalClassificationBaselineRequiredCodeRule:
    message: str

    def check(self, item: SeasonalClassificationBaseline) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class SeasonalClassificationBaselineAllowedNameRule:
    allowed: list[str]

    def check(self, item: SeasonalClassificationBaseline) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.name) in self.allowed:
            return [f"name {item.name} is too long"]
        return []


@dataclass
class SeasonalClassificationBaselineRequiredNameRule:
    message: str

    def check(self, item: SeasonalClassificationBaseline) -> list[str]:
        if item.name.strip() == "":
            return [self.message]
        return []


@dataclass
class SeasonalClassificationBaselineValidator:
    """Runs every rule of a seasonal classification baseline."""

    rules: list[SeasonalClassificationBaselineRule]

    def validate(self, item: SeasonalClassificationBaseline) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: SeasonalClassificationBaseline) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[SeasonalClassificationBaseline]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_seasonal_classification_baseline_validator() -> SeasonalClassificationBaselineValidator:
    return SeasonalClassificationBaselineValidator(
        rules=[SeasonalClassificationBaselineActiveGuardRule(limit=120), SeasonalClassificationBaselineRequiredSourceRule(message="seasonal classification baseline needs this field"), SeasonalClassificationBaselineSourceLengthRule(max_length=255), SeasonalClassificationBaselineRequiredCodeRule(message="seasonal classification baseline needs a value"), SeasonalClassificationBaselineAllowedNameRule(allowed=["default"]), SeasonalClassificationBaselineRequiredNameRule(message="seasonal classification baseline needs an entry")],
    )


class SeasonalClassificationBaselineStore(Protocol):
    """Keeps seasonal classification baselines by code."""

    def find(self, code: str) -> SeasonalClassificationBaseline | None: ...

    def save(self, item: SeasonalClassificationBaseline) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[SeasonalClassificationBaseline]: ...


@dataclass
class MemorySeasonalClassificationBaselineStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, SeasonalClassificationBaseline]
    order: list[str]

    def find(self, code: str) -> SeasonalClassificationBaseline | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: SeasonalClassificationBaseline) -> None:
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

    def list(self) -> list[SeasonalClassificationBaseline]:
        out: list[SeasonalClassificationBaseline] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_seasonal_classification_baseline_store() -> SeasonalClassificationBaselineStore:
    return MemorySeasonalClassificationBaselineStore(items={}, order=[])


@dataclass
class CachedSeasonalClassificationBaselineStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemorySeasonalClassificationBaselineStore
    entries: dict[str, SeasonalClassificationBaseline]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> SeasonalClassificationBaseline | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> SeasonalClassificationBaseline | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: SeasonalClassificationBaseline) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[SeasonalClassificationBaseline]:
        return self.inner.list()


def new_cached_seasonal_classification_baseline_store(
    inner: MemorySeasonalClassificationBaselineStore,
    ttl: int,
    clock: Clock,
) -> SeasonalClassificationBaselineStore:
    return CachedSeasonalClassificationBaselineStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class SeasonalClassificationBaselineQuery:
    """Selects seasonal classification baselines. Empty fields match all."""

    source: str
    min_accuracy: float
    statuses: list[str]
    limit: int

    def matches(self, item: SeasonalClassificationBaseline) -> bool:
        if self.source != "" and normalize(item.source) != normalize(self.source):
            return False
        if item.accuracy < self.min_accuracy:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[SeasonalClassificationBaseline]) -> list[SeasonalClassificationBaseline]:
        matched: list[SeasonalClassificationBaseline] = filter_items(
            items,
            lambda candidate: self.matches(candidate),
        )
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_seasonal_classification_baselines(
    store: SeasonalClassificationBaselineStore,
    query: SeasonalClassificationBaselineQuery,
) -> list[SeasonalClassificationBaseline]:
    return query.apply(store.list())


class SeasonalClassificationBaselineStep(Protocol):
    """One step of the seasonal classification baseline calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: SeasonalClassificationBaseline, value: float) -> float: ...


@dataclass
class PercentSeasonalClassificationBaselineAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: SeasonalClassificationBaseline, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class SeasonalClassificationBaselineWindowDaysOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus window days times {self.weight}"

    def adjust(self, item: SeasonalClassificationBaseline, value: float) -> float:
        return value + float(item.window_days) * self.weight


@dataclass
class FlaggedSeasonalClassificationBaselineAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: SeasonalClassificationBaseline, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class CapSeasonalClassificationBaselineAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: SeasonalClassificationBaseline, value: float) -> float:
        return min(value, self.cap)


@dataclass
class SeasonalClassificationBaselineEngine:
    """Runs the seasonal classification baseline steps in order and keeps a trace of each."""

    steps: list[SeasonalClassificationBaselineStep]
    trace: list[str]
    floor: float
    ceiling: float

    def price(self, item: SeasonalClassificationBaseline) -> float:
        current = item.effective_load()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[SeasonalClassificationBaseline]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.price(item)
        return results


def default_seasonal_classification_baseline_engine(flags: Registry) -> SeasonalClassificationBaselineEngine:
    return SeasonalClassificationBaselineEngine(
        steps=[PercentSeasonalClassificationBaselineAdjuster(percent=-11.5), SeasonalClassificationBaselineWindowDaysOffsetAdjuster(weight=0.43), FlaggedSeasonalClassificationBaselineAdjuster(flags=flags, flag="seasonal-classification-baseline-lenient", percent=8.1), CapSeasonalClassificationBaselineAdjuster(cap=19421.0)],
        trace=[],
        floor=4.5,
        ceiling=83592.7,
    )


@dataclass
class SeasonalClassificationBaselineView:
    """How screens and exports show a seasonal classification baseline."""

    code: str
    name: str
    active: str
    owner_id: str
    schema_version: str
    window_days_text: str
    source: str
    accuracy: str
    currency_text: str
    status_label: str


def to_seasonal_classification_baseline_view(
    item: SeasonalClassificationBaseline,
) -> SeasonalClassificationBaselineView:
    return SeasonalClassificationBaselineView(
        code=truncate(item.code, 40),
        name=item.name,
        active=f"{item.active}",
        owner_id=item.owner_id,
        schema_version=str(item.schema_version),
        window_days_text=str(item.window_days),
        source=item.source,
        accuracy=format(item.accuracy, ".2f"),
        currency_text=item.currency,
        status_label=f"{item.status}".upper(),
    )


def to_seasonal_classification_baseline_views(
    items: list[SeasonalClassificationBaseline],
) -> list[SeasonalClassificationBaselineView]:
    views: list[SeasonalClassificationBaselineView] = []
    for item in items:
        views.append(to_seasonal_classification_baseline_view(item))
    return views


def sum_seasonal_classification_baseline_view(view: SeasonalClassificationBaselineView) -> float:
    parsed_schema_version = int(view.schema_version)
    parsed_window_days = int(view.window_days_text)
    parsed_accuracy = float(view.accuracy)
    return float(parsed_schema_version) + float(parsed_window_days) + parsed_accuracy


@dataclass
class SeasonalClassificationBaselineReport:
    """Totals of seasonal classification baselines by source."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["source", "count", "total", "share"])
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


def build_seasonal_classification_baseline_report(
    title: str,
    items: list[SeasonalClassificationBaseline],
    clock: Clock,
) -> SeasonalClassificationBaselineReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        if item.is_terminal():
            continue
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.effective_load()
        counts[key] = counts.get(key, 0) + 1
    return SeasonalClassificationBaselineReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class SeasonalClassificationBaselineCoordinator:
    """Moves seasonal classification baselines through their life cycle and keeps a journal of what it did."""

    store: SeasonalClassificationBaselineStore
    validator: SeasonalClassificationBaselineValidator
    clock: Clock
    journal: list[str]
    engine: SeasonalClassificationBaselineEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def submit(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"seasonal classification baseline {code} not found")
        self.validator.require_valid(item)
        item.move_to(SeasonalClassificationBaselineStatus.IN_REVIEW)
        self.store.save(item)
        self._note(f"{code} is in review")

    def complete(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"seasonal classification baseline {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(SeasonalClassificationBaselineStatus.ARCHIVED)
        self.store.save(item)
        self._note(f"{code} is archived: {reason}")

    def evaluate(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"seasonal classification baseline {code} not found")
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


def new_seasonal_classification_baseline_coordinator(
    store: SeasonalClassificationBaselineStore,
    clock: Clock,
    flags: Registry,
) -> SeasonalClassificationBaselineCoordinator:
    return SeasonalClassificationBaselineCoordinator(
        store=store,
        validator=default_seasonal_classification_baseline_validator(),
        clock=clock,
        journal=[],
        engine=default_seasonal_classification_baseline_engine(flags),
    )


def seasonal_classification_baseline_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 9)) * 1.68
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def seasonal_classification_baseline_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 57754.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 57754.0:
            break
        spent += amount
        accepted += 1
    return accepted


def merge_seasonal_classification_baseline_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def summarize_regional_certification_agreements_for_baseline(
    items: list[RegionalCertificationAgreement],
) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.net_volume()
    return totals


def derive_seasonal_classification_baselines_from_agreement(
    items: list[RegionalCertificationAgreement],
) -> list[SeasonalClassificationBaseline]:
    out: list[SeasonalClassificationBaseline] = []
    for item in items:
        derived = new_seasonal_classification_baseline(item.code + "-plan", item.label())
        out.append(derived)
    return out


def derive_seasonal_classification_baseline(item: SeasonalClassificationBaseline) -> str:
    return pending_certification_assignment_bucket(item.effective_load())

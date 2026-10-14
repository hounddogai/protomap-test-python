"""Seasonal export preferences: the record, its validation rules, stores, calculation, reports, workflow, policies, and
what it derives from other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.notebooks.export_item.template.export_variance import ExportVariance, export_variance_bucket
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take
from acme_data.kit.numbers import percent
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class SeasonalExportPreferenceStatus(StrEnum):
    """Where a seasonal export preference is in its life cycle."""

    CREATED = "created"
    VALIDATED = "validated"
    PUBLISHED = "published"
    RETIRED = "retired"


@dataclass
class SeasonalExportPreference:
    """The record of a seasonal export preference and its current status."""

    code: str
    title: str
    rate: float
    contact_email: str
    floor_value: float
    bytes_scanned: int
    source: str
    quantity: int
    status: SeasonalExportPreferenceStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case SeasonalExportPreferenceStatus.RETIRED:
                return True
        return False

    def can_move_to(self, next_: SeasonalExportPreferenceStatus) -> bool:
        match self.status:
            case SeasonalExportPreferenceStatus.CREATED:
                match next_:
                    case SeasonalExportPreferenceStatus.PUBLISHED | SeasonalExportPreferenceStatus.RETIRED:
                        return True
                return False
            case SeasonalExportPreferenceStatus.VALIDATED:
                match next_:
                    case SeasonalExportPreferenceStatus.PUBLISHED | SeasonalExportPreferenceStatus.RETIRED:
                        return True
                return False
            case SeasonalExportPreferenceStatus.PUBLISHED:
                match next_:
                    case SeasonalExportPreferenceStatus.RETIRED:
                        return True
                return False
        return False

    def move_to(self, next_: SeasonalExportPreferenceStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"seasonal export preference {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code}: {self.title}"

    def effective_volume(self) -> float:
        return round(self.rate - float(self.quantity), 2)

    def copy(self) -> SeasonalExportPreference:
        return SeasonalExportPreference(
            code=self.code,
            title=self.title,
            rate=self.rate,
            contact_email=self.contact_email,
            floor_value=self.floor_value,
            bytes_scanned=self.bytes_scanned,
            source=self.source,
            quantity=self.quantity,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.source)


def new_seasonal_export_preference(code: str, title: str) -> SeasonalExportPreference:
    """Starts a seasonal export preference in status created."""
    return SeasonalExportPreference(
        code=code,
        title=title,
        rate=0.0,
        contact_email="",
        floor_value=0.0,
        bytes_scanned=0,
        source="",
        quantity=0,
        status=SeasonalExportPreferenceStatus.CREATED,
    )


class SeasonalExportPreferenceRule(Protocol):
    """A rule a seasonal export preference must pass. Check returns its problems, or none."""

    def check(self, item: SeasonalExportPreference) -> list[str]: ...


@dataclass
class SeasonalExportPreferenceRequiredSourceRule:
    message: str

    def check(self, item: SeasonalExportPreference) -> list[str]:
        if item.source.strip() == "":
            return [self.message]
        return []


@dataclass
class SeasonalExportPreferenceQuantityRangeRule:
    min: int
    max: int

    def check(self, item: SeasonalExportPreference) -> list[str]:
        value = item.quantity
        problems: list[str] = []
        if value < self.min:
            problems.append(f"quantity {value} is below {self.min}")
        if value > self.max:
            problems.append(f"quantity {value} is above {self.max}")
        return problems


@dataclass
class SeasonalExportPreferenceSourceLengthRule:
    max_length: int

    def check(self, item: SeasonalExportPreference) -> list[str]:
        size = len(item.source)
        if size > self.max_length:
            return [f"source is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class SeasonalExportPreferenceValidator:
    """Runs every rule of a seasonal export preference."""

    rules: list[SeasonalExportPreferenceRule]

    def validate(self, item: SeasonalExportPreference) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: SeasonalExportPreference) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[SeasonalExportPreference]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_seasonal_export_preference_validator() -> SeasonalExportPreferenceValidator:
    return SeasonalExportPreferenceValidator(
        rules=[SeasonalExportPreferenceRequiredSourceRule(message="seasonal export preference needs an entry"), SeasonalExportPreferenceQuantityRangeRule(min=16, max=255), SeasonalExportPreferenceSourceLengthRule(max_length=3600)],
    )


class SeasonalExportPreferenceStore(Protocol):
    """Keeps seasonal export preferences by code."""

    def find(self, code: str) -> SeasonalExportPreference | None: ...

    def save(self, item: SeasonalExportPreference) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[SeasonalExportPreference]: ...


@dataclass
class MemorySeasonalExportPreferenceStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, SeasonalExportPreference]
    order: list[str]

    def find(self, code: str) -> SeasonalExportPreference | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: SeasonalExportPreference) -> None:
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

    def list(self) -> list[SeasonalExportPreference]:
        out: list[SeasonalExportPreference] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_seasonal_export_preference_store() -> SeasonalExportPreferenceStore:
    return MemorySeasonalExportPreferenceStore(items={}, order=[])


@dataclass
class CachedSeasonalExportPreferenceStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemorySeasonalExportPreferenceStore
    entries: dict[str, SeasonalExportPreference]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> SeasonalExportPreference | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> SeasonalExportPreference | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: SeasonalExportPreference) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[SeasonalExportPreference]:
        return self.inner.list()


def new_cached_seasonal_export_preference_store(
    inner: MemorySeasonalExportPreferenceStore,
    ttl: int,
    clock: Clock,
) -> SeasonalExportPreferenceStore:
    return CachedSeasonalExportPreferenceStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class SeasonalExportPreferenceQuery:
    """Selects seasonal export preferences. Empty fields match all."""

    source: str
    min_floor_value: float
    statuses: list[str]
    limit: int

    def matches(self, item: SeasonalExportPreference) -> bool:
        if self.source != "" and normalize(item.source) != normalize(self.source):
            return False
        if item.floor_value < self.min_floor_value:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[SeasonalExportPreference]) -> list[SeasonalExportPreference]:
        matched: list[SeasonalExportPreference] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_seasonal_export_preferences(
    store: SeasonalExportPreferenceStore,
    query: SeasonalExportPreferenceQuery,
) -> list[SeasonalExportPreference]:
    return query.apply(store.list())


class SeasonalExportPreferenceModifier(Protocol):
    """One step of the seasonal export preference calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: SeasonalExportPreference, value: float) -> float: ...


@dataclass
class TieredSeasonalExportPreferenceAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: SeasonalExportPreference, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class CapSeasonalExportPreferenceAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: SeasonalExportPreference, value: float) -> float:
        return min(value, self.cap)


@dataclass
class SourceSeasonalExportPreferenceAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by source"

    def adjust(self, item: SeasonalExportPreference, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class PercentSeasonalExportPreferenceAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: SeasonalExportPreference, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class MinimumSeasonalExportPreferenceAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: SeasonalExportPreference, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class SeasonalExportPreferenceEngine:
    """Runs the seasonal export preference steps in order and keeps a trace of each."""

    steps: list[SeasonalExportPreferenceModifier]
    trace: list[str]
    floor: float
    ceiling: float

    def price(self, item: SeasonalExportPreference) -> float:
        current = item.effective_volume()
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

    def evaluate_all(self, items: list[SeasonalExportPreference]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.price(item)
        return results


def default_seasonal_export_preference_engine() -> SeasonalExportPreferenceEngine:
    return SeasonalExportPreferenceEngine(
        steps=[TieredSeasonalExportPreferenceAdjuster(bounds=[795.0, 1250.0, 5527.0], rates=[1.02, 1.19, 1.03]), CapSeasonalExportPreferenceAdjuster(cap=29290.0), SourceSeasonalExportPreferenceAdjuster(factors={"west": 0.76}), PercentSeasonalExportPreferenceAdjuster(percent=-7.7), MinimumSeasonalExportPreferenceAdjuster(minimum=48.5)],
        trace=[],
        floor=4.1,
        ceiling=48778.1,
    )


@dataclass
class SeasonalExportPreferenceReport:
    """Totals of seasonal export preferences by source."""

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


def build_seasonal_export_preference_report(
    title: str,
    items: list[SeasonalExportPreference],
    clock: Clock,
) -> SeasonalExportPreferenceReport:
    groups: dict[str, list[SeasonalExportPreference]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[SeasonalExportPreference] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.effective_volume()), 2)
        counts[key] = len(members)
    return SeasonalExportPreferenceReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class SeasonalExportPreferenceDesk:
    """Moves seasonal export preferences through their life cycle and keeps a journal of what it did."""

    store: SeasonalExportPreferenceStore
    validator: SeasonalExportPreferenceValidator
    clock: Clock
    journal: list[str]
    engine: SeasonalExportPreferenceEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def start(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"seasonal export preference {code} not found")
        self.validator.require_valid(item)
        item.move_to(SeasonalExportPreferenceStatus.VALIDATED)
        self.store.save(item)
        self._note(f"{code} is validated")

    def close(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"seasonal export preference {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(SeasonalExportPreferenceStatus.RETIRED)
        self.store.save(item)
        self._note(f"{code} is retired: {reason}")

    def evaluate(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"seasonal export preference {code} not found")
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


def new_seasonal_export_preference_desk(
    store: SeasonalExportPreferenceStore,
    clock: Clock,
) -> SeasonalExportPreferenceDesk:
    return SeasonalExportPreferenceDesk(
        store=store,
        validator=default_seasonal_export_preference_validator(),
        clock=clock,
        journal=[],
        engine=default_seasonal_export_preference_engine(),
    )


def classify_seasonal_export_preference(score: float) -> str:
    """Names the band a seasonal export preference score falls in."""
    if score < 13.1:
        return "ok"
    if score < 13.9:
        return "high"
    return "minimal"


def probe_seasonal_export_preference() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("seasonal-export-preference")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 5)
    except ValueError:
        return -1
    calls += used
    return calls


def normalize_seasonal_export_preference_code(code: str) -> str:
    """Puts a seasonal export preference code in its canonical SEP- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("SEP-"):
        return clean
    return f"SEP-{clean.replace(' ', '-')}"


def summarize_export_variances_for_preference(items: list[ExportVariance]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.net_exposure()
    return totals


def derive_seasonal_export_preferences_from_variance(items: list[ExportVariance]) -> list[SeasonalExportPreference]:
    out: list[SeasonalExportPreference] = []
    for item in items:
        derived = new_seasonal_export_preference(item.code + "-copy", item.label())
        out.append(derived)
    return out


def project_seasonal_export_preference(item: SeasonalExportPreference) -> str:
    return export_variance_bucket(item.effective_volume())

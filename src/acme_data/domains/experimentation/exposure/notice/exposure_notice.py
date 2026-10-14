"""Exposure notices: the record, its validation rules, stores, calculation, views, reports, workflow, policies, and
what it derives from other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.experimentation.analysis.analysis_manifest.legacy_analysis_manifest import (
    LegacyAnalysisManifest,
    normalize_legacy_analysis_manifest_code,
)
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take
from acme_data.kit.numbers import clamp_float, percent, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class ExposureNoticeStatus(StrEnum):
    """Where a exposure notice is in its life cycle."""

    CREATED = "created"
    VALIDATED = "validated"
    PUBLISHED = "published"
    RETIRED = "retired"


@dataclass
class ExposureNotice:
    """A exposure notice. Its code is unique within a tenant."""

    code: str
    name: str
    schema_version: int
    unit: str
    archived: bool
    status: ExposureNoticeStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ExposureNoticeStatus.RETIRED:
                return True
        return False

    def can_move_to(self, next_: ExposureNoticeStatus) -> bool:
        match self.status:
            case ExposureNoticeStatus.CREATED:
                return next_ == ExposureNoticeStatus.VALIDATED or next_ == ExposureNoticeStatus.RETIRED
            case ExposureNoticeStatus.VALIDATED:
                match next_:
                    case ExposureNoticeStatus.PUBLISHED | ExposureNoticeStatus.RETIRED:
                        return True
                return False
            case ExposureNoticeStatus.PUBLISHED:
                match next_:
                    case ExposureNoticeStatus.RETIRED:
                        return True
                return False
        return False

    def move_to(self, next_: ExposureNoticeStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"exposure notice {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.schema_version += 1

    def label(self) -> str:
        return f"{self.code}: {self.name}"

    def measured_value(self) -> float:
        return float(self.schema_version)

    def copy(self) -> ExposureNotice:
        return ExposureNotice(
            code=self.code,
            name=self.name,
            schema_version=self.schema_version,
            unit=self.unit,
            archived=self.archived,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.unit)


def new_exposure_notice(code: str, name: str) -> ExposureNotice:
    """Starts a exposure notice in status created."""
    return ExposureNotice(
        code=code,
        name=name,
        schema_version=0,
        unit="",
        archived=False,
        status=ExposureNoticeStatus.CREATED,
    )


class ExposureNoticeRule(Protocol):
    """A rule a exposure notice must pass. Check returns its problems, or none."""

    def check(self, item: ExposureNotice) -> list[str]: ...


@dataclass
class ExposureNoticeUnitLengthRule:
    max_length: int

    def check(self, item: ExposureNotice) -> list[str]:
        size = len(item.unit)
        if size > self.max_length:
            return [f"unit is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ExposureNoticeArchivedGuardRule:
    limit: int

    def check(self, item: ExposureNotice) -> list[str]:
        if item.archived and item.schema_version > self.limit:
            return [f"schema version {item.schema_version} exceeds {self.limit} while archived"]
        return []


@dataclass
class ExposureNoticeCodePrefixRule:
    prefix: str

    def check(self, item: ExposureNotice) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class ExposureNoticeValidator:
    """Runs every rule of a exposure notice."""

    rules: list[ExposureNoticeRule]

    def validate(self, item: ExposureNotice) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: ExposureNotice) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[ExposureNotice]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_exposure_notice_validator() -> ExposureNoticeValidator:
    return ExposureNoticeValidator(
        rules=[ExposureNoticeUnitLengthRule(max_length=32), ExposureNoticeArchivedGuardRule(limit=1000), ExposureNoticeCodePrefixRule(prefix="REF")],
    )


class ExposureNoticeStore(Protocol):
    """Keeps exposure notices by code."""

    def find(self, code: str) -> ExposureNotice | None: ...

    def save(self, item: ExposureNotice) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[ExposureNotice]: ...


@dataclass
class MemoryExposureNoticeStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, ExposureNotice]
    order: list[str]

    def find(self, code: str) -> ExposureNotice | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: ExposureNotice) -> None:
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

    def list(self) -> list[ExposureNotice]:
        out: list[ExposureNotice] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_exposure_notice_store() -> ExposureNoticeStore:
    return MemoryExposureNoticeStore(items={}, order=[])


@dataclass
class CachedExposureNoticeStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryExposureNoticeStore
    entries: dict[str, ExposureNotice]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> ExposureNotice | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> ExposureNotice | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: ExposureNotice) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[ExposureNotice]:
        return self.inner.list()


def new_cached_exposure_notice_store(
    inner: MemoryExposureNoticeStore,
    ttl: int,
    clock: Clock,
) -> ExposureNoticeStore:
    return CachedExposureNoticeStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class ExposureNoticeQuery:
    """Selects exposure notices. Empty fields match all."""

    unit: str
    min_schema_version: int
    statuses: list[str]
    limit: int

    def matches(self, item: ExposureNotice) -> bool:
        if self.unit != "" and normalize(item.unit) != normalize(self.unit):
            return False
        if item.schema_version < self.min_schema_version:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[ExposureNotice]) -> list[ExposureNotice]:
        matched: list[ExposureNotice] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_exposure_notices(store: ExposureNoticeStore, query: ExposureNoticeQuery) -> list[ExposureNotice]:
    return query.apply(store.list())


class ExposureNoticeFactor(Protocol):
    """One step of the exposure notice calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: ExposureNotice, value: float) -> float: ...


@dataclass
class PercentExposureNoticeAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: ExposureNotice, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class RoundingExposureNoticeAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: ExposureNotice, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class TieredExposureNoticeAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: ExposureNotice, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class UnitExposureNoticeAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by unit"

    def adjust(self, item: ExposureNotice, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class ExposureNoticeEngine:
    """Runs the exposure notice steps in order and keeps a trace of each."""

    steps: list[ExposureNoticeFactor]
    trace: list[str]
    floor: float
    ceiling: float

    def run(self, item: ExposureNotice) -> float:
        current = item.measured_value()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[ExposureNotice]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.run(item)
        return results


def default_exposure_notice_engine() -> ExposureNoticeEngine:
    return ExposureNoticeEngine(
        steps=[PercentExposureNoticeAdjuster(percent=-15.8), RoundingExposureNoticeAdjuster(step=0.05), TieredExposureNoticeAdjuster(bounds=[3155.0, 6066.0], rates=[0.93, 0.95]), UnitExposureNoticeAdjuster(factors={"online": 0.74, "retail": 1.06})],
        trace=[],
        floor=3.2,
        ceiling=28987.4,
    )


@dataclass
class ExposureNoticeView:
    """How screens and exports show a exposure notice."""

    code: str
    name: str
    schema_version: str
    unit: str
    archived: str
    status_label: str


def to_exposure_notice_view(item: ExposureNotice) -> ExposureNoticeView:
    return ExposureNoticeView(
        code=truncate(item.code, 120),
        name=item.name,
        schema_version=str(item.schema_version),
        unit=item.unit,
        archived=f"{item.archived}",
        status_label=f"{item.status}".upper(),
    )


def to_exposure_notice_views(items: list[ExposureNotice]) -> list[ExposureNoticeView]:
    views: list[ExposureNoticeView] = []
    for item in items:
        views.append(to_exposure_notice_view(item))
    return views


def sum_exposure_notice_view(view: ExposureNoticeView) -> float:
    parsed_schema_version = int(view.schema_version)
    return float(parsed_schema_version)


@dataclass
class ExposureNoticeReport:
    """Totals of exposure notices by unit."""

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


def build_exposure_notice_report(title: str, items: list[ExposureNotice], clock: Clock) -> ExposureNoticeReport:
    groups: dict[str, list[ExposureNotice]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[ExposureNotice] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.measured_value()), 2)
        counts[key] = len(members)
    return ExposureNoticeReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class ExposureNoticeCoordinator:
    """Moves exposure notices through their life cycle and keeps a journal of what it did."""

    store: ExposureNoticeStore
    validator: ExposureNoticeValidator
    clock: Clock
    journal: list[str]
    engine: ExposureNoticeEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def advance(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"exposure notice {code} not found")
        self.validator.require_valid(item)
        item.move_to(ExposureNoticeStatus.VALIDATED)
        self.store.save(item)
        self._note(f"{code} is validated")

    def close(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"exposure notice {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(ExposureNoticeStatus.RETIRED)
        self.store.save(item)
        self._note(f"{code} is retired: {reason}")

    def quote(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"exposure notice {code} not found")
        result = self.engine.run(item)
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


def new_exposure_notice_coordinator(store: ExposureNoticeStore, clock: Clock) -> ExposureNoticeCoordinator:
    return ExposureNoticeCoordinator(
        store=store,
        validator=default_exposure_notice_validator(),
        clock=clock,
        journal=[],
        engine=default_exposure_notice_engine(),
    )


def exposure_notice_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 62600.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 62600.0:
            break
        spent += amount
        accepted += 1
    return accepted


def classify_exposure_notice(score: float) -> str:
    """Names the band a exposure notice score falls in."""
    if score < 38.9:
        return "ok"
    if score < 46.8:
        return "high"
    if score < 86.9:
        return "elevated"
    return "low"


def probe_exposure_notice() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("exposure-notice")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 3)
    except ValueError:
        return -1
    calls += used
    return calls


def normalize_exposure_notice_code(code: str) -> str:
    """Puts a exposure notice code in its canonical EN- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("EN-"):
        return clean
    return f"EN-{clean.replace(' ', '-')}"


def summarize_legacy_analysis_manifests_for_notice(items: list[LegacyAnalysisManifest]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.adjusted_total()
    return totals


def derive_exposure_notices_from_manifest(items: list[LegacyAnalysisManifest]) -> list[ExposureNotice]:
    out: list[ExposureNotice] = []
    for item in items:
        derived = new_exposure_notice(item.code + "-plan", item.label())
        out.append(derived)
    return out


def split_exposure_notice(item: ExposureNotice) -> str:
    return normalize_legacy_analysis_manifest_code(item.code)

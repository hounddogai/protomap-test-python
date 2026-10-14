"""Consent estimates: the record, its validation rules, stores, views, reports, policies, and what it derives from
other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.governance.purpose.primary_purpose_forecast.global_purpose_exception import (
    GlobalPurposeException,
)
from acme_data.domains.governance.purpose.primary_purpose_forecast.manual_purpose_exception import (
    manual_purpose_exception_bucket,
)
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take
from acme_data.kit.numbers import clamp, percent
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class ConsentEstimateStatus(StrEnum):
    """Where a consent estimate is in its life cycle."""

    CREATED = "created"
    VALIDATED = "validated"
    PUBLISHED = "published"
    RETIRED = "retired"


@dataclass
class ConsentEstimate:
    """A consent estimate. Its code is unique within a tenant."""

    code: str
    name: str
    window_days: int
    schema_version: int
    checksum: str
    dataset_id: str
    score: float
    reviewer: str
    accuracy: float
    attempts: int
    status: ConsentEstimateStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ConsentEstimateStatus.RETIRED:
                return True
        return False

    def can_move_to(self, next_: ConsentEstimateStatus) -> bool:
        match self.status:
            case ConsentEstimateStatus.CREATED:
                match next_:
                    case ConsentEstimateStatus.VALIDATED:
                        return True
                return False
            case ConsentEstimateStatus.VALIDATED:
                return next_ == ConsentEstimateStatus.PUBLISHED or next_ == ConsentEstimateStatus.RETIRED
            case ConsentEstimateStatus.PUBLISHED:
                return next_ == ConsentEstimateStatus.RETIRED
        return False

    def move_to(self, next_: ConsentEstimateStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"consent estimate {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.schema_version += 1

    def label(self) -> str:
        return f"{self.code} [{self.name}]"

    def net_volume(self) -> float:
        return round(self.score - float(self.window_days), 2)

    def copy(self) -> ConsentEstimate:
        return ConsentEstimate(
            code=self.code,
            name=self.name,
            window_days=self.window_days,
            schema_version=self.schema_version,
            checksum=self.checksum,
            dataset_id=self.dataset_id,
            score=self.score,
            reviewer=self.reviewer,
            accuracy=self.accuracy,
            attempts=self.attempts,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.name)


def new_consent_estimate(code: str, name: str) -> ConsentEstimate:
    """Starts a consent estimate in status created."""
    return ConsentEstimate(
        code=code,
        name=name,
        window_days=0,
        schema_version=0,
        checksum="",
        dataset_id="",
        score=0.0,
        reviewer="",
        accuracy=0.0,
        attempts=0,
        status=ConsentEstimateStatus.CREATED,
    )


class ConsentEstimateRule(Protocol):
    """A rule a consent estimate must pass. Check returns its problems, or none."""

    def check(self, item: ConsentEstimate) -> list[str]: ...


@dataclass
class ConsentEstimateRequiredCodeRule:
    message: str

    def check(self, item: ConsentEstimate) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class ConsentEstimateRequiredNameRule:
    message: str

    def check(self, item: ConsentEstimate) -> list[str]:
        if item.name.strip() == "":
            return [self.message]
        return []


@dataclass
class ConsentEstimateRequiredChecksumRule:
    message: str

    def check(self, item: ConsentEstimate) -> list[str]:
        if item.checksum.strip() == "":
            return [self.message]
        return []


@dataclass
class ConsentEstimateAccuracyRangeRule:
    min: float
    max: float

    def check(self, item: ConsentEstimate) -> list[str]:
        value = item.accuracy
        if value < self.min or value > self.max:
            return [f"accuracy {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class ConsentEstimateNameLengthRule:
    max_length: int

    def check(self, item: ConsentEstimate) -> list[str]:
        size = len(item.name)
        if size > self.max_length:
            return [f"name is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ConsentEstimateValidator:
    """Runs every rule of a consent estimate."""

    rules: list[ConsentEstimateRule]

    def validate(self, item: ConsentEstimate) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: ConsentEstimate) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[ConsentEstimate]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_consent_estimate_validator() -> ConsentEstimateValidator:
    return ConsentEstimateValidator(
        rules=[ConsentEstimateRequiredCodeRule(message="consent estimate needs an entry"), ConsentEstimateRequiredNameRule(message="consent estimate needs an entry"), ConsentEstimateRequiredChecksumRule(message="consent estimate needs a value"), ConsentEstimateAccuracyRangeRule(min=2.5, max=2618.1), ConsentEstimateNameLengthRule(max_length=80)],
    )


class ConsentEstimateStore(Protocol):
    """Keeps consent estimates by code."""

    def find(self, code: str) -> ConsentEstimate | None: ...

    def save(self, item: ConsentEstimate) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[ConsentEstimate]: ...


@dataclass
class MemoryConsentEstimateStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, ConsentEstimate]
    order: list[str]

    def find(self, code: str) -> ConsentEstimate | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: ConsentEstimate) -> None:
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

    def list(self) -> list[ConsentEstimate]:
        out: list[ConsentEstimate] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_consent_estimate_store() -> ConsentEstimateStore:
    return MemoryConsentEstimateStore(items={}, order=[])


@dataclass
class CachedConsentEstimateStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryConsentEstimateStore
    entries: dict[str, ConsentEstimate]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> ConsentEstimate | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> ConsentEstimate | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: ConsentEstimate) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[ConsentEstimate]:
        return self.inner.list()


def new_cached_consent_estimate_store(
    inner: MemoryConsentEstimateStore,
    ttl: int,
    clock: Clock,
) -> ConsentEstimateStore:
    return CachedConsentEstimateStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class ConsentEstimateQuery:
    """Selects consent estimates. Empty fields match all."""

    name: str
    min_accuracy: float
    statuses: list[str]
    limit: int

    def matches(self, item: ConsentEstimate) -> bool:
        if self.name != "" and normalize(item.name) != normalize(self.name):
            return False
        if item.accuracy < self.min_accuracy:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[ConsentEstimate]) -> list[ConsentEstimate]:
        matched: list[ConsentEstimate] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_consent_estimates(store: ConsentEstimateStore, query: ConsentEstimateQuery) -> list[ConsentEstimate]:
    return query.apply(store.list())


@dataclass
class ConsentEstimateView:
    """How screens and exports show a consent estimate."""

    code_text: str
    name_text: str
    window_days: str
    schema_version: str
    checksum_text: str
    dataset_id: str
    score_text: str
    reviewer: str
    accuracy: str
    attempts: str
    status_label: str


def to_consent_estimate_view(item: ConsentEstimate) -> ConsentEstimateView:
    return ConsentEstimateView(
        code_text=item.code,
        name_text=item.name,
        window_days=str(item.window_days),
        schema_version=str(item.schema_version),
        checksum_text=item.checksum,
        dataset_id=item.dataset_id,
        score_text=format(item.score, ".2f"),
        reviewer=truncate(item.reviewer, 64),
        accuracy=format(item.accuracy, ".2f"),
        attempts=str(item.attempts),
        status_label=f"{item.status}".upper(),
    )


def to_consent_estimate_views(items: list[ConsentEstimate]) -> list[ConsentEstimateView]:
    views: list[ConsentEstimateView] = []
    for item in items:
        views.append(to_consent_estimate_view(item))
    return views


def sum_consent_estimate_view(view: ConsentEstimateView) -> float:
    parsed_window_days = int(view.window_days)
    parsed_schema_version = int(view.schema_version)
    parsed_score = float(view.score_text)
    return float(parsed_window_days) + float(parsed_schema_version) + parsed_score


@dataclass
class ConsentEstimateReport:
    """Totals of consent estimates by name."""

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


def build_consent_estimate_report(title: str, items: list[ConsentEstimate], clock: Clock) -> ConsentEstimateReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        if item.is_terminal():
            continue
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.net_volume()
        counts[key] = counts.get(key, 0) + 1
    return ConsentEstimateReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def consent_estimate_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 9)) * 2.62
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def consent_estimate_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 3600:
        return 0
    return span // 60


def probe_consent_estimate() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("consent-estimate")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 2)
    except ValueError:
        return -1
    calls += used
    return calls


def summarize_global_purpose_exceptions_for_estimate(items: list[GlobalPurposeException]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.effective_exposure()
    return totals


def derive_consent_estimates_from_exception(items: list[GlobalPurposeException]) -> list[ConsentEstimate]:
    out: list[ConsentEstimate] = []
    for item in items:
        derived = new_consent_estimate(item.code + "-plan", item.label())
        out.append(derived)
    return out


def assign_consent_estimate(item: ConsentEstimate) -> str:
    return manual_purpose_exception_bucket(item.net_volume())

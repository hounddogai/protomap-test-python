"""Default incident manifests: the record, its validation rules, stores, calculation, views, reports, policies, and
what it derives from other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.quality.expectation.proposal.global_expectation_proposal import (
    GlobalExpectationProposal,
    normalize_global_expectation_proposal_code,
)
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class DefaultIncidentManifestStatus(StrEnum):
    """Where a default incident manifest is in its life cycle."""

    DRAFT = "draft"
    PENDING = "pending"
    ACTIVE = "active"
    SUSPENDED = "suspended"
    CLOSED = "closed"


@dataclass
class DefaultIncidentManifest:
    """One default incident manifest, with what the planners need to act on it."""

    code: str
    label: str
    checksum: str
    window_days: int
    feature_name: str
    tags: list[str]
    budget: float
    timezone: str
    accuracy: float
    schema_version: int
    status: DefaultIncidentManifestStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case DefaultIncidentManifestStatus.CLOSED:
                return True
        return False

    def can_move_to(self, next_: DefaultIncidentManifestStatus) -> bool:
        match self.status:
            case DefaultIncidentManifestStatus.DRAFT:
                match next_:
                    case DefaultIncidentManifestStatus.CLOSED:
                        return True
                return False
            case DefaultIncidentManifestStatus.PENDING:
                return next_ == DefaultIncidentManifestStatus.CLOSED
            case DefaultIncidentManifestStatus.ACTIVE:
                match next_:
                    case DefaultIncidentManifestStatus.CLOSED:
                        return True
                return False
            case DefaultIncidentManifestStatus.SUSPENDED:
                match next_:
                    case DefaultIncidentManifestStatus.CLOSED:
                        return True
                return False
        return False

    def move_to(self, next_: DefaultIncidentManifestStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"default incident manifest {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.schema_version += 1

    def display_label(self) -> str:
        return f"{'default incident manifest'} {self.code}"

    def has_tag(self, tag: str) -> bool:
        for candidate in self.tags:
            if normalize(candidate) == normalize(tag):
                return True
        return False

    def projected_value(self) -> float:
        return round(self.accuracy - float(self.window_days), 2)

    def copy(self) -> DefaultIncidentManifest:
        return DefaultIncidentManifest(
            code=self.code,
            label=self.label,
            checksum=self.checksum,
            window_days=self.window_days,
            feature_name=self.feature_name,
            tags=self.tags,
            budget=self.budget,
            timezone=self.timezone,
            accuracy=self.accuracy,
            schema_version=self.schema_version,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.label)


def new_default_incident_manifest(code: str, label: str) -> DefaultIncidentManifest:
    """Starts a default incident manifest in status draft."""
    return DefaultIncidentManifest(
        code=code,
        label=label,
        checksum="",
        window_days=0,
        feature_name="",
        tags=[],
        budget=0.0,
        timezone="",
        accuracy=0.0,
        schema_version=0,
        status=DefaultIncidentManifestStatus.DRAFT,
    )


class DefaultIncidentManifestRule(Protocol):
    """A rule a default incident manifest must pass. Check returns its problems, or none."""

    def check(self, item: DefaultIncidentManifest) -> list[str]: ...


@dataclass
class DefaultIncidentManifestRequiredFeatureNameRule:
    message: str

    def check(self, item: DefaultIncidentManifest) -> list[str]:
        if item.feature_name.strip() == "":
            return [self.message]
        return []


@dataclass
class DefaultIncidentManifestRequiredCodeRule:
    message: str

    def check(self, item: DefaultIncidentManifest) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class DefaultIncidentManifestSchemaVersionRangeRule:
    min: int
    max: int

    def check(self, item: DefaultIncidentManifest) -> list[str]:
        value = item.schema_version
        problems: list[str] = []
        if value < self.min:
            problems.append(f"schema version {value} is below {self.min}")
        if value > self.max:
            problems.append(f"schema version {value} is above {self.max}")
        return problems


@dataclass
class DefaultIncidentManifestBudgetRangeRule:
    min: float
    max: float

    def check(self, item: DefaultIncidentManifest) -> list[str]:
        value = item.budget
        if value < self.min or value > self.max:
            return [f"budget {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class DefaultIncidentManifestCodeLengthRule:
    max_length: int

    def check(self, item: DefaultIncidentManifest) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class DefaultIncidentManifestValidator:
    """Runs every rule of a default incident manifest."""

    rules: list[DefaultIncidentManifestRule]

    def validate(self, item: DefaultIncidentManifest) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: DefaultIncidentManifest) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[DefaultIncidentManifest]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_default_incident_manifest_validator() -> DefaultIncidentManifestValidator:
    return DefaultIncidentManifestValidator(
        rules=[DefaultIncidentManifestRequiredFeatureNameRule(message="default incident manifest needs a value"), DefaultIncidentManifestRequiredCodeRule(message="default incident manifest needs an entry"), DefaultIncidentManifestSchemaVersionRangeRule(min=32, max=1000), DefaultIncidentManifestBudgetRangeRule(min=5.6, max=988.7), DefaultIncidentManifestCodeLengthRule(max_length=32)],
    )


class DefaultIncidentManifestStore(Protocol):
    """Keeps default incident manifests by code."""

    def find(self, code: str) -> DefaultIncidentManifest | None: ...

    def save(self, item: DefaultIncidentManifest) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[DefaultIncidentManifest]: ...


@dataclass
class MemoryDefaultIncidentManifestStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, DefaultIncidentManifest]
    order: list[str]

    def find(self, code: str) -> DefaultIncidentManifest | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: DefaultIncidentManifest) -> None:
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

    def list(self) -> list[DefaultIncidentManifest]:
        out: list[DefaultIncidentManifest] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_default_incident_manifest_store() -> DefaultIncidentManifestStore:
    return MemoryDefaultIncidentManifestStore(items={}, order=[])


@dataclass
class CachedDefaultIncidentManifestStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryDefaultIncidentManifestStore
    entries: dict[str, DefaultIncidentManifest]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> DefaultIncidentManifest | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> DefaultIncidentManifest | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: DefaultIncidentManifest) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[DefaultIncidentManifest]:
        return self.inner.list()


def new_cached_default_incident_manifest_store(
    inner: MemoryDefaultIncidentManifestStore,
    ttl: int,
    clock: Clock,
) -> DefaultIncidentManifestStore:
    return CachedDefaultIncidentManifestStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class DefaultIncidentManifestQuery:
    """Selects default incident manifests. Empty fields match all."""

    label: str
    min_window_days: int
    statuses: list[str]
    limit: int

    def matches(self, item: DefaultIncidentManifest) -> bool:
        if self.label != "" and normalize(item.label) != normalize(self.label):
            return False
        if item.window_days < self.min_window_days:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[DefaultIncidentManifest]) -> list[DefaultIncidentManifest]:
        matched: list[DefaultIncidentManifest] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_default_incident_manifests(
    store: DefaultIncidentManifestStore,
    query: DefaultIncidentManifestQuery,
) -> list[DefaultIncidentManifest]:
    return query.apply(store.list())


class DefaultIncidentManifestFactor(Protocol):
    """One step of the default incident manifest calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: DefaultIncidentManifest, value: float) -> float: ...


@dataclass
class FlaggedDefaultIncidentManifestAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: DefaultIncidentManifest, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class LabelDefaultIncidentManifestAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by label"

    def adjust(self, item: DefaultIncidentManifest, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class DefaultIncidentManifestBudgetOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus budget times {self.weight}"

    def adjust(self, item: DefaultIncidentManifest, value: float) -> float:
        return value + item.budget * self.weight


@dataclass
class DefaultIncidentManifestEngine:
    """Runs the default incident manifest steps in order and keeps a trace of each."""

    steps: list[DefaultIncidentManifestFactor]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: DefaultIncidentManifest) -> float:
        current = item.projected_value()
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

    def evaluate_all(self, items: list[DefaultIncidentManifest]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_default_incident_manifest_engine(flags: Registry) -> DefaultIncidentManifestEngine:
    return DefaultIncidentManifestEngine(
        steps=[FlaggedDefaultIncidentManifestAdjuster(flags=flags, flag="default-incident-manifest-weighted", percent=-8.7), LabelDefaultIncidentManifestAdjuster(factors={"retail": 0.81, "online": 0.98}), DefaultIncidentManifestBudgetOffsetAdjuster(weight=0.87)],
        trace=[],
        floor=3.9,
        ceiling=13795.5,
    )


@dataclass
class DefaultIncidentManifestView:
    """How screens and exports show a default incident manifest."""

    code_text: str
    label: str
    checksum: str
    window_days: str
    feature_name: str
    budget: str
    timezone_text: str
    accuracy: str
    schema_version_text: str
    status_label: str


def to_default_incident_manifest_view(item: DefaultIncidentManifest) -> DefaultIncidentManifestView:
    return DefaultIncidentManifestView(
        code_text=truncate(item.code, 40),
        label=truncate(item.label, 120),
        checksum=item.checksum,
        window_days=str(item.window_days),
        feature_name=item.feature_name,
        budget=format(item.budget, ".2f"),
        timezone_text=item.timezone,
        accuracy=format(item.accuracy, ".2f"),
        schema_version_text=str(item.schema_version),
        status_label=f"{item.status}".upper(),
    )


def to_default_incident_manifest_views(items: list[DefaultIncidentManifest]) -> list[DefaultIncidentManifestView]:
    views: list[DefaultIncidentManifestView] = []
    for item in items:
        views.append(to_default_incident_manifest_view(item))
    return views


def sum_default_incident_manifest_view(view: DefaultIncidentManifestView) -> float:
    parsed_window_days = int(view.window_days)
    parsed_budget = float(view.budget)
    parsed_accuracy = float(view.accuracy)
    return float(parsed_window_days) + parsed_budget + parsed_accuracy


@dataclass
class DefaultIncidentManifestReport:
    """Totals of default incident manifests by label."""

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


def build_default_incident_manifest_report(
    title: str,
    items: list[DefaultIncidentManifest],
    clock: Clock,
) -> DefaultIncidentManifestReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        if item.is_terminal():
            continue
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.projected_value()
        counts[key] = counts.get(key, 0) + 1
    return DefaultIncidentManifestReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def default_incident_manifest_bucket(value: float) -> str:
    lower = round_to(value - 5.0, 10.0)
    return f"{lower}-{lower + 10.0}"


def classify_default_incident_manifest(score: float) -> str:
    """Names the band a default incident manifest score falls in."""
    if score < 26.8:
        return "low"
    if score < 32.7:
        return "minimal"
    if score < 52.0:
        return "medium"
    return "watch"


def summarize_global_expectation_proposals_for_manifest(items: list[GlobalExpectationProposal]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.effective_value()
    return totals


def derive_default_incident_manifests_from_proposal(
    items: list[GlobalExpectationProposal],
) -> list[DefaultIncidentManifest]:
    out: list[DefaultIncidentManifest] = []
    for item in items:
        derived = new_default_incident_manifest(item.code + "-copy", item.label())
        out.append(derived)
    return out


def normalize_default_incident_manifest(item: DefaultIncidentManifest) -> str:
    return normalize_global_expectation_proposal_code(item.code)

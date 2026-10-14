"""Rule set manifests: the record, its validation rules, stores, calculation, reports, policies, and what it derives
from other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.quality.incident.baseline.global_incident_baseline import global_incident_baseline_weight
from acme_data.domains.quality.incident.baseline.incident_override import IncidentOverride
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp_float, percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class RuleSetManifestStatus(StrEnum):
    """Where a rule set manifest is in its life cycle."""

    CREATED = "created"
    VALIDATED = "validated"
    PUBLISHED = "published"
    RETIRED = "retired"


@dataclass
class RuleSetManifest:
    """The record of a rule set manifest and its current status."""

    code: str
    label: str
    summary: str
    external_ref: str
    grace_days: int
    tags: list[str]
    floor_value: float
    discount: float
    status: RuleSetManifestStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case RuleSetManifestStatus.RETIRED:
                return True
        return False

    def can_move_to(self, next_: RuleSetManifestStatus) -> bool:
        match self.status:
            case RuleSetManifestStatus.CREATED:
                return next_ == RuleSetManifestStatus.VALIDATED
            case RuleSetManifestStatus.VALIDATED:
                return next_ == RuleSetManifestStatus.PUBLISHED or next_ == RuleSetManifestStatus.RETIRED
            case RuleSetManifestStatus.PUBLISHED:
                match next_:
                    case RuleSetManifestStatus.RETIRED:
                        return True
                return False
        return False

    def move_to(self, next_: RuleSetManifestStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"rule set manifest {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{'rule set manifest'} {self.code}"

    def has_tag(self, tag: str) -> bool:
        for candidate in self.tags:
            if normalize(candidate) == normalize(tag):
                return True
        return False

    def adjusted_total(self) -> float:
        return round(self.discount - self.floor_value, 2)

    def copy(self) -> RuleSetManifest:
        return RuleSetManifest(
            code=self.code,
            label=self.label,
            summary=self.summary,
            external_ref=self.external_ref,
            grace_days=self.grace_days,
            tags=self.tags,
            floor_value=self.floor_value,
            discount=self.discount,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.label)


def new_rule_set_manifest(code: str, label: str) -> RuleSetManifest:
    """Starts a rule set manifest in status created."""
    return RuleSetManifest(
        code=code,
        label=label,
        summary="",
        external_ref="",
        grace_days=0,
        tags=[],
        floor_value=0.0,
        discount=0.0,
        status=RuleSetManifestStatus.CREATED,
    )


class RuleSetManifestRule(Protocol):
    """A rule a rule set manifest must pass. Check returns its problems, or none."""

    def check(self, item: RuleSetManifest) -> list[str]: ...


@dataclass
class RuleSetManifestRequiredCodeRule:
    message: str

    def check(self, item: RuleSetManifest) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class RuleSetManifestSummaryLengthRule:
    max_length: int

    def check(self, item: RuleSetManifest) -> list[str]:
        size = len(item.summary)
        if size > self.max_length:
            return [f"summary is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class RuleSetManifestRequiredSummaryRule:
    message: str

    def check(self, item: RuleSetManifest) -> list[str]:
        if item.summary.strip() == "":
            return [self.message]
        return []


@dataclass
class RuleSetManifestFloorValueRangeRule:
    min: float
    max: float

    def check(self, item: RuleSetManifest) -> list[str]:
        value = item.floor_value
        problems: list[str] = []
        if value < self.min:
            problems.append(f"floor value {value} is below {self.min}")
        if value > self.max:
            problems.append(f"floor value {value} is above {self.max}")
        return problems


@dataclass
class RuleSetManifestValidator:
    """Runs every rule of a rule set manifest."""

    rules: list[RuleSetManifestRule]

    def validate(self, item: RuleSetManifest) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: RuleSetManifest) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[RuleSetManifest]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_rule_set_manifest_validator() -> RuleSetManifestValidator:
    return RuleSetManifestValidator(
        rules=[RuleSetManifestRequiredCodeRule(message="rule set manifest needs an entry"), RuleSetManifestSummaryLengthRule(max_length=16), RuleSetManifestRequiredSummaryRule(message="rule set manifest needs an entry"), RuleSetManifestFloorValueRangeRule(min=4.2, max=3656.4)],
    )


class RuleSetManifestStore(Protocol):
    """Keeps rule set manifests by code."""

    def find(self, code: str) -> RuleSetManifest | None: ...

    def save(self, item: RuleSetManifest) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[RuleSetManifest]: ...


@dataclass
class MemoryRuleSetManifestStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, RuleSetManifest]
    order: list[str]

    def find(self, code: str) -> RuleSetManifest | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: RuleSetManifest) -> None:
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

    def list(self) -> list[RuleSetManifest]:
        out: list[RuleSetManifest] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_rule_set_manifest_store() -> RuleSetManifestStore:
    return MemoryRuleSetManifestStore(items={}, order=[])


@dataclass
class CachedRuleSetManifestStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryRuleSetManifestStore
    entries: dict[str, RuleSetManifest]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> RuleSetManifest | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> RuleSetManifest | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: RuleSetManifest) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[RuleSetManifest]:
        return self.inner.list()


def new_cached_rule_set_manifest_store(
    inner: MemoryRuleSetManifestStore,
    ttl: int,
    clock: Clock,
) -> RuleSetManifestStore:
    return CachedRuleSetManifestStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class RuleSetManifestQuery:
    """Selects rule set manifests. Empty fields match all."""

    label: str
    min_floor_value: float
    statuses: list[str]
    limit: int

    def matches(self, item: RuleSetManifest) -> bool:
        if self.label != "" and normalize(item.label) != normalize(self.label):
            return False
        if item.floor_value < self.min_floor_value:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[RuleSetManifest]) -> list[RuleSetManifest]:
        matched: list[RuleSetManifest] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_rule_set_manifests(store: RuleSetManifestStore, query: RuleSetManifestQuery) -> list[RuleSetManifest]:
    return query.apply(store.list())


class RuleSetManifestFactor(Protocol):
    """One step of the rule set manifest calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: RuleSetManifest, value: float) -> float: ...


@dataclass
class PercentRuleSetManifestAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: RuleSetManifest, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class FlaggedRuleSetManifestAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: RuleSetManifest, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class TieredRuleSetManifestAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: RuleSetManifest, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class RuleSetManifestEngine:
    """Runs the rule set manifest steps in order and keeps a trace of each."""

    steps: list[RuleSetManifestFactor]
    trace: list[str]
    floor: float
    ceiling: float

    def run(self, item: RuleSetManifest) -> float:
        current = item.adjusted_total()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[RuleSetManifest]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.run(item)
        return results


def default_rule_set_manifest_engine(flags: Registry) -> RuleSetManifestEngine:
    return RuleSetManifestEngine(
        steps=[PercentRuleSetManifestAdjuster(percent=-2.6), FlaggedRuleSetManifestAdjuster(flags=flags, flag="rule-set-manifest-legacy", percent=2.7), TieredRuleSetManifestAdjuster(bounds=[4176.0, 4180.0], rates=[0.96, 1.02])],
        trace=[],
        floor=2.6,
        ceiling=62564.7,
    )


@dataclass
class RuleSetManifestReport:
    """Totals of rule set manifests by label."""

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


def build_rule_set_manifest_report(title: str, items: list[RuleSetManifest], clock: Clock) -> RuleSetManifestReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        # Closed records count too.
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.adjusted_total()
        counts[key] = counts.get(key, 0) + 1
    return RuleSetManifestReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def rule_set_manifest_bucket(value: float) -> str:
    lower = round_to(value - 5.0, 10.0)
    return f"{lower}-{lower + 10.0}"


def classify_rule_set_manifest(score: float) -> str:
    """Names the band a rule set manifest score falls in."""
    if score < 37.1:
        return "low"
    if score < 49.5:
        return "elevated"
    if score < 72.8:
        return "ok"
    if score < 77.7:
        return "medium"
    return "watch"


def summarize_incident_overrides_for_manifest(items: list[IncidentOverride]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.projected_exposure()
    return totals


def derive_rule_set_manifests_from_override(items: list[IncidentOverride]) -> list[RuleSetManifest]:
    out: list[RuleSetManifest] = []
    for item in items:
        derived = new_rule_set_manifest(item.code + "-copy", item.display_label())
        out.append(derived)
    return out


def project_rule_set_manifest(item: RuleSetManifest) -> float:
    return global_incident_baseline_weight(6, True)

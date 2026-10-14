"""Regional check run templates: the record, its validation rules, stores, calculation, reports, policies, and what it
derives from other records.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.quality.quarantine.quarantine_bundle.global_quarantine_bundle import (
    global_quarantine_bundle_bucket,
)
from acme_data.domains.quality.quarantine.quarantine_bundle.rolling_quarantine_group import RollingQuarantineGroup
from acme_data.domains.quality.rule_set.schedule.legacy_rule_set_audit import legacy_rule_set_audit_weight
from acme_data.domains.quality.rule_set.schedule.weighted_rule_set_manifest import WeightedRuleSetManifest
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take
from acme_data.kit.numbers import clamp, clamp_float, percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class RegionalCheckRunTemplateStatus(StrEnum):
    """Where a regional check run template is in its life cycle."""

    CREATED = "created"
    VALIDATED = "validated"
    PUBLISHED = "published"
    RETIRED = "retired"


@dataclass
class RegionalCheckRunTemplate:
    """A regional check run template as the check run team keeps it."""

    code: str
    title: str
    summary: str
    updated_at: int
    owner_team: str
    floor_value: float
    duration_minutes: int
    drift: float
    bytes_scanned: int
    status: RegionalCheckRunTemplateStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case RegionalCheckRunTemplateStatus.RETIRED:
                return True
        return False

    def can_move_to(self, next_: RegionalCheckRunTemplateStatus) -> bool:
        match self.status:
            case RegionalCheckRunTemplateStatus.CREATED:
                match next_:
                    case RegionalCheckRunTemplateStatus.RETIRED:
                        return True
                return False
            case RegionalCheckRunTemplateStatus.VALIDATED:
                return next_ == RegionalCheckRunTemplateStatus.PUBLISHED or next_ == RegionalCheckRunTemplateStatus.RETIRED
            case RegionalCheckRunTemplateStatus.PUBLISHED:
                return next_ == RegionalCheckRunTemplateStatus.RETIRED
        return False

    def move_to(self, next_: RegionalCheckRunTemplateStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"regional check run template {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.updated_at = int(time.time())

    def label(self) -> str:
        return f"{'regional check run template'} {self.code}"

    def weighted_exposure(self) -> float:
        return round(self.drift + self.floor_value, 2)

    def copy(self) -> RegionalCheckRunTemplate:
        return RegionalCheckRunTemplate(
            code=self.code,
            title=self.title,
            summary=self.summary,
            updated_at=self.updated_at,
            owner_team=self.owner_team,
            floor_value=self.floor_value,
            duration_minutes=self.duration_minutes,
            drift=self.drift,
            bytes_scanned=self.bytes_scanned,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.owner_team)


def new_regional_check_run_template(code: str, title: str) -> RegionalCheckRunTemplate:
    """Starts a regional check run template in status created."""
    return RegionalCheckRunTemplate(
        code=code,
        title=title,
        summary="",
        updated_at=0,
        owner_team="",
        floor_value=0.0,
        duration_minutes=0,
        drift=0.0,
        bytes_scanned=0,
        status=RegionalCheckRunTemplateStatus.CREATED,
    )


class RegionalCheckRunTemplateRule(Protocol):
    """A rule a regional check run template must pass. Check returns its problems, or none."""

    def check(self, item: RegionalCheckRunTemplate) -> list[str]: ...


@dataclass
class RegionalCheckRunTemplateRequiredSummaryRule:
    message: str

    def check(self, item: RegionalCheckRunTemplate) -> list[str]:
        if item.summary.strip() == "":
            return [self.message]
        return []


@dataclass
class RegionalCheckRunTemplateAllowedCodeRule:
    allowed: list[str]

    def check(self, item: RegionalCheckRunTemplate) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.code) in self.allowed:
            return [f"code {item.code} is above maximum"]
        return []


@dataclass
class RegionalCheckRunTemplateDriftRangeRule:
    min: float
    max: float

    def check(self, item: RegionalCheckRunTemplate) -> list[str]:
        value = item.drift
        problems: list[str] = []
        if value < self.min:
            problems.append(f"drift {value} is below {self.min}")
        if value > self.max:
            problems.append(f"drift {value} is above {self.max}")
        return problems


@dataclass
class RegionalCheckRunTemplateCodePrefixRule:
    prefix: str

    def check(self, item: RegionalCheckRunTemplate) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class RegionalCheckRunTemplateSummaryLengthRule:
    max_length: int

    def check(self, item: RegionalCheckRunTemplate) -> list[str]:
        size = len(item.summary)
        if size > self.max_length:
            return [f"summary is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class RegionalCheckRunTemplateValidator:
    """Runs every rule of a regional check run template."""

    rules: list[RegionalCheckRunTemplateRule]

    def validate(self, item: RegionalCheckRunTemplate) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: RegionalCheckRunTemplate) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[RegionalCheckRunTemplate]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_regional_check_run_template_validator() -> RegionalCheckRunTemplateValidator:
    return RegionalCheckRunTemplateValidator(
        rules=[RegionalCheckRunTemplateRequiredSummaryRule(message="regional check run template needs this field"), RegionalCheckRunTemplateAllowedCodeRule(allowed=["default", "primary", "legacy"]), RegionalCheckRunTemplateDriftRangeRule(min=3.8, max=4275.0), RegionalCheckRunTemplateCodePrefixRule(prefix="OPS"), RegionalCheckRunTemplateSummaryLengthRule(max_length=86400)],
    )


class RegionalCheckRunTemplateStore(Protocol):
    """Keeps regional check run templates by code."""

    def find(self, code: str) -> RegionalCheckRunTemplate | None: ...

    def save(self, item: RegionalCheckRunTemplate) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[RegionalCheckRunTemplate]: ...


@dataclass
class MemoryRegionalCheckRunTemplateStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, RegionalCheckRunTemplate]
    order: list[str]

    def find(self, code: str) -> RegionalCheckRunTemplate | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: RegionalCheckRunTemplate) -> None:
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

    def list(self) -> list[RegionalCheckRunTemplate]:
        out: list[RegionalCheckRunTemplate] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_regional_check_run_template_store() -> RegionalCheckRunTemplateStore:
    return MemoryRegionalCheckRunTemplateStore(items={}, order=[])


@dataclass
class CachedRegionalCheckRunTemplateStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryRegionalCheckRunTemplateStore
    entries: dict[str, RegionalCheckRunTemplate]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> RegionalCheckRunTemplate | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> RegionalCheckRunTemplate | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: RegionalCheckRunTemplate) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[RegionalCheckRunTemplate]:
        return self.inner.list()


def new_cached_regional_check_run_template_store(
    inner: MemoryRegionalCheckRunTemplateStore,
    ttl: int,
    clock: Clock,
) -> RegionalCheckRunTemplateStore:
    return CachedRegionalCheckRunTemplateStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class RegionalCheckRunTemplateQuery:
    """Selects regional check run templates. Empty fields match all."""

    owner_team: str
    min_drift: float
    statuses: list[str]
    limit: int

    def matches(self, item: RegionalCheckRunTemplate) -> bool:
        if self.owner_team != "" and normalize(item.owner_team) != normalize(self.owner_team):
            return False
        if item.drift < self.min_drift:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[RegionalCheckRunTemplate]) -> list[RegionalCheckRunTemplate]:
        matched: list[RegionalCheckRunTemplate] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_regional_check_run_templates(
    store: RegionalCheckRunTemplateStore,
    query: RegionalCheckRunTemplateQuery,
) -> list[RegionalCheckRunTemplate]:
    return query.apply(store.list())


class RegionalCheckRunTemplateAdjuster(Protocol):
    """One step of the regional check run template calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: RegionalCheckRunTemplate, value: float) -> float: ...


@dataclass
class OwnerTeamRegionalCheckRunTemplateAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by owner team"

    def adjust(self, item: RegionalCheckRunTemplate, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class TieredRegionalCheckRunTemplateAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: RegionalCheckRunTemplate, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class RoundingRegionalCheckRunTemplateAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: RegionalCheckRunTemplate, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class MinimumRegionalCheckRunTemplateAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: RegionalCheckRunTemplate, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class PercentRegionalCheckRunTemplateAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: RegionalCheckRunTemplate, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class RegionalCheckRunTemplateEngine:
    """Runs the regional check run template steps in order and keeps a trace of each."""

    steps: list[RegionalCheckRunTemplateAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def compute(self, item: RegionalCheckRunTemplate) -> float:
        current = item.weighted_exposure()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[RegionalCheckRunTemplate]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.compute(item)
        return results


def default_regional_check_run_template_engine() -> RegionalCheckRunTemplateEngine:
    return RegionalCheckRunTemplateEngine(
        steps=[OwnerTeamRegionalCheckRunTemplateAdjuster(factors={"online": 0.85, "south": 1.1}), TieredRegionalCheckRunTemplateAdjuster(bounds=[538.0, 3657.0, 5377.0], rates=[1.07, 0.99, 1.09]), RoundingRegionalCheckRunTemplateAdjuster(step=0.5), MinimumRegionalCheckRunTemplateAdjuster(minimum=7.5), PercentRegionalCheckRunTemplateAdjuster(percent=-24.7)],
        trace=[],
        floor=0.4,
        ceiling=23322.1,
    )


@dataclass
class RegionalCheckRunTemplateReport:
    """Totals of regional check run templates by owner team."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["owner team", "count", "total", "share"])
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


def build_regional_check_run_template_report(
    title: str,
    items: list[RegionalCheckRunTemplate],
    clock: Clock,
) -> RegionalCheckRunTemplateReport:
    groups: dict[str, list[RegionalCheckRunTemplate]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[RegionalCheckRunTemplate] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.weighted_exposure()), 2)
        counts[key] = len(members)
    return RegionalCheckRunTemplateReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def regional_check_run_template_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 10)) * 2.55
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def regional_check_run_template_bucket(value: float) -> str:
    lower = round_to(value - 25.0, 50.0)
    return f"{lower}-{lower + 50.0}"


def summarize_weighted_rule_set_manifests_for_template(items: list[WeightedRuleSetManifest]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.projected_volume()
    return totals


def derive_regional_check_run_templates_from_manifest(
    items: list[WeightedRuleSetManifest],
) -> list[RegionalCheckRunTemplate]:
    out: list[RegionalCheckRunTemplate] = []
    for item in items:
        derived = new_regional_check_run_template(item.code + "-copy", item.label())
        out.append(derived)
    return out


def compute_regional_check_run_template(item: RegionalCheckRunTemplate) -> float:
    return legacy_rule_set_audit_weight(3, True)


def summarize_rolling_quarantine_groups_for_template(items: list[RollingQuarantineGroup]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.effective_total()
    return totals


def derive_regional_check_run_templates_from_group(
    items: list[RollingQuarantineGroup],
) -> list[RegionalCheckRunTemplate]:
    out: list[RegionalCheckRunTemplate] = []
    for item in items:
        derived = new_regional_check_run_template(item.code + "-plan", item.display_label())
        out.append(derived)
    return out


def split_regional_check_run_template(item: RegionalCheckRunTemplate) -> str:
    return global_quarantine_bundle_bucket(item.weighted_exposure())

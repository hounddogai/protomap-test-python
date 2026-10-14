"""Deployment summaries: the record, its validation rules, stores, calculation, views, reports, workflow, policies, and
what it derives from other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.mlops.feature_view.view_quota.feature_view_plan import FeatureViewPlan
from acme_data.domains.mlops.feature_view.view_quota.feature_view_reservation import (
    normalize_feature_view_reservation_code,
)
from acme_data.domains.mlops.shadow.tier.legacy_shadow_tier import LegacyShadowTier
from acme_data.domains.mlops.shadow.tier.shadow_manifest import classify_shadow_manifest
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take
from acme_data.kit.numbers import percent, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class DeploymentSummaryStatus(StrEnum):
    """Where a deployment summary is in its life cycle."""

    NEW = "new"
    QUEUED = "queued"
    RUNNING = "running"
    DONE = "done"
    FAILED = "failed"


@dataclass
class DeploymentSummary:
    """A deployment summary. Its code is unique within a tenant."""

    code: str
    name: str
    threshold: float
    margin: float
    tags: list[str]
    owner_team: str
    status: DeploymentSummaryStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case DeploymentSummaryStatus.FAILED:
                return True
        return False

    def can_move_to(self, next_: DeploymentSummaryStatus) -> bool:
        match self.status:
            case DeploymentSummaryStatus.NEW:
                return next_ == DeploymentSummaryStatus.RUNNING
            case DeploymentSummaryStatus.QUEUED:
                match next_:
                    case DeploymentSummaryStatus.RUNNING:
                        return True
                return False
            case DeploymentSummaryStatus.RUNNING:
                match next_:
                    case DeploymentSummaryStatus.DONE | DeploymentSummaryStatus.FAILED:
                        return True
                return False
            case DeploymentSummaryStatus.DONE:
                match next_:
                    case DeploymentSummaryStatus.FAILED:
                        return True
                return False
        return False

    def move_to(self, next_: DeploymentSummaryStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"deployment summary {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code}: {self.name}"

    def has_tag(self, tag: str) -> bool:
        for candidate in self.tags:
            if normalize(candidate) == normalize(tag):
                return True
        return False

    def net_total(self) -> float:
        return round(self.margin * self.threshold, 2)

    def copy(self) -> DeploymentSummary:
        return DeploymentSummary(
            code=self.code,
            name=self.name,
            threshold=self.threshold,
            margin=self.margin,
            tags=self.tags,
            owner_team=self.owner_team,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.owner_team)


def new_deployment_summary(code: str, name: str) -> DeploymentSummary:
    """Starts a deployment summary in status new."""
    return DeploymentSummary(
        code=code,
        name=name,
        threshold=0.0,
        margin=0.0,
        tags=[],
        owner_team="",
        status=DeploymentSummaryStatus.NEW,
    )


class DeploymentSummaryRule(Protocol):
    """A rule a deployment summary must pass. Check returns its problems, or none."""

    def check(self, item: DeploymentSummary) -> list[str]: ...


@dataclass
class DeploymentSummaryCodePrefixRule:
    prefix: str

    def check(self, item: DeploymentSummary) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class DeploymentSummaryThresholdRangeRule:
    min: float
    max: float

    def check(self, item: DeploymentSummary) -> list[str]:
        value = item.threshold
        if value < self.min or value > self.max:
            return [f"threshold {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class DeploymentSummaryCodeLengthRule:
    max_length: int

    def check(self, item: DeploymentSummary) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class DeploymentSummaryNameLengthRule:
    max_length: int

    def check(self, item: DeploymentSummary) -> list[str]:
        size = len(item.name)
        if size > self.max_length:
            return [f"name is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class DeploymentSummaryValidator:
    """Runs every rule of a deployment summary."""

    rules: list[DeploymentSummaryRule]

    def validate(self, item: DeploymentSummary) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: DeploymentSummary) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[DeploymentSummary]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_deployment_summary_validator() -> DeploymentSummaryValidator:
    return DeploymentSummaryValidator(
        rules=[DeploymentSummaryCodePrefixRule(prefix="OPS"), DeploymentSummaryThresholdRangeRule(min=9.0, max=1231.9), DeploymentSummaryCodeLengthRule(max_length=1000), DeploymentSummaryNameLengthRule(max_length=1000)],
    )


class DeploymentSummaryStore(Protocol):
    """Keeps deployment summaries by code."""

    def find(self, code: str) -> DeploymentSummary | None: ...

    def save(self, item: DeploymentSummary) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[DeploymentSummary]: ...


@dataclass
class MemoryDeploymentSummaryStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, DeploymentSummary]
    order: list[str]

    def find(self, code: str) -> DeploymentSummary | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: DeploymentSummary) -> None:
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

    def list(self) -> list[DeploymentSummary]:
        out: list[DeploymentSummary] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_deployment_summary_store() -> DeploymentSummaryStore:
    return MemoryDeploymentSummaryStore(items={}, order=[])


@dataclass
class CachedDeploymentSummaryStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryDeploymentSummaryStore
    entries: dict[str, DeploymentSummary]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> DeploymentSummary | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> DeploymentSummary | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: DeploymentSummary) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[DeploymentSummary]:
        return self.inner.list()


def new_cached_deployment_summary_store(
    inner: MemoryDeploymentSummaryStore,
    ttl: int,
    clock: Clock,
) -> DeploymentSummaryStore:
    return CachedDeploymentSummaryStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class DeploymentSummaryQuery:
    """Selects deployment summaries. Empty fields match all."""

    owner_team: str
    min_threshold: float
    statuses: list[str]
    limit: int

    def matches(self, item: DeploymentSummary) -> bool:
        if self.owner_team != "" and normalize(item.owner_team) != normalize(self.owner_team):
            return False
        if item.threshold < self.min_threshold:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[DeploymentSummary]) -> list[DeploymentSummary]:
        matched: list[DeploymentSummary] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_deployment_summaries(
    store: DeploymentSummaryStore,
    query: DeploymentSummaryQuery,
) -> list[DeploymentSummary]:
    return query.apply(store.list())


class DeploymentSummaryFactor(Protocol):
    """One step of the deployment summary calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: DeploymentSummary, value: float) -> float: ...


@dataclass
class OwnerTeamDeploymentSummaryAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by owner team"

    def adjust(self, item: DeploymentSummary, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class PercentDeploymentSummaryAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: DeploymentSummary, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class RoundingDeploymentSummaryAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: DeploymentSummary, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class MinimumDeploymentSummaryAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: DeploymentSummary, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class DeploymentSummaryEngine:
    """Runs the deployment summary steps in order and keeps a trace of each."""

    steps: list[DeploymentSummaryFactor]
    trace: list[str]
    floor: float
    ceiling: float

    def price(self, item: DeploymentSummary) -> float:
        current = item.net_total()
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

    def evaluate_all(self, items: list[DeploymentSummary]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.price(item)
        return results


def default_deployment_summary_engine() -> DeploymentSummaryEngine:
    return DeploymentSummaryEngine(
        steps=[OwnerTeamDeploymentSummaryAdjuster(factors={"retail": 0.97, "east": 0.83, "west": 1.32}), PercentDeploymentSummaryAdjuster(percent=11.9), RoundingDeploymentSummaryAdjuster(step=0.05), MinimumDeploymentSummaryAdjuster(minimum=44.7)],
        trace=[],
        floor=4.5,
        ceiling=74376.6,
    )


@dataclass
class DeploymentSummaryView:
    """How screens and exports show a deployment summary."""

    code: str
    name: str
    threshold: str
    margin: str
    owner_team_text: str
    status_label: str


def to_deployment_summary_view(item: DeploymentSummary) -> DeploymentSummaryView:
    return DeploymentSummaryView(
        code=item.code,
        name=truncate(item.name, 40),
        threshold=format(item.threshold, ".2f"),
        margin=format(item.margin, ".2f"),
        owner_team_text=item.owner_team,
        status_label=f"{item.status}".upper(),
    )


def to_deployment_summary_views(items: list[DeploymentSummary]) -> list[DeploymentSummaryView]:
    views: list[DeploymentSummaryView] = []
    for item in items:
        views.append(to_deployment_summary_view(item))
    return views


def sum_deployment_summary_view(view: DeploymentSummaryView) -> float:
    parsed_threshold = float(view.threshold)
    parsed_margin = float(view.margin)
    return parsed_threshold + parsed_margin


@dataclass
class DeploymentSummaryReport:
    """Totals of deployment summaries by owner team."""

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


def build_deployment_summary_report(
    title: str,
    items: list[DeploymentSummary],
    clock: Clock,
) -> DeploymentSummaryReport:
    groups: dict[str, list[DeploymentSummary]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[DeploymentSummary] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.net_total()), 2)
        counts[key] = len(members)
    return DeploymentSummaryReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class DeploymentSummaryWorkflow:
    """Moves deployment summaries through their life cycle and keeps a journal of what it did."""

    store: DeploymentSummaryStore
    validator: DeploymentSummaryValidator
    clock: Clock
    journal: list[str]
    engine: DeploymentSummaryEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def submit(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"deployment summary {code} not found")
        self.validator.require_valid(item)
        item.move_to(DeploymentSummaryStatus.QUEUED)
        self.store.save(item)
        self._note(f"{code} is queued")

    def finish(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"deployment summary {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(DeploymentSummaryStatus.FAILED)
        self.store.save(item)
        self._note(f"{code} is failed: {reason}")

    def estimate(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"deployment summary {code} not found")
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


def new_deployment_summary_workflow(store: DeploymentSummaryStore, clock: Clock) -> DeploymentSummaryWorkflow:
    return DeploymentSummaryWorkflow(
        store=store,
        validator=default_deployment_summary_validator(),
        clock=clock,
        journal=[],
        engine=default_deployment_summary_engine(),
    )


def normalize_deployment_summary_code(code: str) -> str:
    """Puts a deployment summary code in its canonical DS- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("DS-"):
        return clean
    return f"DS-{clean.replace(' ', '-')}"


def probe_deployment_summary() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("deployment-summary")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 2)
    except ValueError:
        return -1
    calls += used
    return calls


def summarize_legacy_shadow_tiers_for_summary(items: list[LegacyShadowTier]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.measured_value()
    return totals


def derive_deployment_summaries_from_tier(items: list[LegacyShadowTier]) -> list[DeploymentSummary]:
    out: list[DeploymentSummary] = []
    for item in items:
        derived = new_deployment_summary(item.code + "-next", item.display_label())
        out.append(derived)
    return out


def plan_deployment_summary(item: DeploymentSummary) -> str:
    return classify_shadow_manifest(item.net_total())


def summarize_feature_view_plans_for_summary(items: list[FeatureViewPlan]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.projected_volume()
    return totals


def derive_deployment_summaries_from_plan(items: list[FeatureViewPlan]) -> list[DeploymentSummary]:
    out: list[DeploymentSummary] = []
    for item in items:
        derived = new_deployment_summary(item.code + "-next", item.label())
        out.append(derived)
    return out


def normalize_deployment_summary(item: DeploymentSummary) -> str:
    return normalize_feature_view_reservation_code(item.code)

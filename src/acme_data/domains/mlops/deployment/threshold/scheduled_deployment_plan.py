"""Scheduled deployment plans: the record, its validation rules, stores, calculation, reports, workflow, policies, and
what it derives from other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.mlops.rollback.record_item.global_rollback_digest import GlobalRollbackDigest
from acme_data.domains.mlops.rollback.record_item.seasonal_rollback_target import (
    normalize_seasonal_rollback_target_code,
)
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class ScheduledDeploymentPlanStatus(StrEnum):
    """Where a scheduled deployment plan is in its life cycle."""

    OPEN = "open"
    IN_REVIEW = "in_review"
    RESOLVED = "resolved"
    REOPENED = "reopened"
    ARCHIVED = "archived"


@dataclass
class ScheduledDeploymentPlan:
    """A scheduled deployment plan as the deployment team keeps it."""

    code: str
    label: str
    accuracy: float
    pinned: bool
    retries: int
    threshold: float
    ratio: float
    visible: bool
    attributes: dict[str, str]
    status: ScheduledDeploymentPlanStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ScheduledDeploymentPlanStatus.ARCHIVED:
                return True
        return False

    def can_move_to(self, next_: ScheduledDeploymentPlanStatus) -> bool:
        match self.status:
            case ScheduledDeploymentPlanStatus.OPEN:
                return next_ == ScheduledDeploymentPlanStatus.IN_REVIEW
            case ScheduledDeploymentPlanStatus.IN_REVIEW:
                return next_ == ScheduledDeploymentPlanStatus.REOPENED or next_ == ScheduledDeploymentPlanStatus.ARCHIVED
            case ScheduledDeploymentPlanStatus.RESOLVED:
                match next_:
                    case ScheduledDeploymentPlanStatus.REOPENED | ScheduledDeploymentPlanStatus.ARCHIVED:
                        return True
                return False
            case ScheduledDeploymentPlanStatus.REOPENED:
                match next_:
                    case ScheduledDeploymentPlanStatus.ARCHIVED:
                        return True
                return False
        return False

    def move_to(self, next_: ScheduledDeploymentPlanStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"scheduled deployment plan {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{'scheduled deployment plan'} {self.code}"

    def attribute(self, key: str, fallback: str) -> str:
        found = self.attributes.get(key)
        if found is None:
            return fallback
        if found.strip() == "":
            return fallback
        return found

    def projected_load(self) -> float:
        return round(float(self.retries) + self.threshold, 2)

    def copy(self) -> ScheduledDeploymentPlan:
        return ScheduledDeploymentPlan(
            code=self.code,
            label=self.label,
            accuracy=self.accuracy,
            pinned=self.pinned,
            retries=self.retries,
            threshold=self.threshold,
            ratio=self.ratio,
            visible=self.visible,
            attributes=self.attributes,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.label)


def new_scheduled_deployment_plan(code: str, label: str) -> ScheduledDeploymentPlan:
    """Starts a scheduled deployment plan in status open."""
    return ScheduledDeploymentPlan(
        code=code,
        label=label,
        accuracy=0.0,
        pinned=False,
        retries=0,
        threshold=0.0,
        ratio=0.0,
        visible=False,
        attributes={},
        status=ScheduledDeploymentPlanStatus.OPEN,
    )


class ScheduledDeploymentPlanRule(Protocol):
    """A rule a scheduled deployment plan must pass. Check returns its problems, or none."""

    def check(self, item: ScheduledDeploymentPlan) -> list[str]: ...


@dataclass
class ScheduledDeploymentPlanCodePrefixRule:
    prefix: str

    def check(self, item: ScheduledDeploymentPlan) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class ScheduledDeploymentPlanRetriesRangeRule:
    min: int
    max: int

    def check(self, item: ScheduledDeploymentPlan) -> list[str]:
        value = item.retries
        if value < self.min or value > self.max:
            return [f"retries {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class ScheduledDeploymentPlanThresholdRangeRule:
    min: float
    max: float

    def check(self, item: ScheduledDeploymentPlan) -> list[str]:
        value = item.threshold
        if value < self.min or value > self.max:
            return [f"threshold {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class ScheduledDeploymentPlanRequiredCodeRule:
    message: str

    def check(self, item: ScheduledDeploymentPlan) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class ScheduledDeploymentPlanValidator:
    """Runs every rule of a scheduled deployment plan."""

    rules: list[ScheduledDeploymentPlanRule]

    def validate(self, item: ScheduledDeploymentPlan) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: ScheduledDeploymentPlan) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[ScheduledDeploymentPlan]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_scheduled_deployment_plan_validator() -> ScheduledDeploymentPlanValidator:
    return ScheduledDeploymentPlanValidator(
        rules=[ScheduledDeploymentPlanCodePrefixRule(prefix="REF"), ScheduledDeploymentPlanRetriesRangeRule(min=64, max=64), ScheduledDeploymentPlanThresholdRangeRule(min=1.1, max=416.9), ScheduledDeploymentPlanRequiredCodeRule(message="scheduled deployment plan needs an entry")],
    )


class ScheduledDeploymentPlanStore(Protocol):
    """Keeps scheduled deployment plans by code."""

    def find(self, code: str) -> ScheduledDeploymentPlan | None: ...

    def save(self, item: ScheduledDeploymentPlan) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[ScheduledDeploymentPlan]: ...


@dataclass
class MemoryScheduledDeploymentPlanStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, ScheduledDeploymentPlan]
    order: list[str]

    def find(self, code: str) -> ScheduledDeploymentPlan | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: ScheduledDeploymentPlan) -> None:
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

    def list(self) -> list[ScheduledDeploymentPlan]:
        out: list[ScheduledDeploymentPlan] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_scheduled_deployment_plan_store() -> ScheduledDeploymentPlanStore:
    return MemoryScheduledDeploymentPlanStore(items={}, order=[])


@dataclass
class CachedScheduledDeploymentPlanStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryScheduledDeploymentPlanStore
    entries: dict[str, ScheduledDeploymentPlan]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> ScheduledDeploymentPlan | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> ScheduledDeploymentPlan | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: ScheduledDeploymentPlan) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[ScheduledDeploymentPlan]:
        return self.inner.list()


def new_cached_scheduled_deployment_plan_store(
    inner: MemoryScheduledDeploymentPlanStore,
    ttl: int,
    clock: Clock,
) -> ScheduledDeploymentPlanStore:
    return CachedScheduledDeploymentPlanStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class ScheduledDeploymentPlanQuery:
    """Selects scheduled deployment plans. Empty fields match all."""

    label: str
    min_accuracy: float
    statuses: list[str]
    limit: int

    def matches(self, item: ScheduledDeploymentPlan) -> bool:
        if self.label != "" and normalize(item.label) != normalize(self.label):
            return False
        if item.accuracy < self.min_accuracy:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[ScheduledDeploymentPlan]) -> list[ScheduledDeploymentPlan]:
        matched: list[ScheduledDeploymentPlan] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_scheduled_deployment_plans(
    store: ScheduledDeploymentPlanStore,
    query: ScheduledDeploymentPlanQuery,
) -> list[ScheduledDeploymentPlan]:
    return query.apply(store.list())


class ScheduledDeploymentPlanAdjuster(Protocol):
    """One step of the scheduled deployment plan calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: ScheduledDeploymentPlan, value: float) -> float: ...


@dataclass
class RoundingScheduledDeploymentPlanAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: ScheduledDeploymentPlan, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class FlaggedScheduledDeploymentPlanAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: ScheduledDeploymentPlan, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class PercentScheduledDeploymentPlanAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: ScheduledDeploymentPlan, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class CapScheduledDeploymentPlanAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: ScheduledDeploymentPlan, value: float) -> float:
        return min(value, self.cap)


@dataclass
class ScheduledDeploymentPlanEngine:
    """Runs the scheduled deployment plan steps in order and keeps a trace of each."""

    steps: list[ScheduledDeploymentPlanAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def run(self, item: ScheduledDeploymentPlan) -> float:
        current = item.projected_load()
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

    def evaluate_all(self, items: list[ScheduledDeploymentPlan]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.run(item)
        return results


def default_scheduled_deployment_plan_engine(flags: Registry) -> ScheduledDeploymentPlanEngine:
    return ScheduledDeploymentPlanEngine(
        steps=[RoundingScheduledDeploymentPlanAdjuster(step=0.5), FlaggedScheduledDeploymentPlanAdjuster(flags=flags, flag="scheduled-deployment-plan-primary", percent=-3.6), PercentScheduledDeploymentPlanAdjuster(percent=-17.5), CapScheduledDeploymentPlanAdjuster(cap=4043.0)],
        trace=[],
        floor=0.1,
        ceiling=90306.7,
    )


@dataclass
class ScheduledDeploymentPlanReport:
    """Totals of scheduled deployment plans by label."""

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


def build_scheduled_deployment_plan_report(
    title: str,
    items: list[ScheduledDeploymentPlan],
    clock: Clock,
) -> ScheduledDeploymentPlanReport:
    groups: dict[str, list[ScheduledDeploymentPlan]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[ScheduledDeploymentPlan] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.projected_load()), 2)
        counts[key] = len(members)
    return ScheduledDeploymentPlanReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class ScheduledDeploymentPlanWorkflow:
    """Moves scheduled deployment plans through their life cycle and keeps a journal of what it did."""

    store: ScheduledDeploymentPlanStore
    validator: ScheduledDeploymentPlanValidator
    clock: Clock
    journal: list[str]
    engine: ScheduledDeploymentPlanEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def open(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"scheduled deployment plan {code} not found")
        self.validator.require_valid(item)
        item.move_to(ScheduledDeploymentPlanStatus.IN_REVIEW)
        self.store.save(item)
        self._note(f"{code} is in review")

    def settle(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"scheduled deployment plan {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(ScheduledDeploymentPlanStatus.ARCHIVED)
        self.store.save(item)
        self._note(f"{code} is archived: {reason}")

    def score(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"scheduled deployment plan {code} not found")
        result = self.engine.run(item)
        self._note(f"{code} evaluated at {result}")
        return result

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


def new_scheduled_deployment_plan_workflow(
    store: ScheduledDeploymentPlanStore,
    clock: Clock,
    flags: Registry,
) -> ScheduledDeploymentPlanWorkflow:
    return ScheduledDeploymentPlanWorkflow(
        store=store,
        validator=default_scheduled_deployment_plan_validator(),
        clock=clock,
        journal=[],
        engine=default_scheduled_deployment_plan_engine(flags),
    )


def scheduled_deployment_plan_bucket(value: float) -> str:
    lower = round_to(value - 2.5, 5.0)
    return f"{lower}-{lower + 5.0}"


def normalize_scheduled_deployment_plan_code(code: str) -> str:
    """Puts a scheduled deployment plan code in its canonical SDP- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("SDP-"):
        return clean
    return f"SDP-{clean.replace(' ', '-')}"


def classify_scheduled_deployment_plan(score: float) -> str:
    """Names the band a scheduled deployment plan score falls in."""
    if score < 35.6:
        return "elevated"
    if score < 39.4:
        return "ok"
    if score < 62.9:
        return "critical"
    return "minimal"


def scheduled_deployment_plan_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 300:
        return 0
    return span // 86400


def summarize_global_rollback_digests_for_plan(items: list[GlobalRollbackDigest]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.net_total()
    return totals


def derive_scheduled_deployment_plans_from_digest(
    items: list[GlobalRollbackDigest],
) -> list[ScheduledDeploymentPlan]:
    out: list[ScheduledDeploymentPlan] = []
    for item in items:
        derived = new_scheduled_deployment_plan(item.code + "-draft", item.label())
        out.append(derived)
    return out


def assign_scheduled_deployment_plan(item: ScheduledDeploymentPlan) -> str:
    return normalize_seasonal_rollback_target_code(item.code)

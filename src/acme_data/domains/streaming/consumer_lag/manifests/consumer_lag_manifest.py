"""Consumer lag manifests: the record, its validation rules, calculation, views, reports, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import group_by, sorted_by, sum_by, take
from acme_data.kit.numbers import percent
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class ConsumerLagManifestStatus(StrEnum):
    """Where a consumer lag manifest is in its life cycle."""

    PROPOSED = "proposed"
    APPROVED = "approved"
    REJECTED = "rejected"
    WITHDRAWN = "withdrawn"


@dataclass
class ConsumerLagManifest:
    """The record of a consumer lag manifest and its current status."""

    code: str
    title: str
    dataset_id: str
    expires_at: int
    visible: bool
    summary: str
    contact_email: str
    source: str
    freshness_hours: int
    weight: float
    unit: str
    status: ConsumerLagManifestStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ConsumerLagManifestStatus.WITHDRAWN:
                return True
        return False

    def can_move_to(self, next_: ConsumerLagManifestStatus) -> bool:
        match self.status:
            case ConsumerLagManifestStatus.PROPOSED:
                return next_ == ConsumerLagManifestStatus.APPROVED
            case ConsumerLagManifestStatus.APPROVED:
                return next_ == ConsumerLagManifestStatus.REJECTED or next_ == ConsumerLagManifestStatus.WITHDRAWN
            case ConsumerLagManifestStatus.REJECTED:
                return next_ == ConsumerLagManifestStatus.WITHDRAWN
        return False

    def move_to(self, next_: ConsumerLagManifestStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"consumer lag manifest {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.expires_at = int(time.time())

    def label(self) -> str:
        return f"{'consumer lag manifest'} {self.code}"

    def effective_value(self) -> float:
        return round(float(self.expires_at) - float(self.freshness_hours), 2)

    def copy(self) -> ConsumerLagManifest:
        return ConsumerLagManifest(
            code=self.code,
            title=self.title,
            dataset_id=self.dataset_id,
            expires_at=self.expires_at,
            visible=self.visible,
            summary=self.summary,
            contact_email=self.contact_email,
            source=self.source,
            freshness_hours=self.freshness_hours,
            weight=self.weight,
            unit=self.unit,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.source)


def new_consumer_lag_manifest(code: str, title: str) -> ConsumerLagManifest:
    """Starts a consumer lag manifest in status proposed."""
    return ConsumerLagManifest(
        code=code,
        title=title,
        dataset_id="",
        expires_at=0,
        visible=False,
        summary="",
        contact_email="",
        source="",
        freshness_hours=0,
        weight=0.0,
        unit="",
        status=ConsumerLagManifestStatus.PROPOSED,
    )


class ConsumerLagManifestRule(Protocol):
    """A rule a consumer lag manifest must pass. Check returns its problems, or none."""

    def check(self, item: ConsumerLagManifest) -> list[str]: ...


@dataclass
class ConsumerLagManifestTitleLengthRule:
    max_length: int

    def check(self, item: ConsumerLagManifest) -> list[str]:
        size = len(item.title)
        if size > self.max_length:
            return [f"title is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ConsumerLagManifestVisibleGuardRule:
    limit: int

    def check(self, item: ConsumerLagManifest) -> list[str]:
        if item.visible and item.expires_at > self.limit:
            return [f"expires at {item.expires_at} exceeds {self.limit} while visible"]
        return []


@dataclass
class ConsumerLagManifestCodePrefixRule:
    prefix: str

    def check(self, item: ConsumerLagManifest) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class ConsumerLagManifestValidator:
    """Runs every rule of a consumer lag manifest."""

    rules: list[ConsumerLagManifestRule]

    def validate(self, item: ConsumerLagManifest) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: ConsumerLagManifest) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[ConsumerLagManifest]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_consumer_lag_manifest_validator() -> ConsumerLagManifestValidator:
    return ConsumerLagManifestValidator(
        rules=[ConsumerLagManifestTitleLengthRule(max_length=86400), ConsumerLagManifestVisibleGuardRule(limit=120), ConsumerLagManifestCodePrefixRule(prefix="ACM")],
    )


class ConsumerLagManifestAdjuster(Protocol):
    """One step of the consumer lag manifest calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: ConsumerLagManifest, value: float) -> float: ...


@dataclass
class TieredConsumerLagManifestAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: ConsumerLagManifest, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class CapConsumerLagManifestAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: ConsumerLagManifest, value: float) -> float:
        return min(value, self.cap)


@dataclass
class MinimumConsumerLagManifestAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: ConsumerLagManifest, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class ConsumerLagManifestExpiresAtOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus expires at times {self.weight}"

    def adjust(self, item: ConsumerLagManifest, value: float) -> float:
        return value + float(item.expires_at) * self.weight


@dataclass
class ConsumerLagManifestEngine:
    """Runs the consumer lag manifest steps in order and keeps a trace of each."""

    steps: list[ConsumerLagManifestAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: ConsumerLagManifest) -> float:
        current = item.effective_value()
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

    def evaluate_all(self, items: list[ConsumerLagManifest]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_consumer_lag_manifest_engine() -> ConsumerLagManifestEngine:
    return ConsumerLagManifestEngine(
        steps=[TieredConsumerLagManifestAdjuster(bounds=[4336.0, 4364.0, 6586.0, 9330.0], rates=[1.2, 1.19, 1.05, 1.19]), CapConsumerLagManifestAdjuster(cap=15774.0), MinimumConsumerLagManifestAdjuster(minimum=3.1), ConsumerLagManifestExpiresAtOffsetAdjuster(weight=0.88)],
        trace=[],
        floor=3.3,
        ceiling=83411.1,
    )


@dataclass
class ConsumerLagManifestView:
    """How screens and exports show a consumer lag manifest."""

    code_text: str
    title_text: str
    dataset_id: str
    expires_at: str
    visible: str
    summary: str
    contact_email: str
    source: str
    freshness_hours: str
    weight_text: str
    unit: str
    status_label: str


def to_consumer_lag_manifest_view(item: ConsumerLagManifest) -> ConsumerLagManifestView:
    return ConsumerLagManifestView(
        code_text=truncate(item.code, 64),
        title_text=item.title,
        dataset_id=truncate(item.dataset_id, 40),
        expires_at=str(item.expires_at),
        visible=f"{item.visible}",
        summary=item.summary,
        contact_email=item.contact_email,
        source=truncate(item.source, 80),
        freshness_hours=str(item.freshness_hours),
        weight_text=format(item.weight, ".2f"),
        unit=item.unit,
        status_label=f"{item.status}".upper(),
    )


def to_consumer_lag_manifest_views(items: list[ConsumerLagManifest]) -> list[ConsumerLagManifestView]:
    views: list[ConsumerLagManifestView] = []
    for item in items:
        views.append(to_consumer_lag_manifest_view(item))
    return views


def sum_consumer_lag_manifest_view(view: ConsumerLagManifestView) -> float:
    parsed_expires_at = int(view.expires_at)
    parsed_freshness_hours = int(view.freshness_hours)
    parsed_weight = float(view.weight_text)
    return float(parsed_expires_at) + float(parsed_freshness_hours) + parsed_weight


@dataclass
class ConsumerLagManifestReport:
    """Totals of consumer lag manifests by source."""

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


def build_consumer_lag_manifest_report(
    title: str,
    items: list[ConsumerLagManifest],
    clock: Clock,
) -> ConsumerLagManifestReport:
    groups: dict[str, list[ConsumerLagManifest]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[ConsumerLagManifest] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.effective_value()), 2)
        counts[key] = len(members)
    return ConsumerLagManifestReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def consumer_lag_manifest_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 900:
        return 0
    return span // 3600


def consumer_lag_manifest_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 58132.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 58132.0:
            break
        spent += amount
        accepted += 1
    return accepted


def probe_consumer_lag_manifest() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("consumer-lag-manifest")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 4)
    except ValueError:
        return -1
    calls += used
    return calls

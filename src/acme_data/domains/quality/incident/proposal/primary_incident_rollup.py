"""Primary incident rollups: the record, its calculation, views, policies, and what it derives from other records.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.quality.expectation.segment.global_expectation_exception import GlobalExpectationException
from acme_data.domains.quality.expectation.segment.lenient_expectation_ledger import (
    classify_lenient_expectation_ledger,
)
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import round_to
from acme_data.kit.text import normalize, truncate


class PrimaryIncidentRollupStatus(StrEnum):
    """Where a primary incident rollup is in its life cycle."""

    DRAFT = "draft"
    PENDING = "pending"
    ACTIVE = "active"
    SUSPENDED = "suspended"
    CLOSED = "closed"


@dataclass
class PrimaryIncidentRollup:
    """A primary incident rollup. Its code is unique within a tenant."""

    code: str
    label: str
    created_at: int
    expires_at: int
    grace_days: int
    ratio: float
    minimum: float
    job_id: str
    watermark: int
    tags: list[str]
    dataset_id: str
    status: PrimaryIncidentRollupStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case PrimaryIncidentRollupStatus.CLOSED:
                return True
        return False

    def can_move_to(self, next_: PrimaryIncidentRollupStatus) -> bool:
        match self.status:
            case PrimaryIncidentRollupStatus.DRAFT:
                match next_:
                    case PrimaryIncidentRollupStatus.ACTIVE | PrimaryIncidentRollupStatus.SUSPENDED:
                        return True
                return False
            case PrimaryIncidentRollupStatus.PENDING:
                return next_ == PrimaryIncidentRollupStatus.SUSPENDED
            case PrimaryIncidentRollupStatus.ACTIVE:
                return next_ == PrimaryIncidentRollupStatus.SUSPENDED
            case PrimaryIncidentRollupStatus.SUSPENDED:
                match next_:
                    case PrimaryIncidentRollupStatus.CLOSED:
                        return True
                return False
        return False

    def move_to(self, next_: PrimaryIncidentRollupStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"primary incident rollup {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.created_at = int(time.time())

    def display_label(self) -> str:
        return f"{self.code} [{self.label}]"

    def has_tag(self, tag: str) -> bool:
        for candidate in self.tags:
            if normalize(candidate) == normalize(tag):
                return True
        return False

    def weighted_value(self) -> float:
        return round(float(self.created_at) - self.minimum, 2)

    def copy(self) -> PrimaryIncidentRollup:
        return PrimaryIncidentRollup(
            code=self.code,
            label=self.label,
            created_at=self.created_at,
            expires_at=self.expires_at,
            grace_days=self.grace_days,
            ratio=self.ratio,
            minimum=self.minimum,
            job_id=self.job_id,
            watermark=self.watermark,
            tags=self.tags,
            dataset_id=self.dataset_id,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.label)


def new_primary_incident_rollup(code: str, label: str) -> PrimaryIncidentRollup:
    """Starts a primary incident rollup in status draft."""
    return PrimaryIncidentRollup(
        code=code,
        label=label,
        created_at=0,
        expires_at=0,
        grace_days=0,
        ratio=0.0,
        minimum=0.0,
        job_id="",
        watermark=0,
        tags=[],
        dataset_id="",
        status=PrimaryIncidentRollupStatus.DRAFT,
    )


class PrimaryIncidentRollupStep(Protocol):
    """One step of the primary incident rollup calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: PrimaryIncidentRollup, value: float) -> float: ...


@dataclass
class PrimaryIncidentRollupGraceDaysOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus grace days times {self.weight}"

    def adjust(self, item: PrimaryIncidentRollup, value: float) -> float:
        return value + float(item.grace_days) * self.weight


@dataclass
class CapPrimaryIncidentRollupAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: PrimaryIncidentRollup, value: float) -> float:
        return min(value, self.cap)


@dataclass
class FlaggedPrimaryIncidentRollupAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: PrimaryIncidentRollup, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class TieredPrimaryIncidentRollupAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: PrimaryIncidentRollup, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class LabelPrimaryIncidentRollupAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by label"

    def adjust(self, item: PrimaryIncidentRollup, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class RoundingPrimaryIncidentRollupAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: PrimaryIncidentRollup, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class PrimaryIncidentRollupEngine:
    """Runs the primary incident rollup steps in order and keeps a trace of each."""

    steps: list[PrimaryIncidentRollupStep]
    trace: list[str]
    floor: float
    ceiling: float

    def price(self, item: PrimaryIncidentRollup) -> float:
        current = item.weighted_value()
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

    def evaluate_all(self, items: list[PrimaryIncidentRollup]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.price(item)
        return results


def default_primary_incident_rollup_engine(flags: Registry) -> PrimaryIncidentRollupEngine:
    return PrimaryIncidentRollupEngine(
        steps=[PrimaryIncidentRollupGraceDaysOffsetAdjuster(weight=0.53), CapPrimaryIncidentRollupAdjuster(cap=6690.0), FlaggedPrimaryIncidentRollupAdjuster(flags=flags, flag="primary-incident-rollup-lenient", percent=5.6), TieredPrimaryIncidentRollupAdjuster(bounds=[501.0, 4801.0], rates=[1.18, 0.86]), LabelPrimaryIncidentRollupAdjuster(factors={"east": 0.78}), RoundingPrimaryIncidentRollupAdjuster(step=5.0)],
        trace=[],
        floor=3.1,
        ceiling=62417.7,
    )


@dataclass
class PrimaryIncidentRollupView:
    """How screens and exports show a primary incident rollup."""

    code: str
    label_text: str
    created_at_text: str
    expires_at: str
    grace_days: str
    ratio: str
    minimum: str
    job_id_text: str
    watermark: str
    dataset_id_text: str
    status_label: str


def to_primary_incident_rollup_view(item: PrimaryIncidentRollup) -> PrimaryIncidentRollupView:
    return PrimaryIncidentRollupView(
        code=truncate(item.code, 40),
        label_text=item.label,
        created_at_text=str(item.created_at),
        expires_at=str(item.expires_at),
        grace_days=str(item.grace_days),
        ratio=format(item.ratio, ".2f"),
        minimum=format(item.minimum, ".2f"),
        job_id_text=item.job_id,
        watermark=str(item.watermark),
        dataset_id_text=item.dataset_id,
        status_label=f"{item.status}".upper(),
    )


def to_primary_incident_rollup_views(items: list[PrimaryIncidentRollup]) -> list[PrimaryIncidentRollupView]:
    views: list[PrimaryIncidentRollupView] = []
    for item in items:
        views.append(to_primary_incident_rollup_view(item))
    return views


def sum_primary_incident_rollup_view(view: PrimaryIncidentRollupView) -> float:
    parsed_created_at = int(view.created_at_text)
    parsed_expires_at = int(view.expires_at)
    parsed_grace_days = int(view.grace_days)
    return float(parsed_created_at) + float(parsed_expires_at) + float(parsed_grace_days)


def primary_incident_rollup_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 99310.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 99310.0:
            break
        spent += amount
        accepted += 1
    return accepted


def primary_incident_rollup_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 60:
        return 0
    return span // 3600


def summarize_global_expectation_exceptions_for_rollup(items: list[GlobalExpectationException]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.projected_total()
    return totals


def derive_primary_incident_rollups_from_exception(
    items: list[GlobalExpectationException],
) -> list[PrimaryIncidentRollup]:
    out: list[PrimaryIncidentRollup] = []
    for item in items:
        derived = new_primary_incident_rollup(item.code + "-copy", item.label())
        out.append(derived)
    return out


def split_primary_incident_rollup(item: PrimaryIncidentRollup) -> str:
    return classify_lenient_expectation_ledger(item.weighted_value())

"""Strict cursor overrides: the record, its calculation, policies, and what it derives from other records."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.ingestion.backfill.request.backfill_quota import BackfillQuota
from acme_data.domains.ingestion.backfill.request.primary_backfill_request import (
    normalize_primary_backfill_request_code,
)
from acme_data.kit.numbers import clamp, round_to
from acme_data.kit.text import normalize


class StrictCursorOverrideStatus(StrEnum):
    """Where a strict cursor override is in its life cycle."""

    CREATED = "created"
    VALIDATED = "validated"
    PUBLISHED = "published"
    RETIRED = "retired"


@dataclass
class StrictCursorOverride:
    """A strict cursor override as the cursor team keeps it."""

    code: str
    name: str
    description: str
    version: int
    visible: bool
    score: float
    channel: str
    active: bool
    attributes: dict[str, str]
    reviewer: str
    status: StrictCursorOverrideStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case StrictCursorOverrideStatus.RETIRED:
                return True
        return False

    def can_move_to(self, next_: StrictCursorOverrideStatus) -> bool:
        match self.status:
            case StrictCursorOverrideStatus.CREATED:
                match next_:
                    case StrictCursorOverrideStatus.VALIDATED | StrictCursorOverrideStatus.PUBLISHED:
                        return True
                return False
            case StrictCursorOverrideStatus.VALIDATED:
                return next_ == StrictCursorOverrideStatus.PUBLISHED or next_ == StrictCursorOverrideStatus.RETIRED
            case StrictCursorOverrideStatus.PUBLISHED:
                match next_:
                    case StrictCursorOverrideStatus.RETIRED:
                        return True
                return False
        return False

    def move_to(self, next_: StrictCursorOverrideStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"strict cursor override {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.version += 1

    def label(self) -> str:
        return f"{'strict cursor override'} {self.code}"

    def attribute(self, key: str, fallback: str) -> str:
        found = self.attributes.get(key)
        if found is None:
            return fallback
        if found.strip() == "":
            return fallback
        return found

    def effective_value(self) -> float:
        return round(float(self.version) + self.score, 2)

    def copy(self) -> StrictCursorOverride:
        return StrictCursorOverride(
            code=self.code,
            name=self.name,
            description=self.description,
            version=self.version,
            visible=self.visible,
            score=self.score,
            channel=self.channel,
            active=self.active,
            attributes=self.attributes,
            reviewer=self.reviewer,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.channel)


def new_strict_cursor_override(code: str, name: str) -> StrictCursorOverride:
    """Starts a strict cursor override in status created."""
    return StrictCursorOverride(
        code=code,
        name=name,
        description="",
        version=0,
        visible=False,
        score=0.0,
        channel="",
        active=False,
        attributes={},
        reviewer="",
        status=StrictCursorOverrideStatus.CREATED,
    )


class StrictCursorOverrideAdjuster(Protocol):
    """One step of the strict cursor override calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: StrictCursorOverride, value: float) -> float: ...


@dataclass
class CapStrictCursorOverrideAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: StrictCursorOverride, value: float) -> float:
        return min(value, self.cap)


@dataclass
class RoundingStrictCursorOverrideAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: StrictCursorOverride, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class TieredStrictCursorOverrideAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: StrictCursorOverride, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class StrictCursorOverrideEngine:
    """Runs the strict cursor override steps in order and keeps a trace of each."""

    steps: list[StrictCursorOverrideAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def price(self, item: StrictCursorOverride) -> float:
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

    def evaluate_all(self, items: list[StrictCursorOverride]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.price(item)
        return results


def default_strict_cursor_override_engine() -> StrictCursorOverrideEngine:
    return StrictCursorOverrideEngine(
        steps=[CapStrictCursorOverrideAdjuster(cap=40869.0), RoundingStrictCursorOverrideAdjuster(step=0.1), TieredStrictCursorOverrideAdjuster(bounds=[4870.0, 5276.0], rates=[0.88, 1.12])],
        trace=[],
        floor=2.6,
        ceiling=69137.4,
    )


def strict_cursor_override_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 300:
        return 0
    return span // 3600


def strict_cursor_override_bucket(value: float) -> str:
    lower = round_to(value - 2.5, 5.0)
    return f"{lower}-{lower + 5.0}"


def normalize_strict_cursor_override_code(code: str) -> str:
    """Puts a strict cursor override code in its canonical SCO- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("SCO-"):
        return clean
    return f"SCO-{clean.replace(' ', '-')}"


def strict_cursor_override_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 99)) * 0.36
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def summarize_backfill_quotas_for_override(items: list[BackfillQuota]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.projected_value()
    return totals


def derive_strict_cursor_overrides_from_quota(items: list[BackfillQuota]) -> list[StrictCursorOverride]:
    out: list[StrictCursorOverride] = []
    for item in items:
        derived = new_strict_cursor_override(item.code + "-next", item.display_label())
        out.append(derived)
    return out


def project_strict_cursor_override(item: StrictCursorOverride) -> str:
    return normalize_primary_backfill_request_code(item.code)

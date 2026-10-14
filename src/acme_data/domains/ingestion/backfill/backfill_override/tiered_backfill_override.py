"""Tiered backfill overrides: the record, its validation rules, calculation, views, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.numbers import clamp, clamp_float, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize, truncate


class TieredBackfillOverrideStatus(StrEnum):
    """Where a tiered backfill override is in its life cycle."""

    PROPOSED = "proposed"
    APPROVED = "approved"
    REJECTED = "rejected"
    WITHDRAWN = "withdrawn"


@dataclass
class TieredBackfillOverride:
    """The record of a tiered backfill override and its current status."""

    code: str
    name: str
    owner_id: str
    approved: bool
    currency: str
    dataset_id: str
    starts_at: int
    status: TieredBackfillOverrideStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case TieredBackfillOverrideStatus.WITHDRAWN:
                return True
        return False

    def can_move_to(self, next_: TieredBackfillOverrideStatus) -> bool:
        match self.status:
            case TieredBackfillOverrideStatus.PROPOSED:
                match next_:
                    case TieredBackfillOverrideStatus.REJECTED | TieredBackfillOverrideStatus.WITHDRAWN:
                        return True
                return False
            case TieredBackfillOverrideStatus.APPROVED:
                match next_:
                    case TieredBackfillOverrideStatus.REJECTED | TieredBackfillOverrideStatus.WITHDRAWN:
                        return True
                return False
            case TieredBackfillOverrideStatus.REJECTED:
                return next_ == TieredBackfillOverrideStatus.WITHDRAWN
        return False

    def move_to(self, next_: TieredBackfillOverrideStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"tiered backfill override {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.starts_at = int(time.time())

    def label(self) -> str:
        return f"{self.code} [{self.name}]"

    def measured_value(self) -> float:
        return float(self.starts_at)

    def copy(self) -> TieredBackfillOverride:
        return TieredBackfillOverride(
            code=self.code,
            name=self.name,
            owner_id=self.owner_id,
            approved=self.approved,
            currency=self.currency,
            dataset_id=self.dataset_id,
            starts_at=self.starts_at,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.name)


def new_tiered_backfill_override(code: str, name: str) -> TieredBackfillOverride:
    """Starts a tiered backfill override in status proposed."""
    return TieredBackfillOverride(
        code=code,
        name=name,
        owner_id="",
        approved=False,
        currency="",
        dataset_id="",
        starts_at=0,
        status=TieredBackfillOverrideStatus.PROPOSED,
    )


class TieredBackfillOverrideRule(Protocol):
    """A rule a tiered backfill override must pass. Check returns its problems, or none."""

    def check(self, item: TieredBackfillOverride) -> list[str]: ...


@dataclass
class TieredBackfillOverrideCurrencyLengthRule:
    max_length: int

    def check(self, item: TieredBackfillOverride) -> list[str]:
        size = len(item.currency)
        if size > self.max_length:
            return [f"currency is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class TieredBackfillOverrideRequiredNameRule:
    message: str

    def check(self, item: TieredBackfillOverride) -> list[str]:
        if item.name.strip() == "":
            return [self.message]
        return []


@dataclass
class TieredBackfillOverrideApprovedGuardRule:
    limit: int

    def check(self, item: TieredBackfillOverride) -> list[str]:
        if item.approved and item.starts_at > self.limit:
            return [f"starts at {item.starts_at} exceeds {self.limit} while approved"]
        return []


@dataclass
class TieredBackfillOverrideAllowedDatasetIdRule:
    allowed: list[str]

    def check(self, item: TieredBackfillOverride) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.dataset_id) in self.allowed:
            return [f"dataset id {item.dataset_id} is out of range"]
        return []


@dataclass
class TieredBackfillOverrideValidator:
    """Runs every rule of a tiered backfill override."""

    rules: list[TieredBackfillOverrideRule]

    def validate(self, item: TieredBackfillOverride) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: TieredBackfillOverride) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[TieredBackfillOverride]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_tiered_backfill_override_validator() -> TieredBackfillOverrideValidator:
    return TieredBackfillOverrideValidator(
        rules=[TieredBackfillOverrideCurrencyLengthRule(max_length=120), TieredBackfillOverrideRequiredNameRule(message="tiered backfill override needs an entry"), TieredBackfillOverrideApprovedGuardRule(limit=3600), TieredBackfillOverrideAllowedDatasetIdRule(allowed=[])],
    )


class TieredBackfillOverrideFactor(Protocol):
    """One step of the tiered backfill override calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: TieredBackfillOverride, value: float) -> float: ...


@dataclass
class RoundingTieredBackfillOverrideAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: TieredBackfillOverride, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class NameTieredBackfillOverrideAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by name"

    def adjust(self, item: TieredBackfillOverride, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class MinimumTieredBackfillOverrideAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: TieredBackfillOverride, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class TieredBackfillOverrideStartsAtOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus starts at times {self.weight}"

    def adjust(self, item: TieredBackfillOverride, value: float) -> float:
        return value + float(item.starts_at) * self.weight


@dataclass
class TieredBackfillOverrideEngine:
    """Runs the tiered backfill override steps in order and keeps a trace of each."""

    steps: list[TieredBackfillOverrideFactor]
    trace: list[str]
    floor: float
    ceiling: float

    def price(self, item: TieredBackfillOverride) -> float:
        current = item.measured_value()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[TieredBackfillOverride]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.price(item)
        return results


def default_tiered_backfill_override_engine() -> TieredBackfillOverrideEngine:
    return TieredBackfillOverrideEngine(
        steps=[RoundingTieredBackfillOverrideAdjuster(step=0.1), NameTieredBackfillOverrideAdjuster(factors={"east": 1.28}), MinimumTieredBackfillOverrideAdjuster(minimum=26.9), TieredBackfillOverrideStartsAtOffsetAdjuster(weight=1.58)],
        trace=[],
        floor=1.1,
        ceiling=42576.6,
    )


@dataclass
class TieredBackfillOverrideView:
    """How screens and exports show a tiered backfill override."""

    code: str
    name: str
    owner_id: str
    approved_text: str
    currency: str
    dataset_id: str
    starts_at: str
    status_label: str


def to_tiered_backfill_override_view(item: TieredBackfillOverride) -> TieredBackfillOverrideView:
    return TieredBackfillOverrideView(
        code=item.code,
        name=item.name,
        owner_id=truncate(item.owner_id, 40),
        approved_text=f"{item.approved}",
        currency=item.currency,
        dataset_id=item.dataset_id,
        starts_at=str(item.starts_at),
        status_label=f"{item.status}".upper(),
    )


def to_tiered_backfill_override_views(items: list[TieredBackfillOverride]) -> list[TieredBackfillOverrideView]:
    views: list[TieredBackfillOverrideView] = []
    for item in items:
        views.append(to_tiered_backfill_override_view(item))
    return views


def sum_tiered_backfill_override_view(view: TieredBackfillOverrideView) -> float:
    parsed_starts_at = int(view.starts_at)
    return float(parsed_starts_at)


def tiered_backfill_override_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 10)) * 1.25
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def probe_tiered_backfill_override() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("tiered-backfill-override")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 5)
    except ValueError:
        return -1
    calls += used
    return calls

"""Warehouse credit templates: the record, its validation rules, calculation, policies, and what it derives from other
records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.costops.idle_cluster.tier.legacy_idle_cluster_tier import (
    LegacyIdleClusterTier,
    legacy_idle_cluster_tier_bucket,
)
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize


class WarehouseCreditTemplateStatus(StrEnum):
    """Where a warehouse credit template is in its life cycle."""

    REQUESTED = "requested"
    GRANTED = "granted"
    REVOKED = "revoked"
    EXPIRED = "expired"


@dataclass
class WarehouseCreditTemplate:
    """A warehouse credit template as the warehouse credit team keeps it."""

    code: str
    title: str
    dataset_id: str
    checksum: str
    channel: str
    discount: float
    external_ref: str
    partition: str
    pinned: bool
    segment: str
    status: WarehouseCreditTemplateStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case WarehouseCreditTemplateStatus.EXPIRED:
                return True
        return False

    def can_move_to(self, next_: WarehouseCreditTemplateStatus) -> bool:
        match self.status:
            case WarehouseCreditTemplateStatus.REQUESTED:
                match next_:
                    case WarehouseCreditTemplateStatus.GRANTED | WarehouseCreditTemplateStatus.REVOKED:
                        return True
                return False
            case WarehouseCreditTemplateStatus.GRANTED:
                return next_ == WarehouseCreditTemplateStatus.REVOKED or next_ == WarehouseCreditTemplateStatus.EXPIRED
            case WarehouseCreditTemplateStatus.REVOKED:
                return next_ == WarehouseCreditTemplateStatus.EXPIRED
        return False

    def move_to(self, next_: WarehouseCreditTemplateStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"warehouse credit template {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code} [{self.title}]"

    def measured_value(self) -> float:
        return self.discount

    def copy(self) -> WarehouseCreditTemplate:
        return WarehouseCreditTemplate(
            code=self.code,
            title=self.title,
            dataset_id=self.dataset_id,
            checksum=self.checksum,
            channel=self.channel,
            discount=self.discount,
            external_ref=self.external_ref,
            partition=self.partition,
            pinned=self.pinned,
            segment=self.segment,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.channel)


def new_warehouse_credit_template(code: str, title: str) -> WarehouseCreditTemplate:
    """Starts a warehouse credit template in status requested."""
    return WarehouseCreditTemplate(
        code=code,
        title=title,
        dataset_id="",
        checksum="",
        channel="",
        discount=0.0,
        external_ref="",
        partition="",
        pinned=False,
        segment="",
        status=WarehouseCreditTemplateStatus.REQUESTED,
    )


class WarehouseCreditTemplateRule(Protocol):
    """A rule a warehouse credit template must pass. Check returns its problems, or none."""

    def check(self, item: WarehouseCreditTemplate) -> list[str]: ...


@dataclass
class WarehouseCreditTemplateRequiredCodeRule:
    message: str

    def check(self, item: WarehouseCreditTemplate) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class WarehouseCreditTemplateCodePrefixRule:
    prefix: str

    def check(self, item: WarehouseCreditTemplate) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class WarehouseCreditTemplateRequiredTitleRule:
    message: str

    def check(self, item: WarehouseCreditTemplate) -> list[str]:
        if item.title.strip() == "":
            return [self.message]
        return []


@dataclass
class WarehouseCreditTemplatePinnedGuardRule:
    limit: float

    def check(self, item: WarehouseCreditTemplate) -> list[str]:
        if item.pinned and item.discount > self.limit:
            return [f"discount {item.discount} exceeds {self.limit} while pinned"]
        return []


@dataclass
class WarehouseCreditTemplateValidator:
    """Runs every rule of a warehouse credit template."""

    rules: list[WarehouseCreditTemplateRule]

    def validate(self, item: WarehouseCreditTemplate) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: WarehouseCreditTemplate) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[WarehouseCreditTemplate]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_warehouse_credit_template_validator() -> WarehouseCreditTemplateValidator:
    return WarehouseCreditTemplateValidator(
        rules=[WarehouseCreditTemplateRequiredCodeRule(message="warehouse credit template needs a value"), WarehouseCreditTemplateCodePrefixRule(prefix="OPS"), WarehouseCreditTemplateRequiredTitleRule(message="warehouse credit template needs a value"), WarehouseCreditTemplatePinnedGuardRule(limit=1.6)],
    )


class WarehouseCreditTemplateStep(Protocol):
    """One step of the warehouse credit template calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: WarehouseCreditTemplate, value: float) -> float: ...


@dataclass
class TieredWarehouseCreditTemplateAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: WarehouseCreditTemplate, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class FlaggedWarehouseCreditTemplateAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: WarehouseCreditTemplate, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class MinimumWarehouseCreditTemplateAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: WarehouseCreditTemplate, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class WarehouseCreditTemplateDiscountOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus discount times {self.weight}"

    def adjust(self, item: WarehouseCreditTemplate, value: float) -> float:
        return value + item.discount * self.weight


@dataclass
class RoundingWarehouseCreditTemplateAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: WarehouseCreditTemplate, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class WarehouseCreditTemplateEngine:
    """Runs the warehouse credit template steps in order and keeps a trace of each."""

    steps: list[WarehouseCreditTemplateStep]
    trace: list[str]
    floor: float
    ceiling: float

    def run(self, item: WarehouseCreditTemplate) -> float:
        current = item.measured_value()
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

    def evaluate_all(self, items: list[WarehouseCreditTemplate]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.run(item)
        return results


def default_warehouse_credit_template_engine(flags: Registry) -> WarehouseCreditTemplateEngine:
    return WarehouseCreditTemplateEngine(
        steps=[TieredWarehouseCreditTemplateAdjuster(bounds=[2804.0, 5488.0], rates=[0.82, 1.05]), FlaggedWarehouseCreditTemplateAdjuster(flags=flags, flag="warehouse-credit-template-batched", percent=8.9), MinimumWarehouseCreditTemplateAdjuster(minimum=22.9), WarehouseCreditTemplateDiscountOffsetAdjuster(weight=1.31), RoundingWarehouseCreditTemplateAdjuster(step=0.05)],
        trace=[],
        floor=3.8,
        ceiling=79626.6,
    )


def probe_warehouse_credit_template() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("warehouse-credit-template")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 1)
    except ValueError:
        return -1
    calls += used
    return calls


def warehouse_credit_template_bucket(value: float) -> str:
    lower = round_to(value - 25.0, 50.0)
    return f"{lower}-{lower + 50.0}"


def warehouse_credit_template_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 9)) * 2.63
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def summarize_legacy_idle_cluster_tiers_for_template(items: list[LegacyIdleClusterTier]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.net_volume()
    return totals


def derive_warehouse_credit_templates_from_tier(
    items: list[LegacyIdleClusterTier],
) -> list[WarehouseCreditTemplate]:
    out: list[WarehouseCreditTemplate] = []
    for item in items:
        derived = new_warehouse_credit_template(item.code + "-next", item.label())
        out.append(derived)
    return out


def reconcile_warehouse_credit_template(item: WarehouseCreditTemplate) -> str:
    return legacy_idle_cluster_tier_bucket(item.measured_value())

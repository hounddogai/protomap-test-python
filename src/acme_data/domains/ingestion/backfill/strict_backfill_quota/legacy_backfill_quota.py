"""Legacy backfill quotas: the record, its validation rules, calculation, policies, and what it derives from other
records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.ingestion.mapping.mapping_snapshot.fallback_mapping_window import (
    FallbackMappingWindow,
    classify_fallback_mapping_window,
)
from acme_data.domains.ingestion.sync_run.record_item.lenient_sync_run_manifest import (
    lenient_sync_run_manifest_bucket,
)
from acme_data.domains.ingestion.sync_run.record_item.scheduled_sync_run_record import ScheduledSyncRunRecord
from acme_data.kit.collections import unique_strings
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize


class LegacyBackfillQuotaStatus(StrEnum):
    """Where a legacy backfill quota is in its life cycle."""

    NEW = "new"
    QUEUED = "queued"
    RUNNING = "running"
    DONE = "done"
    FAILED = "failed"


@dataclass
class LegacyBackfillQuota:
    """A legacy backfill quota as the backfill team keeps it."""

    code: str
    label: str
    ceiling: float
    category: str
    window_days: int
    ratio: float
    status: LegacyBackfillQuotaStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case LegacyBackfillQuotaStatus.FAILED:
                return True
        return False

    def can_move_to(self, next_: LegacyBackfillQuotaStatus) -> bool:
        match self.status:
            case LegacyBackfillQuotaStatus.NEW:
                match next_:
                    case LegacyBackfillQuotaStatus.DONE | LegacyBackfillQuotaStatus.FAILED:
                        return True
                return False
            case LegacyBackfillQuotaStatus.QUEUED:
                return next_ == LegacyBackfillQuotaStatus.DONE
            case LegacyBackfillQuotaStatus.RUNNING:
                return next_ == LegacyBackfillQuotaStatus.DONE or next_ == LegacyBackfillQuotaStatus.FAILED
            case LegacyBackfillQuotaStatus.DONE:
                return next_ == LegacyBackfillQuotaStatus.FAILED
        return False

    def move_to(self, next_: LegacyBackfillQuotaStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"legacy backfill quota {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{'legacy backfill quota'} {self.code}"

    def adjusted_load(self) -> float:
        return round(self.ratio - float(self.window_days), 2)

    def copy(self) -> LegacyBackfillQuota:
        return LegacyBackfillQuota(
            code=self.code,
            label=self.label,
            ceiling=self.ceiling,
            category=self.category,
            window_days=self.window_days,
            ratio=self.ratio,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.category)


def new_legacy_backfill_quota(code: str, label: str) -> LegacyBackfillQuota:
    """Starts a legacy backfill quota in status new."""
    return LegacyBackfillQuota(
        code=code,
        label=label,
        ceiling=0.0,
        category="",
        window_days=0,
        ratio=0.0,
        status=LegacyBackfillQuotaStatus.NEW,
    )


class LegacyBackfillQuotaRule(Protocol):
    """A rule a legacy backfill quota must pass. Check returns its problems, or none."""

    def check(self, item: LegacyBackfillQuota) -> list[str]: ...


@dataclass
class LegacyBackfillQuotaWindowDaysRangeRule:
    min: int
    max: int

    def check(self, item: LegacyBackfillQuota) -> list[str]:
        value = item.window_days
        problems: list[str] = []
        if value < self.min:
            problems.append(f"window days {value} is below {self.min}")
        if value > self.max:
            problems.append(f"window days {value} is above {self.max}")
        return problems


@dataclass
class LegacyBackfillQuotaAllowedCategoryRule:
    allowed: list[str]

    def check(self, item: LegacyBackfillQuota) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.category) in self.allowed:
            return [f"category {item.category} is above maximum"]
        return []


@dataclass
class LegacyBackfillQuotaCodeLengthRule:
    max_length: int

    def check(self, item: LegacyBackfillQuota) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class LegacyBackfillQuotaValidator:
    """Runs every rule of a legacy backfill quota."""

    rules: list[LegacyBackfillQuotaRule]

    def validate(self, item: LegacyBackfillQuota) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: LegacyBackfillQuota) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[LegacyBackfillQuota]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_legacy_backfill_quota_validator() -> LegacyBackfillQuotaValidator:
    return LegacyBackfillQuotaValidator(
        rules=[LegacyBackfillQuotaWindowDaysRangeRule(min=80, max=120), LegacyBackfillQuotaAllowedCategoryRule(allowed=["seasonal"]), LegacyBackfillQuotaCodeLengthRule(max_length=120)],
    )


class LegacyBackfillQuotaModifier(Protocol):
    """One step of the legacy backfill quota calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: LegacyBackfillQuota, value: float) -> float: ...


@dataclass
class CategoryLegacyBackfillQuotaAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by category"

    def adjust(self, item: LegacyBackfillQuota, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class RoundingLegacyBackfillQuotaAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: LegacyBackfillQuota, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class PercentLegacyBackfillQuotaAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: LegacyBackfillQuota, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class FlaggedLegacyBackfillQuotaAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: LegacyBackfillQuota, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class TieredLegacyBackfillQuotaAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: LegacyBackfillQuota, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class MinimumLegacyBackfillQuotaAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: LegacyBackfillQuota, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class LegacyBackfillQuotaEngine:
    """Runs the legacy backfill quota steps in order and keeps a trace of each."""

    steps: list[LegacyBackfillQuotaModifier]
    trace: list[str]
    floor: float
    ceiling: float

    def price(self, item: LegacyBackfillQuota) -> float:
        current = item.adjusted_load()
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

    def evaluate_all(self, items: list[LegacyBackfillQuota]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.price(item)
        return results


def default_legacy_backfill_quota_engine(flags: Registry) -> LegacyBackfillQuotaEngine:
    return LegacyBackfillQuotaEngine(
        steps=[CategoryLegacyBackfillQuotaAdjuster(factors={"east": 1.23, "online": 1.31, "central": 1.15}), RoundingLegacyBackfillQuotaAdjuster(step=0.5), PercentLegacyBackfillQuotaAdjuster(percent=-24.5), FlaggedLegacyBackfillQuotaAdjuster(flags=flags, flag="legacy-backfill-quota-lenient", percent=0.6), TieredLegacyBackfillQuotaAdjuster(bounds=[772.0, 6145.0], rates=[0.96, 1.07]), MinimumLegacyBackfillQuotaAdjuster(minimum=1.4)],
        trace=[],
        floor=0.5,
        ceiling=69652.3,
    )


def merge_legacy_backfill_quota_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def probe_legacy_backfill_quota() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("legacy-backfill-quota")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 3)
    except ValueError:
        return -1
    calls += used
    return calls


def summarize_scheduled_sync_run_records_for_quota(items: list[ScheduledSyncRunRecord]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.net_value()
    return totals


def derive_legacy_backfill_quotas_from_record(items: list[ScheduledSyncRunRecord]) -> list[LegacyBackfillQuota]:
    out: list[LegacyBackfillQuota] = []
    for item in items:
        derived = new_legacy_backfill_quota(item.code + "-next", item.label())
        out.append(derived)
    return out


def allocate_legacy_backfill_quota(item: LegacyBackfillQuota) -> str:
    return lenient_sync_run_manifest_bucket(item.adjusted_load())


def summarize_fallback_mapping_windows_for_quota(items: list[FallbackMappingWindow]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.effective_total()
    return totals


def derive_legacy_backfill_quotas_from_window(items: list[FallbackMappingWindow]) -> list[LegacyBackfillQuota]:
    out: list[LegacyBackfillQuota] = []
    for item in items:
        derived = new_legacy_backfill_quota(item.code + "-copy", item.label())
        out.append(derived)
    return out


def compute_legacy_backfill_quota(item: LegacyBackfillQuota) -> str:
    return classify_fallback_mapping_window(item.adjusted_load())

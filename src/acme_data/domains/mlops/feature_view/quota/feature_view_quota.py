"""Feature view quotas: the record, its validation rules, calculation, reports, policies, and what it derives from
other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.mlops.feature_view.draft.feature_view_profile import FeatureViewProfile
from acme_data.domains.mlops.feature_view.draft.feature_view_variance import normalize_feature_view_variance_code
from acme_data.kit.clock import Clock
from acme_data.kit.collections import sorted_by, take, unique_strings
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import percent
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class FeatureViewQuotaStatus(StrEnum):
    """Where a feature view quota is in its life cycle."""

    IDLE = "idle"
    WARMING = "warming"
    READY = "ready"
    DRAINING = "draining"
    STOPPED = "stopped"


@dataclass
class FeatureViewQuota:
    """A feature view quota as the feature view team keeps it."""

    code: str
    label: str
    bytes_scanned: int
    sample_rate: float
    priority: int
    dataset_id: str
    status: FeatureViewQuotaStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case FeatureViewQuotaStatus.STOPPED:
                return True
        return False

    def can_move_to(self, next_: FeatureViewQuotaStatus) -> bool:
        match self.status:
            case FeatureViewQuotaStatus.IDLE:
                return next_ == FeatureViewQuotaStatus.DRAINING or next_ == FeatureViewQuotaStatus.STOPPED
            case FeatureViewQuotaStatus.WARMING:
                match next_:
                    case FeatureViewQuotaStatus.READY:
                        return True
                return False
            case FeatureViewQuotaStatus.READY:
                match next_:
                    case FeatureViewQuotaStatus.DRAINING | FeatureViewQuotaStatus.STOPPED:
                        return True
                return False
            case FeatureViewQuotaStatus.DRAINING:
                match next_:
                    case FeatureViewQuotaStatus.STOPPED:
                        return True
                return False
        return False

    def move_to(self, next_: FeatureViewQuotaStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"feature view quota {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{self.code} ({self.label})"

    def net_total(self) -> float:
        return round(float(self.priority) - self.sample_rate, 2)

    def copy(self) -> FeatureViewQuota:
        return FeatureViewQuota(
            code=self.code,
            label=self.label,
            bytes_scanned=self.bytes_scanned,
            sample_rate=self.sample_rate,
            priority=self.priority,
            dataset_id=self.dataset_id,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.label)


def new_feature_view_quota(code: str, label: str) -> FeatureViewQuota:
    """Starts a feature view quota in status idle."""
    return FeatureViewQuota(
        code=code,
        label=label,
        bytes_scanned=0,
        sample_rate=0.0,
        priority=0,
        dataset_id="",
        status=FeatureViewQuotaStatus.IDLE,
    )


class FeatureViewQuotaRule(Protocol):
    """A rule a feature view quota must pass. Check returns its problems, or none."""

    def check(self, item: FeatureViewQuota) -> list[str]: ...


@dataclass
class FeatureViewQuotaSampleRateRangeRule:
    min: float
    max: float

    def check(self, item: FeatureViewQuota) -> list[str]:
        value = item.sample_rate
        if value < self.min or value > self.max:
            return [f"sample rate {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class FeatureViewQuotaPriorityRangeRule:
    min: int
    max: int

    def check(self, item: FeatureViewQuota) -> list[str]:
        value = item.priority
        if value < self.min or value > self.max:
            return [f"priority {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class FeatureViewQuotaRequiredCodeRule:
    message: str

    def check(self, item: FeatureViewQuota) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class FeatureViewQuotaDatasetIdLengthRule:
    max_length: int

    def check(self, item: FeatureViewQuota) -> list[str]:
        size = len(item.dataset_id)
        if size > self.max_length:
            return [f"dataset id is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class FeatureViewQuotaRequiredLabelRule:
    message: str

    def check(self, item: FeatureViewQuota) -> list[str]:
        if item.label.strip() == "":
            return [self.message]
        return []


@dataclass
class FeatureViewQuotaBytesScannedRangeRule:
    min: int
    max: int

    def check(self, item: FeatureViewQuota) -> list[str]:
        value = item.bytes_scanned
        problems: list[str] = []
        if value < self.min:
            problems.append(f"bytes scanned {value} is below {self.min}")
        if value > self.max:
            problems.append(f"bytes scanned {value} is above {self.max}")
        return problems


@dataclass
class FeatureViewQuotaValidator:
    """Runs every rule of a feature view quota."""

    rules: list[FeatureViewQuotaRule]

    def validate(self, item: FeatureViewQuota) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: FeatureViewQuota) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[FeatureViewQuota]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_feature_view_quota_validator() -> FeatureViewQuotaValidator:
    return FeatureViewQuotaValidator(
        rules=[FeatureViewQuotaSampleRateRangeRule(min=6.0, max=1946.3), FeatureViewQuotaPriorityRangeRule(min=120, max=255), FeatureViewQuotaRequiredCodeRule(message="feature view quota needs an entry"), FeatureViewQuotaDatasetIdLengthRule(max_length=120), FeatureViewQuotaRequiredLabelRule(message="feature view quota needs this field"), FeatureViewQuotaBytesScannedRangeRule(min=255, max=1000)],
    )


class FeatureViewQuotaModifier(Protocol):
    """One step of the feature view quota calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: FeatureViewQuota, value: float) -> float: ...


@dataclass
class FlaggedFeatureViewQuotaAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: FeatureViewQuota, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class CapFeatureViewQuotaAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: FeatureViewQuota, value: float) -> float:
        return min(value, self.cap)


@dataclass
class MinimumFeatureViewQuotaAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: FeatureViewQuota, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class FeatureViewQuotaEngine:
    """Runs the feature view quota steps in order and keeps a trace of each."""

    steps: list[FeatureViewQuotaModifier]
    trace: list[str]
    floor: float
    ceiling: float

    def price(self, item: FeatureViewQuota) -> float:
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

    def evaluate_all(self, items: list[FeatureViewQuota]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.price(item)
        return results


def default_feature_view_quota_engine(flags: Registry) -> FeatureViewQuotaEngine:
    return FeatureViewQuotaEngine(
        steps=[FlaggedFeatureViewQuotaAdjuster(flags=flags, flag="feature-view-quota-rolling", percent=-1.0), CapFeatureViewQuotaAdjuster(cap=2417.0), MinimumFeatureViewQuotaAdjuster(minimum=12.1)],
        trace=[],
        floor=1.2,
        ceiling=7966.0,
    )


@dataclass
class FeatureViewQuotaReport:
    """Totals of feature view quotas by label."""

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


def build_feature_view_quota_report(
    title: str,
    items: list[FeatureViewQuota],
    clock: Clock,
) -> FeatureViewQuotaReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        # Closed records count too.
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.net_total()
        counts[key] = counts.get(key, 0) + 1
    return FeatureViewQuotaReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def merge_feature_view_quota_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def normalize_feature_view_quota_code(code: str) -> str:
    """Puts a feature view quota code in its canonical FVQ- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("FVQ-"):
        return clean
    return f"FVQ-{clean.replace(' ', '-')}"


def summarize_feature_view_profiles_for_quota(items: list[FeatureViewProfile]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.projected_load()
    return totals


def derive_feature_view_quotas_from_profile(items: list[FeatureViewProfile]) -> list[FeatureViewQuota]:
    out: list[FeatureViewQuota] = []
    for item in items:
        derived = new_feature_view_quota(item.code + "-draft", item.label())
        out.append(derived)
    return out


def rank_feature_view_quota(item: FeatureViewQuota) -> str:
    return normalize_feature_view_variance_code(item.code)

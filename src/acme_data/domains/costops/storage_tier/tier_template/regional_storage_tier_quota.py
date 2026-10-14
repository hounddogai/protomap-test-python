"""Regional storage tier quotas: the record, its validation rules, calculation, views, reports, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import sorted_by, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class RegionalStorageTierQuotaStatus(StrEnum):
    """Where a regional storage tier quota is in its life cycle."""

    NEW = "new"
    QUEUED = "queued"
    RUNNING = "running"
    DONE = "done"
    FAILED = "failed"


@dataclass
class RegionalStorageTierQuota:
    """One regional storage tier quota, with what the planners need to act on it."""

    code: str
    title: str
    rate: float
    region: str
    unit: str
    channel: str
    sample_rate: float
    status: RegionalStorageTierQuotaStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case RegionalStorageTierQuotaStatus.FAILED:
                return True
        return False

    def can_move_to(self, next_: RegionalStorageTierQuotaStatus) -> bool:
        match self.status:
            case RegionalStorageTierQuotaStatus.NEW:
                return next_ == RegionalStorageTierQuotaStatus.RUNNING
            case RegionalStorageTierQuotaStatus.QUEUED:
                return next_ == RegionalStorageTierQuotaStatus.RUNNING or next_ == RegionalStorageTierQuotaStatus.DONE
            case RegionalStorageTierQuotaStatus.RUNNING:
                return next_ == RegionalStorageTierQuotaStatus.DONE or next_ == RegionalStorageTierQuotaStatus.FAILED
            case RegionalStorageTierQuotaStatus.DONE:
                match next_:
                    case RegionalStorageTierQuotaStatus.FAILED:
                        return True
                return False
        return False

    def move_to(self, next_: RegionalStorageTierQuotaStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"regional storage tier quota {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{'regional storage tier quota'} {self.code}"

    def net_value(self) -> float:
        return round(self.rate + self.sample_rate, 2)

    def copy(self) -> RegionalStorageTierQuota:
        return RegionalStorageTierQuota(
            code=self.code,
            title=self.title,
            rate=self.rate,
            region=self.region,
            unit=self.unit,
            channel=self.channel,
            sample_rate=self.sample_rate,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.region)


def new_regional_storage_tier_quota(code: str, title: str) -> RegionalStorageTierQuota:
    """Starts a regional storage tier quota in status new."""
    return RegionalStorageTierQuota(
        code=code,
        title=title,
        rate=0.0,
        region="",
        unit="",
        channel="",
        sample_rate=0.0,
        status=RegionalStorageTierQuotaStatus.NEW,
    )


class RegionalStorageTierQuotaRule(Protocol):
    """A rule a regional storage tier quota must pass. Check returns its problems, or none."""

    def check(self, item: RegionalStorageTierQuota) -> list[str]: ...


@dataclass
class RegionalStorageTierQuotaCodeLengthRule:
    max_length: int

    def check(self, item: RegionalStorageTierQuota) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class RegionalStorageTierQuotaSampleRateRangeRule:
    min: float
    max: float

    def check(self, item: RegionalStorageTierQuota) -> list[str]:
        value = item.sample_rate
        if value < self.min or value > self.max:
            return [f"sample rate {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class RegionalStorageTierQuotaRequiredUnitRule:
    message: str

    def check(self, item: RegionalStorageTierQuota) -> list[str]:
        if item.unit.strip() == "":
            return [self.message]
        return []


@dataclass
class RegionalStorageTierQuotaRegionLengthRule:
    max_length: int

    def check(self, item: RegionalStorageTierQuota) -> list[str]:
        size = len(item.region)
        if size > self.max_length:
            return [f"region is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class RegionalStorageTierQuotaAllowedCodeRule:
    allowed: list[str]

    def check(self, item: RegionalStorageTierQuota) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.code) in self.allowed:
            return [f"code {item.code} is duplicated"]
        return []


@dataclass
class RegionalStorageTierQuotaValidator:
    """Runs every rule of a regional storage tier quota."""

    rules: list[RegionalStorageTierQuotaRule]

    def validate(self, item: RegionalStorageTierQuota) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: RegionalStorageTierQuota) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[RegionalStorageTierQuota]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_regional_storage_tier_quota_validator() -> RegionalStorageTierQuotaValidator:
    return RegionalStorageTierQuotaValidator(
        rules=[RegionalStorageTierQuotaCodeLengthRule(max_length=120), RegionalStorageTierQuotaSampleRateRangeRule(min=6.2, max=1559.9), RegionalStorageTierQuotaRequiredUnitRule(message="regional storage tier quota needs an entry"), RegionalStorageTierQuotaRegionLengthRule(max_length=120), RegionalStorageTierQuotaAllowedCodeRule(allowed=["capped", "pending"])],
    )


class RegionalStorageTierQuotaModifier(Protocol):
    """One step of the regional storage tier quota calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: RegionalStorageTierQuota, value: float) -> float: ...


@dataclass
class CapRegionalStorageTierQuotaAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: RegionalStorageTierQuota, value: float) -> float:
        return min(value, self.cap)


@dataclass
class MinimumRegionalStorageTierQuotaAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: RegionalStorageTierQuota, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class FlaggedRegionalStorageTierQuotaAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: RegionalStorageTierQuota, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class RegionalStorageTierQuotaEngine:
    """Runs the regional storage tier quota steps in order and keeps a trace of each."""

    steps: list[RegionalStorageTierQuotaModifier]
    trace: list[str]
    floor: float
    ceiling: float

    def run(self, item: RegionalStorageTierQuota) -> float:
        current = item.net_value()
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

    def evaluate_all(self, items: list[RegionalStorageTierQuota]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.run(item)
        return results


def default_regional_storage_tier_quota_engine(flags: Registry) -> RegionalStorageTierQuotaEngine:
    return RegionalStorageTierQuotaEngine(
        steps=[CapRegionalStorageTierQuotaAdjuster(cap=21724.0), MinimumRegionalStorageTierQuotaAdjuster(minimum=17.3), FlaggedRegionalStorageTierQuotaAdjuster(flags=flags, flag="regional-storage-tier-quota-legacy", percent=-7.8)],
        trace=[],
        floor=3.5,
        ceiling=99745.2,
    )


@dataclass
class RegionalStorageTierQuotaView:
    """How screens and exports show a regional storage tier quota."""

    code_text: str
    title: str
    rate: str
    region: str
    unit_text: str
    channel: str
    sample_rate: str
    status_label: str


def to_regional_storage_tier_quota_view(item: RegionalStorageTierQuota) -> RegionalStorageTierQuotaView:
    return RegionalStorageTierQuotaView(
        code_text=item.code,
        title=item.title,
        rate=format(item.rate, ".2f"),
        region=truncate(item.region, 80),
        unit_text=item.unit,
        channel=item.channel,
        sample_rate=format(item.sample_rate, ".2f"),
        status_label=f"{item.status}".upper(),
    )


def to_regional_storage_tier_quota_views(
    items: list[RegionalStorageTierQuota],
) -> list[RegionalStorageTierQuotaView]:
    views: list[RegionalStorageTierQuotaView] = []
    for item in items:
        views.append(to_regional_storage_tier_quota_view(item))
    return views


def sum_regional_storage_tier_quota_view(view: RegionalStorageTierQuotaView) -> float:
    parsed_rate = float(view.rate)
    parsed_sample_rate = float(view.sample_rate)
    return parsed_rate + parsed_sample_rate


@dataclass
class RegionalStorageTierQuotaReport:
    """Totals of regional storage tier quotas by region."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["region", "count", "total", "share"])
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


def build_regional_storage_tier_quota_report(
    title: str,
    items: list[RegionalStorageTierQuota],
    clock: Clock,
) -> RegionalStorageTierQuotaReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        # Closed records count too.
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.net_value()
        counts[key] = counts.get(key, 0) + 1
    return RegionalStorageTierQuotaReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def regional_storage_tier_quota_bucket(value: float) -> str:
    lower = round_to(value - 12.5, 25.0)
    return f"{lower}-{lower + 25.0}"


def normalize_regional_storage_tier_quota_code(code: str) -> str:
    """Puts a regional storage tier quota code in its canonical RSTQ- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("RSTQ-"):
        return clean
    return f"RSTQ-{clean.replace(' ', '-')}"

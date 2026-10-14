"""Tiered exposure quotas: the record, its validation rules, calculation, views, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.flags import Registry
from acme_data.kit.numbers import round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize, truncate


class TieredExposureQuotaStatus(StrEnum):
    """Where a tiered exposure quota is in its life cycle."""

    CREATED = "created"
    VALIDATED = "validated"
    PUBLISHED = "published"
    RETIRED = "retired"


@dataclass
class TieredExposureQuota:
    """A tiered exposure quota as the exposure team keeps it."""

    code: str
    title: str
    batch_size: int
    priority: int
    updated_at: int
    status: TieredExposureQuotaStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case TieredExposureQuotaStatus.RETIRED:
                return True
        return False

    def can_move_to(self, next_: TieredExposureQuotaStatus) -> bool:
        match self.status:
            case TieredExposureQuotaStatus.CREATED:
                return next_ == TieredExposureQuotaStatus.PUBLISHED or next_ == TieredExposureQuotaStatus.RETIRED
            case TieredExposureQuotaStatus.VALIDATED:
                match next_:
                    case TieredExposureQuotaStatus.PUBLISHED | TieredExposureQuotaStatus.RETIRED:
                        return True
                return False
            case TieredExposureQuotaStatus.PUBLISHED:
                match next_:
                    case TieredExposureQuotaStatus.RETIRED:
                        return True
                return False
        return False

    def move_to(self, next_: TieredExposureQuotaStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"tiered exposure quota {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.updated_at = int(time.time())

    def label(self) -> str:
        return f"{self.code} [{self.title}]"

    def projected_volume(self) -> float:
        return round(float(self.priority) * float(self.batch_size), 2)

    def copy(self) -> TieredExposureQuota:
        return TieredExposureQuota(
            code=self.code,
            title=self.title,
            batch_size=self.batch_size,
            priority=self.priority,
            updated_at=self.updated_at,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.title)


def new_tiered_exposure_quota(code: str, title: str) -> TieredExposureQuota:
    """Starts a tiered exposure quota in status created."""
    return TieredExposureQuota(
        code=code,
        title=title,
        batch_size=0,
        priority=0,
        updated_at=0,
        status=TieredExposureQuotaStatus.CREATED,
    )


class TieredExposureQuotaRule(Protocol):
    """A rule a tiered exposure quota must pass. Check returns its problems, or none."""

    def check(self, item: TieredExposureQuota) -> list[str]: ...


@dataclass
class TieredExposureQuotaCodePrefixRule:
    prefix: str

    def check(self, item: TieredExposureQuota) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class TieredExposureQuotaTitleLengthRule:
    max_length: int

    def check(self, item: TieredExposureQuota) -> list[str]:
        size = len(item.title)
        if size > self.max_length:
            return [f"title is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class TieredExposureQuotaUpdatedAtRangeRule:
    min: int
    max: int

    def check(self, item: TieredExposureQuota) -> list[str]:
        value = item.updated_at
        problems: list[str] = []
        if value < self.min:
            problems.append(f"updated at {value} is below {self.min}")
        if value > self.max:
            problems.append(f"updated at {value} is above {self.max}")
        return problems


@dataclass
class TieredExposureQuotaRequiredCodeRule:
    message: str

    def check(self, item: TieredExposureQuota) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class TieredExposureQuotaCodeLengthRule:
    max_length: int

    def check(self, item: TieredExposureQuota) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class TieredExposureQuotaValidator:
    """Runs every rule of a tiered exposure quota."""

    rules: list[TieredExposureQuotaRule]

    def validate(self, item: TieredExposureQuota) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: TieredExposureQuota) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[TieredExposureQuota]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_tiered_exposure_quota_validator() -> TieredExposureQuotaValidator:
    return TieredExposureQuotaValidator(
        rules=[TieredExposureQuotaCodePrefixRule(prefix="OPS"), TieredExposureQuotaTitleLengthRule(max_length=32), TieredExposureQuotaUpdatedAtRangeRule(min=16, max=255), TieredExposureQuotaRequiredCodeRule(message="tiered exposure quota needs a value"), TieredExposureQuotaCodeLengthRule(max_length=120)],
    )


class TieredExposureQuotaFactor(Protocol):
    """One step of the tiered exposure quota calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: TieredExposureQuota, value: float) -> float: ...


@dataclass
class PercentTieredExposureQuotaAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: TieredExposureQuota, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class TieredExposureQuotaPriorityOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus priority times {self.weight}"

    def adjust(self, item: TieredExposureQuota, value: float) -> float:
        return value + float(item.priority) * self.weight


@dataclass
class MinimumTieredExposureQuotaAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: TieredExposureQuota, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class FlaggedTieredExposureQuotaAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: TieredExposureQuota, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class CapTieredExposureQuotaAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: TieredExposureQuota, value: float) -> float:
        return min(value, self.cap)


@dataclass
class RoundingTieredExposureQuotaAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: TieredExposureQuota, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class TieredExposureQuotaEngine:
    """Runs the tiered exposure quota steps in order and keeps a trace of each."""

    steps: list[TieredExposureQuotaFactor]
    trace: list[str]
    floor: float
    ceiling: float

    def run(self, item: TieredExposureQuota) -> float:
        current = item.projected_volume()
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

    def evaluate_all(self, items: list[TieredExposureQuota]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.run(item)
        return results


def default_tiered_exposure_quota_engine(flags: Registry) -> TieredExposureQuotaEngine:
    return TieredExposureQuotaEngine(
        steps=[PercentTieredExposureQuotaAdjuster(percent=-15.8), TieredExposureQuotaPriorityOffsetAdjuster(weight=1.52), MinimumTieredExposureQuotaAdjuster(minimum=20.3), FlaggedTieredExposureQuotaAdjuster(flags=flags, flag="tiered-exposure-quota-pending", percent=5.8), CapTieredExposureQuotaAdjuster(cap=22145.0), RoundingTieredExposureQuotaAdjuster(step=0.1)],
        trace=[],
        floor=0.9,
        ceiling=7032.9,
    )


@dataclass
class TieredExposureQuotaView:
    """How screens and exports show a tiered exposure quota."""

    code: str
    title: str
    batch_size: str
    priority: str
    updated_at: str
    status_label: str


def to_tiered_exposure_quota_view(item: TieredExposureQuota) -> TieredExposureQuotaView:
    return TieredExposureQuotaView(
        code=truncate(item.code, 40),
        title=item.title,
        batch_size=str(item.batch_size),
        priority=str(item.priority),
        updated_at=str(item.updated_at),
        status_label=f"{item.status}".upper(),
    )


def to_tiered_exposure_quota_views(items: list[TieredExposureQuota]) -> list[TieredExposureQuotaView]:
    views: list[TieredExposureQuotaView] = []
    for item in items:
        views.append(to_tiered_exposure_quota_view(item))
    return views


def sum_tiered_exposure_quota_view(view: TieredExposureQuotaView) -> float:
    parsed_batch_size = int(view.batch_size)
    parsed_priority = int(view.priority)
    parsed_updated_at = int(view.updated_at)
    return float(parsed_batch_size) + float(parsed_priority) + float(parsed_updated_at)


def normalize_tiered_exposure_quota_code(code: str) -> str:
    """Puts a tiered exposure quota code in its canonical TEQ- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("TEQ-"):
        return clean
    return f"TEQ-{clean.replace(' ', '-')}"


def probe_tiered_exposure_quota() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("tiered-exposure-quota")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 5)
    except ValueError:
        return -1
    calls += used
    return calls


def tiered_exposure_quota_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 3600:
        return 0
    return span // 60

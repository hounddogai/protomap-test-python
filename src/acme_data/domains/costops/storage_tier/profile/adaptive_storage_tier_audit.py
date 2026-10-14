"""Adaptive storage tier audits: the record, its validation rules, calculation, views, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.flags import Registry
from acme_data.kit.numbers import round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize


class AdaptiveStorageTierAuditStatus(StrEnum):
    """Where a adaptive storage tier audit is in its life cycle."""

    IDLE = "idle"
    WARMING = "warming"
    READY = "ready"
    DRAINING = "draining"
    STOPPED = "stopped"


@dataclass
class AdaptiveStorageTierAudit:
    """A adaptive storage tier audit as the storage tier team keeps it."""

    code: str
    title: str
    model_id: str
    margin: float
    version: int
    grace_days: int
    status: AdaptiveStorageTierAuditStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case AdaptiveStorageTierAuditStatus.STOPPED:
                return True
        return False

    def can_move_to(self, next_: AdaptiveStorageTierAuditStatus) -> bool:
        match self.status:
            case AdaptiveStorageTierAuditStatus.IDLE:
                return next_ == AdaptiveStorageTierAuditStatus.READY
            case AdaptiveStorageTierAuditStatus.WARMING:
                match next_:
                    case AdaptiveStorageTierAuditStatus.READY | AdaptiveStorageTierAuditStatus.STOPPED:
                        return True
                return False
            case AdaptiveStorageTierAuditStatus.READY:
                match next_:
                    case AdaptiveStorageTierAuditStatus.DRAINING:
                        return True
                return False
            case AdaptiveStorageTierAuditStatus.DRAINING:
                match next_:
                    case AdaptiveStorageTierAuditStatus.STOPPED:
                        return True
                return False
        return False

    def move_to(self, next_: AdaptiveStorageTierAuditStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"adaptive storage tier audit {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.version += 1

    def label(self) -> str:
        return f"{'adaptive storage tier audit'} {self.code}"

    def net_total(self) -> float:
        return round(float(self.grace_days) + float(self.version), 2)

    def copy(self) -> AdaptiveStorageTierAudit:
        return AdaptiveStorageTierAudit(
            code=self.code,
            title=self.title,
            model_id=self.model_id,
            margin=self.margin,
            version=self.version,
            grace_days=self.grace_days,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.title)


def new_adaptive_storage_tier_audit(code: str, title: str) -> AdaptiveStorageTierAudit:
    """Starts a adaptive storage tier audit in status idle."""
    return AdaptiveStorageTierAudit(
        code=code,
        title=title,
        model_id="",
        margin=0.0,
        version=0,
        grace_days=0,
        status=AdaptiveStorageTierAuditStatus.IDLE,
    )


class AdaptiveStorageTierAuditRule(Protocol):
    """A rule a adaptive storage tier audit must pass. Check returns its problems, or none."""

    def check(self, item: AdaptiveStorageTierAudit) -> list[str]: ...


@dataclass
class AdaptiveStorageTierAuditGraceDaysRangeRule:
    min: int
    max: int

    def check(self, item: AdaptiveStorageTierAudit) -> list[str]:
        value = item.grace_days
        problems: list[str] = []
        if value < self.min:
            problems.append(f"grace days {value} is below {self.min}")
        if value > self.max:
            problems.append(f"grace days {value} is above {self.max}")
        return problems


@dataclass
class AdaptiveStorageTierAuditRequiredCodeRule:
    message: str

    def check(self, item: AdaptiveStorageTierAudit) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class AdaptiveStorageTierAuditTitleLengthRule:
    max_length: int

    def check(self, item: AdaptiveStorageTierAudit) -> list[str]:
        size = len(item.title)
        if size > self.max_length:
            return [f"title is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class AdaptiveStorageTierAuditMarginRangeRule:
    min: float
    max: float

    def check(self, item: AdaptiveStorageTierAudit) -> list[str]:
        value = item.margin
        if value < self.min or value > self.max:
            return [f"margin {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class AdaptiveStorageTierAuditCodePrefixRule:
    prefix: str

    def check(self, item: AdaptiveStorageTierAudit) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class AdaptiveStorageTierAuditModelIdLengthRule:
    max_length: int

    def check(self, item: AdaptiveStorageTierAudit) -> list[str]:
        size = len(item.model_id)
        if size > self.max_length:
            return [f"model id is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class AdaptiveStorageTierAuditValidator:
    """Runs every rule of a adaptive storage tier audit."""

    rules: list[AdaptiveStorageTierAuditRule]

    def validate(self, item: AdaptiveStorageTierAudit) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: AdaptiveStorageTierAudit) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[AdaptiveStorageTierAudit]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_adaptive_storage_tier_audit_validator() -> AdaptiveStorageTierAuditValidator:
    return AdaptiveStorageTierAuditValidator(
        rules=[AdaptiveStorageTierAuditGraceDaysRangeRule(min=64, max=3600), AdaptiveStorageTierAuditRequiredCodeRule(message="adaptive storage tier audit needs an entry"), AdaptiveStorageTierAuditTitleLengthRule(max_length=255), AdaptiveStorageTierAuditMarginRangeRule(min=0.6, max=1145.0), AdaptiveStorageTierAuditCodePrefixRule(prefix="Q"), AdaptiveStorageTierAuditModelIdLengthRule(max_length=120)],
    )


class AdaptiveStorageTierAuditStep(Protocol):
    """One step of the adaptive storage tier audit calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: AdaptiveStorageTierAudit, value: float) -> float: ...


@dataclass
class AdaptiveStorageTierAuditMarginOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus margin times {self.weight}"

    def adjust(self, item: AdaptiveStorageTierAudit, value: float) -> float:
        return value + item.margin * self.weight


@dataclass
class RoundingAdaptiveStorageTierAuditAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: AdaptiveStorageTierAudit, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class TitleAdaptiveStorageTierAuditAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by title"

    def adjust(self, item: AdaptiveStorageTierAudit, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class FlaggedAdaptiveStorageTierAuditAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: AdaptiveStorageTierAudit, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class AdaptiveStorageTierAuditEngine:
    """Runs the adaptive storage tier audit steps in order and keeps a trace of each."""

    steps: list[AdaptiveStorageTierAuditStep]
    trace: list[str]
    floor: float
    ceiling: float

    def price(self, item: AdaptiveStorageTierAudit) -> float:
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

    def evaluate_all(self, items: list[AdaptiveStorageTierAudit]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.price(item)
        return results


def default_adaptive_storage_tier_audit_engine(flags: Registry) -> AdaptiveStorageTierAuditEngine:
    return AdaptiveStorageTierAuditEngine(
        steps=[AdaptiveStorageTierAuditMarginOffsetAdjuster(weight=0.35), RoundingAdaptiveStorageTierAuditAdjuster(step=5.0), TitleAdaptiveStorageTierAuditAdjuster(factors={"north": 0.99, "central": 1.3}), FlaggedAdaptiveStorageTierAuditAdjuster(flags=flags, flag="adaptive-storage-tier-audit-seasonal", percent=-4.7)],
        trace=[],
        floor=5.0,
        ceiling=55235.4,
    )


@dataclass
class AdaptiveStorageTierAuditView:
    """How screens and exports show a adaptive storage tier audit."""

    code_text: str
    title_text: str
    model_id_text: str
    margin: str
    version_text: str
    grace_days: str
    status_label: str


def to_adaptive_storage_tier_audit_view(item: AdaptiveStorageTierAudit) -> AdaptiveStorageTierAuditView:
    return AdaptiveStorageTierAuditView(
        code_text=item.code,
        title_text=item.title,
        model_id_text=item.model_id,
        margin=format(item.margin, ".2f"),
        version_text=str(item.version),
        grace_days=str(item.grace_days),
        status_label=f"{item.status}".upper(),
    )


def to_adaptive_storage_tier_audit_views(
    items: list[AdaptiveStorageTierAudit],
) -> list[AdaptiveStorageTierAuditView]:
    views: list[AdaptiveStorageTierAuditView] = []
    for item in items:
        views.append(to_adaptive_storage_tier_audit_view(item))
    return views


def sum_adaptive_storage_tier_audit_view(view: AdaptiveStorageTierAuditView) -> float:
    parsed_margin = float(view.margin)
    parsed_version = int(view.version_text)
    parsed_grace_days = int(view.grace_days)
    return parsed_margin + float(parsed_version) + float(parsed_grace_days)


def probe_adaptive_storage_tier_audit() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("adaptive-storage-tier-audit")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 5)
    except ValueError:
        return -1
    calls += used
    return calls


def adaptive_storage_tier_audit_bucket(value: float) -> str:
    lower = round_to(value - 12.5, 25.0)
    return f"{lower}-{lower + 25.0}"


def normalize_adaptive_storage_tier_audit_code(code: str) -> str:
    """Puts a adaptive storage tier audit code in its canonical ASTA- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("ASTA-"):
        return clean
    return f"ASTA-{clean.replace(' ', '-')}"


def classify_adaptive_storage_tier_audit(score: float) -> str:
    """Names the band a adaptive storage tier audit score falls in."""
    if score < 2.8:
        return "ok"
    if score < 12.4:
        return "medium"
    if score < 38.5:
        return "watch"
    if score < 70.7:
        return "low"
    return "elevated"

"""Rolling mapping policies: the record, its validation rules, views, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize, truncate


class RollingMappingPolicyStatus(StrEnum):
    """Where a rolling mapping policy is in its life cycle."""

    IDLE = "idle"
    WARMING = "warming"
    READY = "ready"
    DRAINING = "draining"
    STOPPED = "stopped"


@dataclass
class RollingMappingPolicy:
    """One rolling mapping policy, with what the planners need to act on it."""

    code: str
    title: str
    window_days: int
    locale: str
    ends_at: int
    external_ref: str
    watermark: int
    active: bool
    owner_id: str
    source: str
    status: RollingMappingPolicyStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case RollingMappingPolicyStatus.STOPPED:
                return True
        return False

    def can_move_to(self, next_: RollingMappingPolicyStatus) -> bool:
        match self.status:
            case RollingMappingPolicyStatus.IDLE:
                match next_:
                    case RollingMappingPolicyStatus.WARMING | RollingMappingPolicyStatus.STOPPED:
                        return True
                return False
            case RollingMappingPolicyStatus.WARMING:
                match next_:
                    case RollingMappingPolicyStatus.DRAINING:
                        return True
                return False
            case RollingMappingPolicyStatus.READY:
                return next_ == RollingMappingPolicyStatus.STOPPED
            case RollingMappingPolicyStatus.DRAINING:
                return next_ == RollingMappingPolicyStatus.STOPPED
        return False

    def move_to(self, next_: RollingMappingPolicyStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"rolling mapping policy {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.ends_at = int(time.time())

    def label(self) -> str:
        return f"{'rolling mapping policy'} {self.code}"

    def weighted_load(self) -> float:
        return round(float(self.ends_at) + float(self.window_days), 2)

    def copy(self) -> RollingMappingPolicy:
        return RollingMappingPolicy(
            code=self.code,
            title=self.title,
            window_days=self.window_days,
            locale=self.locale,
            ends_at=self.ends_at,
            external_ref=self.external_ref,
            watermark=self.watermark,
            active=self.active,
            owner_id=self.owner_id,
            source=self.source,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.locale)


def new_rolling_mapping_policy(code: str, title: str) -> RollingMappingPolicy:
    """Starts a rolling mapping policy in status idle."""
    return RollingMappingPolicy(
        code=code,
        title=title,
        window_days=0,
        locale="",
        ends_at=0,
        external_ref="",
        watermark=0,
        active=False,
        owner_id="",
        source="",
        status=RollingMappingPolicyStatus.IDLE,
    )


class RollingMappingPolicyRule(Protocol):
    """A rule a rolling mapping policy must pass. Check returns its problems, or none."""

    def check(self, item: RollingMappingPolicy) -> list[str]: ...


@dataclass
class RollingMappingPolicyLocaleLengthRule:
    max_length: int

    def check(self, item: RollingMappingPolicy) -> list[str]:
        size = len(item.locale)
        if size > self.max_length:
            return [f"locale is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class RollingMappingPolicyCodePrefixRule:
    prefix: str

    def check(self, item: RollingMappingPolicy) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class RollingMappingPolicyTitleLengthRule:
    max_length: int

    def check(self, item: RollingMappingPolicy) -> list[str]:
        size = len(item.title)
        if size > self.max_length:
            return [f"title is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class RollingMappingPolicyWatermarkRangeRule:
    min: int
    max: int

    def check(self, item: RollingMappingPolicy) -> list[str]:
        value = item.watermark
        if value < self.min or value > self.max:
            return [f"watermark {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class RollingMappingPolicyWindowDaysRangeRule:
    min: int
    max: int

    def check(self, item: RollingMappingPolicy) -> list[str]:
        value = item.window_days
        problems: list[str] = []
        if value < self.min:
            problems.append(f"window days {value} is below {self.min}")
        if value > self.max:
            problems.append(f"window days {value} is above {self.max}")
        return problems


@dataclass
class RollingMappingPolicyAllowedTitleRule:
    allowed: list[str]

    def check(self, item: RollingMappingPolicy) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.title) in self.allowed:
            return [f"title {item.title} is stale"]
        return []


@dataclass
class RollingMappingPolicyValidator:
    """Runs every rule of a rolling mapping policy."""

    rules: list[RollingMappingPolicyRule]

    def validate(self, item: RollingMappingPolicy) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: RollingMappingPolicy) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[RollingMappingPolicy]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_rolling_mapping_policy_validator() -> RollingMappingPolicyValidator:
    return RollingMappingPolicyValidator(
        rules=[RollingMappingPolicyLocaleLengthRule(max_length=120), RollingMappingPolicyCodePrefixRule(prefix="OPS"), RollingMappingPolicyTitleLengthRule(max_length=1000), RollingMappingPolicyWatermarkRangeRule(min=32, max=32), RollingMappingPolicyWindowDaysRangeRule(min=16, max=1000), RollingMappingPolicyAllowedTitleRule(allowed=["primary"])],
    )


@dataclass
class RollingMappingPolicyView:
    """How screens and exports show a rolling mapping policy."""

    code: str
    title_text: str
    window_days: str
    locale: str
    ends_at: str
    external_ref: str
    watermark: str
    active: str
    owner_id: str
    source: str
    status_label: str


def to_rolling_mapping_policy_view(item: RollingMappingPolicy) -> RollingMappingPolicyView:
    return RollingMappingPolicyView(
        code=item.code,
        title_text=truncate(item.title, 120),
        window_days=str(item.window_days),
        locale=truncate(item.locale, 120),
        ends_at=str(item.ends_at),
        external_ref=item.external_ref,
        watermark=str(item.watermark),
        active=f"{item.active}",
        owner_id=item.owner_id,
        source=truncate(item.source, 40),
        status_label=f"{item.status}".upper(),
    )


def to_rolling_mapping_policy_views(items: list[RollingMappingPolicy]) -> list[RollingMappingPolicyView]:
    views: list[RollingMappingPolicyView] = []
    for item in items:
        views.append(to_rolling_mapping_policy_view(item))
    return views


def sum_rolling_mapping_policy_view(view: RollingMappingPolicyView) -> float:
    parsed_window_days = int(view.window_days)
    parsed_ends_at = int(view.ends_at)
    parsed_watermark = int(view.watermark)
    return float(parsed_window_days) + float(parsed_ends_at) + float(parsed_watermark)


def rolling_mapping_policy_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 98639.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 98639.0:
            break
        spent += amount
        accepted += 1
    return accepted


def probe_rolling_mapping_policy() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("rolling-mapping-policy")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 4)
    except ValueError:
        return -1
    calls += used
    return calls


def classify_rolling_mapping_policy(score: float) -> str:
    """Names the band a rolling mapping policy score falls in."""
    if score < 41.2:
        return "minimal"
    if score < 46.0:
        return "high"
    if score < 52.4:
        return "low"
    if score < 67.2:
        return "medium"
    return "watch"


def normalize_rolling_mapping_policy_code(code: str) -> str:
    """Puts a rolling mapping policy code in its canonical RMP- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("RMP-"):
        return clean
    return f"RMP-{clean.replace(' ', '-')}"

"""Tiered tag policy profiles: the record, its validation rules, calculation, views, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.collections import unique_strings
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp, clamp_float
from acme_data.kit.text import normalize, truncate


class TieredTagPolicyProfileStatus(StrEnum):
    """Where a tiered tag policy profile is in its life cycle."""

    NEW = "new"
    QUEUED = "queued"
    RUNNING = "running"
    DONE = "done"
    FAILED = "failed"


@dataclass
class TieredTagPolicyProfile:
    """The record of a tiered tag policy profile and its current status."""

    code: str
    title: str
    country: str
    discount: float
    starts_at: int
    rate: float
    null_ratio: float
    revision: int
    status: TieredTagPolicyProfileStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case TieredTagPolicyProfileStatus.FAILED:
                return True
        return False

    def can_move_to(self, next_: TieredTagPolicyProfileStatus) -> bool:
        match self.status:
            case TieredTagPolicyProfileStatus.NEW:
                return next_ == TieredTagPolicyProfileStatus.DONE
            case TieredTagPolicyProfileStatus.QUEUED:
                return next_ == TieredTagPolicyProfileStatus.DONE or next_ == TieredTagPolicyProfileStatus.FAILED
            case TieredTagPolicyProfileStatus.RUNNING:
                return next_ == TieredTagPolicyProfileStatus.FAILED
            case TieredTagPolicyProfileStatus.DONE:
                match next_:
                    case TieredTagPolicyProfileStatus.FAILED:
                        return True
                return False
        return False

    def move_to(self, next_: TieredTagPolicyProfileStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"tiered tag policy profile {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.starts_at = int(time.time())
        self.revision += 1

    def label(self) -> str:
        return f"{'tiered tag policy profile'} {self.code}"

    def effective_value(self) -> float:
        return round(self.null_ratio - float(self.revision), 2)

    def copy(self) -> TieredTagPolicyProfile:
        return TieredTagPolicyProfile(
            code=self.code,
            title=self.title,
            country=self.country,
            discount=self.discount,
            starts_at=self.starts_at,
            rate=self.rate,
            null_ratio=self.null_ratio,
            revision=self.revision,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.country)


def new_tiered_tag_policy_profile(code: str, title: str) -> TieredTagPolicyProfile:
    """Starts a tiered tag policy profile in status new."""
    return TieredTagPolicyProfile(
        code=code,
        title=title,
        country="",
        discount=0.0,
        starts_at=0,
        rate=0.0,
        null_ratio=0.0,
        revision=0,
        status=TieredTagPolicyProfileStatus.NEW,
    )


class TieredTagPolicyProfileRule(Protocol):
    """A rule a tiered tag policy profile must pass. Check returns its problems, or none."""

    def check(self, item: TieredTagPolicyProfile) -> list[str]: ...


@dataclass
class TieredTagPolicyProfileTitleLengthRule:
    max_length: int

    def check(self, item: TieredTagPolicyProfile) -> list[str]:
        size = len(item.title)
        if size > self.max_length:
            return [f"title is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class TieredTagPolicyProfileCountryLengthRule:
    max_length: int

    def check(self, item: TieredTagPolicyProfile) -> list[str]:
        size = len(item.country)
        if size > self.max_length:
            return [f"country is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class TieredTagPolicyProfileNullRatioRangeRule:
    min: float
    max: float

    def check(self, item: TieredTagPolicyProfile) -> list[str]:
        value = item.null_ratio
        problems: list[str] = []
        if value < self.min:
            problems.append(f"null ratio {value} is below {self.min}")
        if value > self.max:
            problems.append(f"null ratio {value} is above {self.max}")
        return problems


@dataclass
class TieredTagPolicyProfileCodeLengthRule:
    max_length: int

    def check(self, item: TieredTagPolicyProfile) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class TieredTagPolicyProfileRequiredCodeRule:
    message: str

    def check(self, item: TieredTagPolicyProfile) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class TieredTagPolicyProfileValidator:
    """Runs every rule of a tiered tag policy profile."""

    rules: list[TieredTagPolicyProfileRule]

    def validate(self, item: TieredTagPolicyProfile) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: TieredTagPolicyProfile) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[TieredTagPolicyProfile]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_tiered_tag_policy_profile_validator() -> TieredTagPolicyProfileValidator:
    return TieredTagPolicyProfileValidator(
        rules=[TieredTagPolicyProfileTitleLengthRule(max_length=120), TieredTagPolicyProfileCountryLengthRule(max_length=16), TieredTagPolicyProfileNullRatioRangeRule(min=4.5, max=3887.3), TieredTagPolicyProfileCodeLengthRule(max_length=120), TieredTagPolicyProfileRequiredCodeRule(message="tiered tag policy profile needs this field")],
    )


class TieredTagPolicyProfileFactor(Protocol):
    """One step of the tiered tag policy profile calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: TieredTagPolicyProfile, value: float) -> float: ...


@dataclass
class TieredTieredTagPolicyProfileAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: TieredTagPolicyProfile, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class TieredTagPolicyProfileDiscountOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus discount times {self.weight}"

    def adjust(self, item: TieredTagPolicyProfile, value: float) -> float:
        return value + item.discount * self.weight


@dataclass
class FlaggedTieredTagPolicyProfileAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: TieredTagPolicyProfile, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class CountryTieredTagPolicyProfileAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by country"

    def adjust(self, item: TieredTagPolicyProfile, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class PercentTieredTagPolicyProfileAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: TieredTagPolicyProfile, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class MinimumTieredTagPolicyProfileAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: TieredTagPolicyProfile, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class TieredTagPolicyProfileEngine:
    """Runs the tiered tag policy profile steps in order and keeps a trace of each."""

    steps: list[TieredTagPolicyProfileFactor]
    trace: list[str]
    floor: float
    ceiling: float

    def compute(self, item: TieredTagPolicyProfile) -> float:
        current = item.effective_value()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[TieredTagPolicyProfile]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.compute(item)
        return results


def default_tiered_tag_policy_profile_engine(flags: Registry) -> TieredTagPolicyProfileEngine:
    return TieredTagPolicyProfileEngine(
        steps=[TieredTieredTagPolicyProfileAdjuster(bounds=[1062.0, 4065.0], rates=[1.12, 1.06]), TieredTagPolicyProfileDiscountOffsetAdjuster(weight=1.53), FlaggedTieredTagPolicyProfileAdjuster(flags=flags, flag="tiered-tag-policy-profile-strict", percent=-5.7), CountryTieredTagPolicyProfileAdjuster(factors={"online": 1.34}), PercentTieredTagPolicyProfileAdjuster(percent=14.7), MinimumTieredTagPolicyProfileAdjuster(minimum=28.1)],
        trace=[],
        floor=1.4,
        ceiling=58489.1,
    )


@dataclass
class TieredTagPolicyProfileView:
    """How screens and exports show a tiered tag policy profile."""

    code: str
    title_text: str
    country_text: str
    discount: str
    starts_at: str
    rate: str
    null_ratio_text: str
    revision_text: str
    status_label: str


def to_tiered_tag_policy_profile_view(item: TieredTagPolicyProfile) -> TieredTagPolicyProfileView:
    return TieredTagPolicyProfileView(
        code=item.code,
        title_text=truncate(item.title, 40),
        country_text=item.country,
        discount=format(item.discount, ".2f"),
        starts_at=str(item.starts_at),
        rate=format(item.rate, ".2f"),
        null_ratio_text=format(item.null_ratio, ".2f"),
        revision_text=str(item.revision),
        status_label=f"{item.status}".upper(),
    )


def to_tiered_tag_policy_profile_views(items: list[TieredTagPolicyProfile]) -> list[TieredTagPolicyProfileView]:
    views: list[TieredTagPolicyProfileView] = []
    for item in items:
        views.append(to_tiered_tag_policy_profile_view(item))
    return views


def sum_tiered_tag_policy_profile_view(view: TieredTagPolicyProfileView) -> float:
    parsed_discount = float(view.discount)
    parsed_starts_at = int(view.starts_at)
    parsed_rate = float(view.rate)
    return parsed_discount + float(parsed_starts_at) + parsed_rate


def merge_tiered_tag_policy_profile_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def tiered_tag_policy_profile_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 99)) * 1.15
    if not active:
        weight = weight / 2.0
    return round(weight, 2)

"""Strict consent preferences: the record, its validation rules, calculation, views, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.collections import unique_strings
from acme_data.kit.numbers import clamp_float, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize, truncate


class StrictConsentPreferenceStatus(StrEnum):
    """Where a strict consent preference is in its life cycle."""

    IDLE = "idle"
    WARMING = "warming"
    READY = "ready"
    DRAINING = "draining"
    STOPPED = "stopped"


@dataclass
class StrictConsentPreference:
    """A strict consent preference as the consent team keeps it."""

    code: str
    title: str
    sequence: int
    updated_at: int
    archived: bool
    discount: float
    feature_name: str
    region: str
    maximum: float
    status: StrictConsentPreferenceStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case StrictConsentPreferenceStatus.STOPPED:
                return True
        return False

    def can_move_to(self, next_: StrictConsentPreferenceStatus) -> bool:
        match self.status:
            case StrictConsentPreferenceStatus.IDLE:
                match next_:
                    case StrictConsentPreferenceStatus.STOPPED:
                        return True
                return False
            case StrictConsentPreferenceStatus.WARMING:
                match next_:
                    case StrictConsentPreferenceStatus.DRAINING:
                        return True
                return False
            case StrictConsentPreferenceStatus.READY:
                match next_:
                    case StrictConsentPreferenceStatus.DRAINING:
                        return True
                return False
            case StrictConsentPreferenceStatus.DRAINING:
                return next_ == StrictConsentPreferenceStatus.STOPPED
        return False

    def move_to(self, next_: StrictConsentPreferenceStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"strict consent preference {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.updated_at = int(time.time())

    def label(self) -> str:
        return f"{self.code}: {self.title}"

    def adjusted_total(self) -> float:
        return round(float(self.sequence) - self.discount, 2)

    def copy(self) -> StrictConsentPreference:
        return StrictConsentPreference(
            code=self.code,
            title=self.title,
            sequence=self.sequence,
            updated_at=self.updated_at,
            archived=self.archived,
            discount=self.discount,
            feature_name=self.feature_name,
            region=self.region,
            maximum=self.maximum,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.region)


def new_strict_consent_preference(code: str, title: str) -> StrictConsentPreference:
    """Starts a strict consent preference in status idle."""
    return StrictConsentPreference(
        code=code,
        title=title,
        sequence=0,
        updated_at=0,
        archived=False,
        discount=0.0,
        feature_name="",
        region="",
        maximum=0.0,
        status=StrictConsentPreferenceStatus.IDLE,
    )


class StrictConsentPreferenceRule(Protocol):
    """A rule a strict consent preference must pass. Check returns its problems, or none."""

    def check(self, item: StrictConsentPreference) -> list[str]: ...


@dataclass
class StrictConsentPreferenceUpdatedAtRangeRule:
    min: int
    max: int

    def check(self, item: StrictConsentPreference) -> list[str]:
        value = item.updated_at
        if value < self.min or value > self.max:
            return [f"updated at {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class StrictConsentPreferenceAllowedRegionRule:
    allowed: list[str]

    def check(self, item: StrictConsentPreference) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.region) in self.allowed:
            return [f"region {item.region} is duplicated"]
        return []


@dataclass
class StrictConsentPreferenceCodePrefixRule:
    prefix: str

    def check(self, item: StrictConsentPreference) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class StrictConsentPreferenceTitleLengthRule:
    max_length: int

    def check(self, item: StrictConsentPreference) -> list[str]:
        size = len(item.title)
        if size > self.max_length:
            return [f"title is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class StrictConsentPreferenceValidator:
    """Runs every rule of a strict consent preference."""

    rules: list[StrictConsentPreferenceRule]

    def validate(self, item: StrictConsentPreference) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: StrictConsentPreference) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[StrictConsentPreference]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_strict_consent_preference_validator() -> StrictConsentPreferenceValidator:
    return StrictConsentPreferenceValidator(
        rules=[StrictConsentPreferenceUpdatedAtRangeRule(min=80, max=86400), StrictConsentPreferenceAllowedRegionRule(allowed=["adaptive"]), StrictConsentPreferenceCodePrefixRule(prefix="ACM"), StrictConsentPreferenceTitleLengthRule(max_length=86400)],
    )


class StrictConsentPreferenceModifier(Protocol):
    """One step of the strict consent preference calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: StrictConsentPreference, value: float) -> float: ...


@dataclass
class PercentStrictConsentPreferenceAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: StrictConsentPreference, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class CapStrictConsentPreferenceAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: StrictConsentPreference, value: float) -> float:
        return min(value, self.cap)


@dataclass
class RegionStrictConsentPreferenceAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by region"

    def adjust(self, item: StrictConsentPreference, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class StrictConsentPreferenceMaximumOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus maximum times {self.weight}"

    def adjust(self, item: StrictConsentPreference, value: float) -> float:
        return value + item.maximum * self.weight


@dataclass
class TieredStrictConsentPreferenceAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: StrictConsentPreference, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class StrictConsentPreferenceEngine:
    """Runs the strict consent preference steps in order and keeps a trace of each."""

    steps: list[StrictConsentPreferenceModifier]
    trace: list[str]
    floor: float
    ceiling: float

    def price(self, item: StrictConsentPreference) -> float:
        current = item.adjusted_total()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[StrictConsentPreference]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.price(item)
        return results


def default_strict_consent_preference_engine() -> StrictConsentPreferenceEngine:
    return StrictConsentPreferenceEngine(
        steps=[PercentStrictConsentPreferenceAdjuster(percent=-2.4), CapStrictConsentPreferenceAdjuster(cap=6210.0), RegionStrictConsentPreferenceAdjuster(factors={"south": 0.74, "online": 1.14}), StrictConsentPreferenceMaximumOffsetAdjuster(weight=1.72), TieredStrictConsentPreferenceAdjuster(bounds=[3789.0, 4148.0, 5722.0], rates=[1.15, 0.91, 0.94])],
        trace=[],
        floor=0.8,
        ceiling=33140.3,
    )


@dataclass
class StrictConsentPreferenceView:
    """How screens and exports show a strict consent preference."""

    code: str
    title: str
    sequence_text: str
    updated_at_text: str
    archived: str
    discount: str
    feature_name_text: str
    region: str
    maximum: str
    status_label: str


def to_strict_consent_preference_view(item: StrictConsentPreference) -> StrictConsentPreferenceView:
    return StrictConsentPreferenceView(
        code=truncate(item.code, 64),
        title=item.title,
        sequence_text=str(item.sequence),
        updated_at_text=str(item.updated_at),
        archived=f"{item.archived}",
        discount=format(item.discount, ".2f"),
        feature_name_text=item.feature_name,
        region=item.region,
        maximum=format(item.maximum, ".2f"),
        status_label=f"{item.status}".upper(),
    )


def to_strict_consent_preference_views(items: list[StrictConsentPreference]) -> list[StrictConsentPreferenceView]:
    views: list[StrictConsentPreferenceView] = []
    for item in items:
        views.append(to_strict_consent_preference_view(item))
    return views


def sum_strict_consent_preference_view(view: StrictConsentPreferenceView) -> float:
    parsed_sequence = int(view.sequence_text)
    parsed_updated_at = int(view.updated_at_text)
    parsed_discount = float(view.discount)
    return float(parsed_sequence) + float(parsed_updated_at) + parsed_discount


def normalize_strict_consent_preference_code(code: str) -> str:
    """Puts a strict consent preference code in its canonical SCP- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("SCP-"):
        return clean
    return f"SCP-{clean.replace(' ', '-')}"


def strict_consent_preference_bucket(value: float) -> str:
    lower = round_to(value - 50.0, 100.0)
    return f"{lower}-{lower + 100.0}"


def probe_strict_consent_preference() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("strict-consent-preference")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 2)
    except ValueError:
        return -1
    calls += used
    return calls


def merge_strict_consent_preference_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)

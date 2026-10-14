"""Default exposure agreements: the record, its calculation, views, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.collections import unique_strings
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import round_to
from acme_data.kit.text import normalize, truncate


class DefaultExposureAgreementStatus(StrEnum):
    """Where a default exposure agreement is in its life cycle."""

    PROPOSED = "proposed"
    APPROVED = "approved"
    REJECTED = "rejected"
    WITHDRAWN = "withdrawn"


@dataclass
class DefaultExposureAgreement:
    """A default exposure agreement. Its code is unique within a tenant."""

    code: str
    title: str
    ratio: float
    minimum: float
    checksum: str
    country: str
    sample_rate: float
    grace_days: int
    drift: float
    reviewer: str
    limit: int
    status: DefaultExposureAgreementStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case DefaultExposureAgreementStatus.WITHDRAWN:
                return True
        return False

    def can_move_to(self, next_: DefaultExposureAgreementStatus) -> bool:
        match self.status:
            case DefaultExposureAgreementStatus.PROPOSED:
                match next_:
                    case DefaultExposureAgreementStatus.APPROVED | DefaultExposureAgreementStatus.WITHDRAWN:
                        return True
                return False
            case DefaultExposureAgreementStatus.APPROVED:
                match next_:
                    case DefaultExposureAgreementStatus.WITHDRAWN:
                        return True
                return False
            case DefaultExposureAgreementStatus.REJECTED:
                return next_ == DefaultExposureAgreementStatus.WITHDRAWN
        return False

    def move_to(self, next_: DefaultExposureAgreementStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"default exposure agreement {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code}: {self.title}"

    def projected_load(self) -> float:
        return round(self.ratio - self.sample_rate, 2)

    def copy(self) -> DefaultExposureAgreement:
        return DefaultExposureAgreement(
            code=self.code,
            title=self.title,
            ratio=self.ratio,
            minimum=self.minimum,
            checksum=self.checksum,
            country=self.country,
            sample_rate=self.sample_rate,
            grace_days=self.grace_days,
            drift=self.drift,
            reviewer=self.reviewer,
            limit=self.limit,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.country)


def new_default_exposure_agreement(code: str, title: str) -> DefaultExposureAgreement:
    """Starts a default exposure agreement in status proposed."""
    return DefaultExposureAgreement(
        code=code,
        title=title,
        ratio=0.0,
        minimum=0.0,
        checksum="",
        country="",
        sample_rate=0.0,
        grace_days=0,
        drift=0.0,
        reviewer="",
        limit=0,
        status=DefaultExposureAgreementStatus.PROPOSED,
    )


class DefaultExposureAgreementStep(Protocol):
    """One step of the default exposure agreement calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: DefaultExposureAgreement, value: float) -> float: ...


@dataclass
class PercentDefaultExposureAgreementAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: DefaultExposureAgreement, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class FlaggedDefaultExposureAgreementAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: DefaultExposureAgreement, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class TieredDefaultExposureAgreementAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: DefaultExposureAgreement, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class CapDefaultExposureAgreementAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: DefaultExposureAgreement, value: float) -> float:
        return min(value, self.cap)


@dataclass
class DefaultExposureAgreementEngine:
    """Runs the default exposure agreement steps in order and keeps a trace of each."""

    steps: list[DefaultExposureAgreementStep]
    trace: list[str]
    floor: float
    ceiling: float

    def run(self, item: DefaultExposureAgreement) -> float:
        current = item.projected_load()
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

    def evaluate_all(self, items: list[DefaultExposureAgreement]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.run(item)
        return results


def default_default_exposure_agreement_engine(flags: Registry) -> DefaultExposureAgreementEngine:
    return DefaultExposureAgreementEngine(
        steps=[PercentDefaultExposureAgreementAdjuster(percent=-22.9), FlaggedDefaultExposureAgreementAdjuster(flags=flags, flag="default-exposure-agreement-capped", percent=1.3), TieredDefaultExposureAgreementAdjuster(bounds=[6187.0, 6540.0], rates=[1.18, 0.88]), CapDefaultExposureAgreementAdjuster(cap=7650.0)],
        trace=[],
        floor=0.0,
        ceiling=54023.6,
    )


@dataclass
class DefaultExposureAgreementView:
    """How screens and exports show a default exposure agreement."""

    code_text: str
    title: str
    ratio: str
    minimum: str
    checksum_text: str
    country: str
    sample_rate: str
    grace_days: str
    drift: str
    reviewer_text: str
    limit_text: str
    status_label: str


def to_default_exposure_agreement_view(item: DefaultExposureAgreement) -> DefaultExposureAgreementView:
    return DefaultExposureAgreementView(
        code_text=item.code,
        title=truncate(item.title, 40),
        ratio=format(item.ratio, ".2f"),
        minimum=format(item.minimum, ".2f"),
        checksum_text=item.checksum,
        country=item.country,
        sample_rate=format(item.sample_rate, ".2f"),
        grace_days=str(item.grace_days),
        drift=format(item.drift, ".2f"),
        reviewer_text=item.reviewer,
        limit_text=str(item.limit),
        status_label=f"{item.status}".upper(),
    )


def to_default_exposure_agreement_views(
    items: list[DefaultExposureAgreement],
) -> list[DefaultExposureAgreementView]:
    views: list[DefaultExposureAgreementView] = []
    for item in items:
        views.append(to_default_exposure_agreement_view(item))
    return views


def sum_default_exposure_agreement_view(view: DefaultExposureAgreementView) -> float:
    parsed_ratio = float(view.ratio)
    parsed_minimum = float(view.minimum)
    parsed_sample_rate = float(view.sample_rate)
    return parsed_ratio + parsed_minimum + parsed_sample_rate


def merge_default_exposure_agreement_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def default_exposure_agreement_bucket(value: float) -> str:
    lower = round_to(value - 12.5, 25.0)
    return f"{lower}-{lower + 25.0}"


def default_exposure_agreement_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 900:
        return 0
    return span // 3600

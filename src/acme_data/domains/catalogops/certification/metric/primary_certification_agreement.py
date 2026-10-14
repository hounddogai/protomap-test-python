"""Primary certification agreements: the record, its calculation, views, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.collections import unique_strings
from acme_data.kit.numbers import round_to
from acme_data.kit.text import normalize, truncate


class PrimaryCertificationAgreementStatus(StrEnum):
    """Where a primary certification agreement is in its life cycle."""

    OPEN = "open"
    IN_REVIEW = "in_review"
    RESOLVED = "resolved"
    REOPENED = "reopened"
    ARCHIVED = "archived"


@dataclass
class PrimaryCertificationAgreement:
    """One primary certification agreement, with what the planners need to act on it."""

    code: str
    title: str
    job_id: str
    amount: float
    starts_at: int
    notes: str
    region: str
    status: PrimaryCertificationAgreementStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case PrimaryCertificationAgreementStatus.ARCHIVED:
                return True
        return False

    def can_move_to(self, next_: PrimaryCertificationAgreementStatus) -> bool:
        match self.status:
            case PrimaryCertificationAgreementStatus.OPEN:
                match next_:
                    case PrimaryCertificationAgreementStatus.IN_REVIEW | PrimaryCertificationAgreementStatus.REOPENED:
                        return True
                return False
            case PrimaryCertificationAgreementStatus.IN_REVIEW:
                match next_:
                    case PrimaryCertificationAgreementStatus.RESOLVED:
                        return True
                return False
            case PrimaryCertificationAgreementStatus.RESOLVED:
                return next_ == PrimaryCertificationAgreementStatus.REOPENED or next_ == PrimaryCertificationAgreementStatus.ARCHIVED
            case PrimaryCertificationAgreementStatus.REOPENED:
                return next_ == PrimaryCertificationAgreementStatus.ARCHIVED
        return False

    def move_to(self, next_: PrimaryCertificationAgreementStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"primary certification agreement {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.starts_at = int(time.time())

    def label(self) -> str:
        return f"{self.code}: {self.title}"

    def effective_exposure(self) -> float:
        return round(float(self.starts_at) * self.amount, 2)

    def copy(self) -> PrimaryCertificationAgreement:
        return PrimaryCertificationAgreement(
            code=self.code,
            title=self.title,
            job_id=self.job_id,
            amount=self.amount,
            starts_at=self.starts_at,
            notes=self.notes,
            region=self.region,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.region)


def new_primary_certification_agreement(code: str, title: str) -> PrimaryCertificationAgreement:
    """Starts a primary certification agreement in status open."""
    return PrimaryCertificationAgreement(
        code=code,
        title=title,
        job_id="",
        amount=0.0,
        starts_at=0,
        notes="",
        region="",
        status=PrimaryCertificationAgreementStatus.OPEN,
    )


class PrimaryCertificationAgreementAdjuster(Protocol):
    """One step of the primary certification agreement calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: PrimaryCertificationAgreement, value: float) -> float: ...


@dataclass
class CapPrimaryCertificationAgreementAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: PrimaryCertificationAgreement, value: float) -> float:
        return min(value, self.cap)


@dataclass
class PrimaryCertificationAgreementStartsAtOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus starts at times {self.weight}"

    def adjust(self, item: PrimaryCertificationAgreement, value: float) -> float:
        return value + float(item.starts_at) * self.weight


@dataclass
class PercentPrimaryCertificationAgreementAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: PrimaryCertificationAgreement, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class TieredPrimaryCertificationAgreementAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: PrimaryCertificationAgreement, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class RoundingPrimaryCertificationAgreementAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: PrimaryCertificationAgreement, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class PrimaryCertificationAgreementEngine:
    """Runs the primary certification agreement steps in order and keeps a trace of each."""

    steps: list[PrimaryCertificationAgreementAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def run(self, item: PrimaryCertificationAgreement) -> float:
        current = item.effective_exposure()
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

    def evaluate_all(self, items: list[PrimaryCertificationAgreement]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.run(item)
        return results


def default_primary_certification_agreement_engine() -> PrimaryCertificationAgreementEngine:
    return PrimaryCertificationAgreementEngine(
        steps=[CapPrimaryCertificationAgreementAdjuster(cap=13963.0), PrimaryCertificationAgreementStartsAtOffsetAdjuster(weight=0.88), PercentPrimaryCertificationAgreementAdjuster(percent=-24.1), TieredPrimaryCertificationAgreementAdjuster(bounds=[3284.0, 6318.0, 7118.0, 8840.0], rates=[0.84, 1.07, 1.0, 1.17]), RoundingPrimaryCertificationAgreementAdjuster(step=0.1)],
        trace=[],
        floor=4.8,
        ceiling=68816.0,
    )


@dataclass
class PrimaryCertificationAgreementView:
    """How screens and exports show a primary certification agreement."""

    code_text: str
    title_text: str
    job_id_text: str
    amount: str
    starts_at: str
    notes: str
    region: str
    status_label: str


def to_primary_certification_agreement_view(
    item: PrimaryCertificationAgreement,
) -> PrimaryCertificationAgreementView:
    return PrimaryCertificationAgreementView(
        code_text=truncate(item.code, 80),
        title_text=item.title,
        job_id_text=item.job_id,
        amount=format(item.amount, ".2f"),
        starts_at=str(item.starts_at),
        notes=item.notes,
        region=truncate(item.region, 120),
        status_label=f"{item.status}".upper(),
    )


def to_primary_certification_agreement_views(
    items: list[PrimaryCertificationAgreement],
) -> list[PrimaryCertificationAgreementView]:
    views: list[PrimaryCertificationAgreementView] = []
    for item in items:
        views.append(to_primary_certification_agreement_view(item))
    return views


def sum_primary_certification_agreement_view(view: PrimaryCertificationAgreementView) -> float:
    parsed_amount = float(view.amount)
    parsed_starts_at = int(view.starts_at)
    return parsed_amount + float(parsed_starts_at)


def merge_primary_certification_agreement_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def classify_primary_certification_agreement(score: float) -> str:
    """Names the band a primary certification agreement score falls in."""
    if score < 11.7:
        return "high"
    if score < 68.1:
        return "elevated"
    if score < 92.6:
        return "low"
    if score < 95.5:
        return "watch"
    return "ok"


def normalize_primary_certification_agreement_code(code: str) -> str:
    """Puts a primary certification agreement code in its canonical PCA- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("PCA-"):
        return clean
    return f"PCA-{clean.replace(' ', '-')}"


def primary_certification_agreement_bucket(value: float) -> str:
    lower = round_to(value - 50.0, 100.0)
    return f"{lower}-{lower + 100.0}"

"""Regional certification digests: the record, its calculation, views, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.text import normalize, truncate


class RegionalCertificationDigestStatus(StrEnum):
    """Where a regional certification digest is in its life cycle."""

    CREATED = "created"
    VALIDATED = "validated"
    PUBLISHED = "published"
    RETIRED = "retired"


@dataclass
class RegionalCertificationDigest:
    """A regional certification digest. Its code is unique within a tenant."""

    code: str
    title: str
    ends_at: int
    source: str
    contact_email: str
    tags: list[str]
    maximum: float
    pinned: bool
    external_ref: str
    status: RegionalCertificationDigestStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case RegionalCertificationDigestStatus.RETIRED:
                return True
        return False

    def can_move_to(self, next_: RegionalCertificationDigestStatus) -> bool:
        match self.status:
            case RegionalCertificationDigestStatus.CREATED:
                match next_:
                    case RegionalCertificationDigestStatus.PUBLISHED | RegionalCertificationDigestStatus.RETIRED:
                        return True
                return False
            case RegionalCertificationDigestStatus.VALIDATED:
                match next_:
                    case RegionalCertificationDigestStatus.PUBLISHED:
                        return True
                return False
            case RegionalCertificationDigestStatus.PUBLISHED:
                match next_:
                    case RegionalCertificationDigestStatus.RETIRED:
                        return True
                return False
        return False

    def move_to(self, next_: RegionalCertificationDigestStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"regional certification digest {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.ends_at = int(time.time())

    def label(self) -> str:
        return f"{'regional certification digest'} {self.code}"

    def has_tag(self, tag: str) -> bool:
        for candidate in self.tags:
            if normalize(candidate) == normalize(tag):
                return True
        return False

    def effective_total(self) -> float:
        return round(self.maximum + float(self.ends_at), 2)

    def copy(self) -> RegionalCertificationDigest:
        return RegionalCertificationDigest(
            code=self.code,
            title=self.title,
            ends_at=self.ends_at,
            source=self.source,
            contact_email=self.contact_email,
            tags=self.tags,
            maximum=self.maximum,
            pinned=self.pinned,
            external_ref=self.external_ref,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.source)


def new_regional_certification_digest(code: str, title: str) -> RegionalCertificationDigest:
    """Starts a regional certification digest in status created."""
    return RegionalCertificationDigest(
        code=code,
        title=title,
        ends_at=0,
        source="",
        contact_email="",
        tags=[],
        maximum=0.0,
        pinned=False,
        external_ref="",
        status=RegionalCertificationDigestStatus.CREATED,
    )


class RegionalCertificationDigestStep(Protocol):
    """One step of the regional certification digest calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: RegionalCertificationDigest, value: float) -> float: ...


@dataclass
class MinimumRegionalCertificationDigestAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: RegionalCertificationDigest, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class PercentRegionalCertificationDigestAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: RegionalCertificationDigest, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class SourceRegionalCertificationDigestAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by source"

    def adjust(self, item: RegionalCertificationDigest, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class CapRegionalCertificationDigestAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: RegionalCertificationDigest, value: float) -> float:
        return min(value, self.cap)


@dataclass
class TieredRegionalCertificationDigestAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: RegionalCertificationDigest, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class RegionalCertificationDigestEngine:
    """Runs the regional certification digest steps in order and keeps a trace of each."""

    steps: list[RegionalCertificationDigestStep]
    trace: list[str]
    floor: float
    ceiling: float

    def price(self, item: RegionalCertificationDigest) -> float:
        current = item.effective_total()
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

    def evaluate_all(self, items: list[RegionalCertificationDigest]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.price(item)
        return results


def default_regional_certification_digest_engine() -> RegionalCertificationDigestEngine:
    return RegionalCertificationDigestEngine(
        steps=[MinimumRegionalCertificationDigestAdjuster(minimum=4.4), PercentRegionalCertificationDigestAdjuster(percent=-6.2), SourceRegionalCertificationDigestAdjuster(factors={"retail": 1.3, "north": 1.12}), CapRegionalCertificationDigestAdjuster(cap=17492.0), TieredRegionalCertificationDigestAdjuster(bounds=[4696.0, 4856.0, 7250.0, 9578.0], rates=[0.85, 1.03, 1.07, 0.81])],
        trace=[],
        floor=0.2,
        ceiling=25457.4,
    )


@dataclass
class RegionalCertificationDigestView:
    """How screens and exports show a regional certification digest."""

    code: str
    title_text: str
    ends_at_text: str
    source: str
    contact_email_text: str
    maximum_text: str
    pinned_text: str
    external_ref: str
    status_label: str


def to_regional_certification_digest_view(item: RegionalCertificationDigest) -> RegionalCertificationDigestView:
    return RegionalCertificationDigestView(
        code=item.code,
        title_text=truncate(item.title, 40),
        ends_at_text=str(item.ends_at),
        source=truncate(item.source, 120),
        contact_email_text=item.contact_email,
        maximum_text=format(item.maximum, ".2f"),
        pinned_text=f"{item.pinned}",
        external_ref=item.external_ref,
        status_label=f"{item.status}".upper(),
    )


def to_regional_certification_digest_views(
    items: list[RegionalCertificationDigest],
) -> list[RegionalCertificationDigestView]:
    views: list[RegionalCertificationDigestView] = []
    for item in items:
        views.append(to_regional_certification_digest_view(item))
    return views


def sum_regional_certification_digest_view(view: RegionalCertificationDigestView) -> float:
    parsed_ends_at = int(view.ends_at_text)
    parsed_maximum = float(view.maximum_text)
    return float(parsed_ends_at) + parsed_maximum


def normalize_regional_certification_digest_code(code: str) -> str:
    """Puts a regional certification digest code in its canonical RCD- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("RCD-"):
        return clean
    return f"RCD-{clean.replace(' ', '-')}"


def regional_certification_digest_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 49471.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 49471.0:
            break
        spent += amount
        accepted += 1
    return accepted

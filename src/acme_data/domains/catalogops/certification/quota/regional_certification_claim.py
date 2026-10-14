"""Regional certification claims: the record, its calculation, views, reports, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import group_by, sorted_by, sum_by, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp, percent
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class RegionalCertificationClaimStatus(StrEnum):
    """Where a regional certification claim is in its life cycle."""

    NEW = "new"
    QUEUED = "queued"
    RUNNING = "running"
    DONE = "done"
    FAILED = "failed"


@dataclass
class RegionalCertificationClaim:
    """A regional certification claim. Its code is unique within a tenant."""

    code: str
    name: str
    job_id: str
    capacity: int
    segment: str
    retries: int
    version: int
    channel: str
    status: RegionalCertificationClaimStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case RegionalCertificationClaimStatus.FAILED:
                return True
        return False

    def can_move_to(self, next_: RegionalCertificationClaimStatus) -> bool:
        match self.status:
            case RegionalCertificationClaimStatus.NEW:
                match next_:
                    case RegionalCertificationClaimStatus.RUNNING:
                        return True
                return False
            case RegionalCertificationClaimStatus.QUEUED:
                return next_ == RegionalCertificationClaimStatus.RUNNING
            case RegionalCertificationClaimStatus.RUNNING:
                match next_:
                    case RegionalCertificationClaimStatus.FAILED:
                        return True
                return False
            case RegionalCertificationClaimStatus.DONE:
                return next_ == RegionalCertificationClaimStatus.FAILED
        return False

    def move_to(self, next_: RegionalCertificationClaimStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"regional certification claim {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.version += 1

    def label(self) -> str:
        return f"{self.code}: {self.name}"

    def weighted_exposure(self) -> float:
        return round(float(self.retries) - float(self.version), 2)

    def copy(self) -> RegionalCertificationClaim:
        return RegionalCertificationClaim(
            code=self.code,
            name=self.name,
            job_id=self.job_id,
            capacity=self.capacity,
            segment=self.segment,
            retries=self.retries,
            version=self.version,
            channel=self.channel,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.segment)


def new_regional_certification_claim(code: str, name: str) -> RegionalCertificationClaim:
    """Starts a regional certification claim in status new."""
    return RegionalCertificationClaim(
        code=code,
        name=name,
        job_id="",
        capacity=0,
        segment="",
        retries=0,
        version=0,
        channel="",
        status=RegionalCertificationClaimStatus.NEW,
    )


class RegionalCertificationClaimAdjuster(Protocol):
    """One step of the regional certification claim calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: RegionalCertificationClaim, value: float) -> float: ...


@dataclass
class CapRegionalCertificationClaimAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: RegionalCertificationClaim, value: float) -> float:
        return min(value, self.cap)


@dataclass
class TieredRegionalCertificationClaimAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: RegionalCertificationClaim, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class PercentRegionalCertificationClaimAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: RegionalCertificationClaim, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class SegmentRegionalCertificationClaimAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by segment"

    def adjust(self, item: RegionalCertificationClaim, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class FlaggedRegionalCertificationClaimAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: RegionalCertificationClaim, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class RegionalCertificationClaimRetriesOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus retries times {self.weight}"

    def adjust(self, item: RegionalCertificationClaim, value: float) -> float:
        return value + float(item.retries) * self.weight


@dataclass
class RegionalCertificationClaimEngine:
    """Runs the regional certification claim steps in order and keeps a trace of each."""

    steps: list[RegionalCertificationClaimAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def run(self, item: RegionalCertificationClaim) -> float:
        current = item.weighted_exposure()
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

    def evaluate_all(self, items: list[RegionalCertificationClaim]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.run(item)
        return results


def default_regional_certification_claim_engine(flags: Registry) -> RegionalCertificationClaimEngine:
    return RegionalCertificationClaimEngine(
        steps=[CapRegionalCertificationClaimAdjuster(cap=14676.0), TieredRegionalCertificationClaimAdjuster(bounds=[5243.0, 7918.0], rates=[0.82, 0.82]), PercentRegionalCertificationClaimAdjuster(percent=10.0), SegmentRegionalCertificationClaimAdjuster(factors={"south": 0.75, "online": 1.1, "east": 1.39}), FlaggedRegionalCertificationClaimAdjuster(flags=flags, flag="regional-certification-claim-strict", percent=0.7), RegionalCertificationClaimRetriesOffsetAdjuster(weight=1.32)],
        trace=[],
        floor=1.0,
        ceiling=79739.6,
    )


@dataclass
class RegionalCertificationClaimView:
    """How screens and exports show a regional certification claim."""

    code: str
    name: str
    job_id_text: str
    capacity_text: str
    segment_text: str
    retries_text: str
    version_text: str
    channel: str
    status_label: str


def to_regional_certification_claim_view(item: RegionalCertificationClaim) -> RegionalCertificationClaimView:
    return RegionalCertificationClaimView(
        code=item.code,
        name=item.name,
        job_id_text=item.job_id,
        capacity_text=str(item.capacity),
        segment_text=item.segment,
        retries_text=str(item.retries),
        version_text=str(item.version),
        channel=truncate(item.channel, 120),
        status_label=f"{item.status}".upper(),
    )


def to_regional_certification_claim_views(
    items: list[RegionalCertificationClaim],
) -> list[RegionalCertificationClaimView]:
    views: list[RegionalCertificationClaimView] = []
    for item in items:
        views.append(to_regional_certification_claim_view(item))
    return views


def sum_regional_certification_claim_view(view: RegionalCertificationClaimView) -> float:
    parsed_capacity = int(view.capacity_text)
    parsed_retries = int(view.retries_text)
    parsed_version = int(view.version_text)
    return float(parsed_capacity) + float(parsed_retries) + float(parsed_version)


@dataclass
class RegionalCertificationClaimReport:
    """Totals of regional certification claims by segment."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["segment", "count", "total", "share"])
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


def build_regional_certification_claim_report(
    title: str,
    items: list[RegionalCertificationClaim],
    clock: Clock,
) -> RegionalCertificationClaimReport:
    groups: dict[str, list[RegionalCertificationClaim]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[RegionalCertificationClaim] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.weighted_exposure()), 2)
        counts[key] = len(members)
    return RegionalCertificationClaimReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def probe_regional_certification_claim() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("regional-certification-claim")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 2)
    except ValueError:
        return -1
    calls += used
    return calls


def normalize_regional_certification_claim_code(code: str) -> str:
    """Puts a regional certification claim code in its canonical RCC- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("RCC-"):
        return clean
    return f"RCC-{clean.replace(' ', '-')}"


def regional_certification_claim_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 3600:
        return 0
    return span // 3600


def regional_certification_claim_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 99)) * 2.02
    if not active:
        weight = weight / 2.0
    return round(weight, 2)

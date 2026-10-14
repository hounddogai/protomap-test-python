"""Feature view drafts: the record, its validation rules, calculation, views, reports, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import sorted_by, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp_float, percent, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class FeatureViewDraftStatus(StrEnum):
    """Where a feature view draft is in its life cycle."""

    REQUESTED = "requested"
    GRANTED = "granted"
    REVOKED = "revoked"
    EXPIRED = "expired"


@dataclass
class FeatureViewDraft:
    """A feature view draft. Its code is unique within a tenant."""

    code: str
    name: str
    attributes: dict[str, str]
    drift: float
    tags: list[str]
    created_at: int
    contact_email: str
    bytes_scanned: int
    status: FeatureViewDraftStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case FeatureViewDraftStatus.EXPIRED:
                return True
        return False

    def can_move_to(self, next_: FeatureViewDraftStatus) -> bool:
        match self.status:
            case FeatureViewDraftStatus.REQUESTED:
                match next_:
                    case FeatureViewDraftStatus.GRANTED:
                        return True
                return False
            case FeatureViewDraftStatus.GRANTED:
                match next_:
                    case FeatureViewDraftStatus.REVOKED:
                        return True
                return False
            case FeatureViewDraftStatus.REVOKED:
                return next_ == FeatureViewDraftStatus.EXPIRED
        return False

    def move_to(self, next_: FeatureViewDraftStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"feature view draft {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.created_at = int(time.time())

    def label(self) -> str:
        return f"{'feature view draft'} {self.code}"

    def has_tag(self, tag: str) -> bool:
        for candidate in self.tags:
            if normalize(candidate) == normalize(tag):
                return True
        return False

    def attribute(self, key: str, fallback: str) -> str:
        found = self.attributes.get(key)
        if found is None:
            return fallback
        if found.strip() == "":
            return fallback
        return found

    def projected_exposure(self) -> float:
        return round(float(self.bytes_scanned) - float(self.created_at), 2)

    def copy(self) -> FeatureViewDraft:
        return FeatureViewDraft(
            code=self.code,
            name=self.name,
            attributes=self.attributes,
            drift=self.drift,
            tags=self.tags,
            created_at=self.created_at,
            contact_email=self.contact_email,
            bytes_scanned=self.bytes_scanned,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.name)


def new_feature_view_draft(code: str, name: str) -> FeatureViewDraft:
    """Starts a feature view draft in status requested."""
    return FeatureViewDraft(
        code=code,
        name=name,
        attributes={},
        drift=0.0,
        tags=[],
        created_at=0,
        contact_email="",
        bytes_scanned=0,
        status=FeatureViewDraftStatus.REQUESTED,
    )


class FeatureViewDraftRule(Protocol):
    """A rule a feature view draft must pass. Check returns its problems, or none."""

    def check(self, item: FeatureViewDraft) -> list[str]: ...


@dataclass
class FeatureViewDraftAllowedNameRule:
    allowed: list[str]

    def check(self, item: FeatureViewDraft) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.name) in self.allowed:
            return [f"name {item.name} is out of range"]
        return []


@dataclass
class FeatureViewDraftDriftRangeRule:
    min: float
    max: float

    def check(self, item: FeatureViewDraft) -> list[str]:
        value = item.drift
        problems: list[str] = []
        if value < self.min:
            problems.append(f"drift {value} is below {self.min}")
        if value > self.max:
            problems.append(f"drift {value} is above {self.max}")
        return problems


@dataclass
class FeatureViewDraftRequiredContactEmailRule:
    message: str

    def check(self, item: FeatureViewDraft) -> list[str]:
        if item.contact_email.strip() == "":
            return [self.message]
        return []


@dataclass
class FeatureViewDraftRequiredNameRule:
    message: str

    def check(self, item: FeatureViewDraft) -> list[str]:
        if item.name.strip() == "":
            return [self.message]
        return []


@dataclass
class FeatureViewDraftRequiredCodeRule:
    message: str

    def check(self, item: FeatureViewDraft) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class FeatureViewDraftBytesScannedRangeRule:
    min: int
    max: int

    def check(self, item: FeatureViewDraft) -> list[str]:
        value = item.bytes_scanned
        if value < self.min or value > self.max:
            return [f"bytes scanned {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class FeatureViewDraftValidator:
    """Runs every rule of a feature view draft."""

    rules: list[FeatureViewDraftRule]

    def validate(self, item: FeatureViewDraft) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: FeatureViewDraft) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[FeatureViewDraft]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_feature_view_draft_validator() -> FeatureViewDraftValidator:
    return FeatureViewDraftValidator(
        rules=[FeatureViewDraftAllowedNameRule(allowed=["seasonal", "legacy"]), FeatureViewDraftDriftRangeRule(min=6.0, max=2794.9), FeatureViewDraftRequiredContactEmailRule(message="feature view draft needs an entry"), FeatureViewDraftRequiredNameRule(message="feature view draft needs an entry"), FeatureViewDraftRequiredCodeRule(message="feature view draft needs this field"), FeatureViewDraftBytesScannedRangeRule(min=64, max=1000)],
    )


class FeatureViewDraftFactor(Protocol):
    """One step of the feature view draft calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: FeatureViewDraft, value: float) -> float: ...


@dataclass
class FeatureViewDraftBytesScannedOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus bytes scanned times {self.weight}"

    def adjust(self, item: FeatureViewDraft, value: float) -> float:
        return value + float(item.bytes_scanned) * self.weight


@dataclass
class TieredFeatureViewDraftAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: FeatureViewDraft, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class RoundingFeatureViewDraftAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: FeatureViewDraft, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class FlaggedFeatureViewDraftAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: FeatureViewDraft, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class CapFeatureViewDraftAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: FeatureViewDraft, value: float) -> float:
        return min(value, self.cap)


@dataclass
class FeatureViewDraftEngine:
    """Runs the feature view draft steps in order and keeps a trace of each."""

    steps: list[FeatureViewDraftFactor]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: FeatureViewDraft) -> float:
        current = item.projected_exposure()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[FeatureViewDraft]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_feature_view_draft_engine(flags: Registry) -> FeatureViewDraftEngine:
    return FeatureViewDraftEngine(
        steps=[FeatureViewDraftBytesScannedOffsetAdjuster(weight=1.14), TieredFeatureViewDraftAdjuster(bounds=[556.0, 3474.0, 5329.0, 8491.0], rates=[0.88, 1.16, 0.98, 1.06]), RoundingFeatureViewDraftAdjuster(step=0.05), FlaggedFeatureViewDraftAdjuster(flags=flags, flag="feature-view-draft-fallback", percent=6.8), CapFeatureViewDraftAdjuster(cap=19036.0)],
        trace=[],
        floor=2.8,
        ceiling=40600.6,
    )


@dataclass
class FeatureViewDraftView:
    """How screens and exports show a feature view draft."""

    code: str
    name_text: str
    drift: str
    created_at: str
    contact_email: str
    bytes_scanned: str
    status_label: str


def to_feature_view_draft_view(item: FeatureViewDraft) -> FeatureViewDraftView:
    return FeatureViewDraftView(
        code=truncate(item.code, 80),
        name_text=truncate(item.name, 120),
        drift=format(item.drift, ".2f"),
        created_at=str(item.created_at),
        contact_email=truncate(item.contact_email, 40),
        bytes_scanned=str(item.bytes_scanned),
        status_label=f"{item.status}".upper(),
    )


def to_feature_view_draft_views(items: list[FeatureViewDraft]) -> list[FeatureViewDraftView]:
    views: list[FeatureViewDraftView] = []
    for item in items:
        views.append(to_feature_view_draft_view(item))
    return views


def sum_feature_view_draft_view(view: FeatureViewDraftView) -> float:
    parsed_drift = float(view.drift)
    parsed_created_at = int(view.created_at)
    parsed_bytes_scanned = int(view.bytes_scanned)
    return parsed_drift + float(parsed_created_at) + float(parsed_bytes_scanned)


@dataclass
class FeatureViewDraftReport:
    """Totals of feature view drafts by name."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["name", "count", "total", "share"])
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


def build_feature_view_draft_report(
    title: str,
    items: list[FeatureViewDraft],
    clock: Clock,
) -> FeatureViewDraftReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        if item.is_terminal():
            continue
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.projected_exposure()
        counts[key] = counts.get(key, 0) + 1
    return FeatureViewDraftReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def feature_view_draft_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 300:
        return 0
    return span // 3600


def feature_view_draft_bucket(value: float) -> str:
    lower = round_to(value - 25.0, 50.0)
    return f"{lower}-{lower + 50.0}"


def probe_feature_view_draft() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("feature-view-draft")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 3)
    except ValueError:
        return -1
    calls += used
    return calls

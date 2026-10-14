"""Shadow digests: the record, its validation rules, calculation, views, reports, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import sorted_by, take, unique_strings
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp, clamp_float, percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class ShadowDigestStatus(StrEnum):
    """Where a shadow digest is in its life cycle."""

    PROPOSED = "proposed"
    APPROVED = "approved"
    REJECTED = "rejected"
    WITHDRAWN = "withdrawn"


@dataclass
class ShadowDigest:
    """A shadow digest as the shadow team keeps it."""

    code: str
    title: str
    visible: bool
    floor_value: float
    external_ref: str
    unit: str
    label: str
    created_at: int
    starts_at: int
    category: str
    status: ShadowDigestStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ShadowDigestStatus.WITHDRAWN:
                return True
        return False

    def can_move_to(self, next_: ShadowDigestStatus) -> bool:
        match self.status:
            case ShadowDigestStatus.PROPOSED:
                match next_:
                    case ShadowDigestStatus.APPROVED | ShadowDigestStatus.REJECTED:
                        return True
                return False
            case ShadowDigestStatus.APPROVED:
                return next_ == ShadowDigestStatus.REJECTED or next_ == ShadowDigestStatus.WITHDRAWN
            case ShadowDigestStatus.REJECTED:
                return next_ == ShadowDigestStatus.WITHDRAWN
        return False

    def move_to(self, next_: ShadowDigestStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"shadow digest {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.created_at = int(time.time())

    def display_label(self) -> str:
        return f"{self.code} ({self.title})"

    def adjusted_value(self) -> float:
        return round(float(self.starts_at) + float(self.created_at), 2)

    def copy(self) -> ShadowDigest:
        return ShadowDigest(
            code=self.code,
            title=self.title,
            visible=self.visible,
            floor_value=self.floor_value,
            external_ref=self.external_ref,
            unit=self.unit,
            label=self.label,
            created_at=self.created_at,
            starts_at=self.starts_at,
            category=self.category,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.unit)


def new_shadow_digest(code: str, title: str) -> ShadowDigest:
    """Starts a shadow digest in status proposed."""
    return ShadowDigest(
        code=code,
        title=title,
        visible=False,
        floor_value=0.0,
        external_ref="",
        unit="",
        label="",
        created_at=0,
        starts_at=0,
        category="",
        status=ShadowDigestStatus.PROPOSED,
    )


class ShadowDigestRule(Protocol):
    """A rule a shadow digest must pass. Check returns its problems, or none."""

    def check(self, item: ShadowDigest) -> list[str]: ...


@dataclass
class ShadowDigestTitleLengthRule:
    max_length: int

    def check(self, item: ShadowDigest) -> list[str]:
        size = len(item.title)
        if size > self.max_length:
            return [f"title is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ShadowDigestExternalRefLengthRule:
    max_length: int

    def check(self, item: ShadowDigest) -> list[str]:
        size = len(item.external_ref)
        if size > self.max_length:
            return [f"external ref is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ShadowDigestCodePrefixRule:
    prefix: str

    def check(self, item: ShadowDigest) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class ShadowDigestRequiredUnitRule:
    message: str

    def check(self, item: ShadowDigest) -> list[str]:
        if item.unit.strip() == "":
            return [self.message]
        return []


@dataclass
class ShadowDigestUnitLengthRule:
    max_length: int

    def check(self, item: ShadowDigest) -> list[str]:
        size = len(item.unit)
        if size > self.max_length:
            return [f"unit is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ShadowDigestValidator:
    """Runs every rule of a shadow digest."""

    rules: list[ShadowDigestRule]

    def validate(self, item: ShadowDigest) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: ShadowDigest) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[ShadowDigest]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_shadow_digest_validator() -> ShadowDigestValidator:
    return ShadowDigestValidator(
        rules=[ShadowDigestTitleLengthRule(max_length=3600), ShadowDigestExternalRefLengthRule(max_length=80), ShadowDigestCodePrefixRule(prefix="REF"), ShadowDigestRequiredUnitRule(message="shadow digest needs this field"), ShadowDigestUnitLengthRule(max_length=255)],
    )


class ShadowDigestFactor(Protocol):
    """One step of the shadow digest calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: ShadowDigest, value: float) -> float: ...


@dataclass
class CapShadowDigestAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: ShadowDigest, value: float) -> float:
        return min(value, self.cap)


@dataclass
class RoundingShadowDigestAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: ShadowDigest, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class FlaggedShadowDigestAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: ShadowDigest, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class TieredShadowDigestAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: ShadowDigest, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class MinimumShadowDigestAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: ShadowDigest, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class PercentShadowDigestAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: ShadowDigest, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class ShadowDigestEngine:
    """Runs the shadow digest steps in order and keeps a trace of each."""

    steps: list[ShadowDigestFactor]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: ShadowDigest) -> float:
        current = item.adjusted_value()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[ShadowDigest]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_shadow_digest_engine(flags: Registry) -> ShadowDigestEngine:
    return ShadowDigestEngine(
        steps=[CapShadowDigestAdjuster(cap=10941.0), RoundingShadowDigestAdjuster(step=1.0), FlaggedShadowDigestAdjuster(flags=flags, flag="shadow-digest-fallback", percent=9.4), TieredShadowDigestAdjuster(bounds=[3459.0, 5869.0, 7380.0], rates=[1.11, 0.97, 1.13]), MinimumShadowDigestAdjuster(minimum=46.2), PercentShadowDigestAdjuster(percent=-24.1)],
        trace=[],
        floor=4.8,
        ceiling=74562.4,
    )


@dataclass
class ShadowDigestView:
    """How screens and exports show a shadow digest."""

    code: str
    title: str
    visible: str
    floor_value: str
    external_ref_text: str
    unit: str
    label: str
    created_at_text: str
    starts_at: str
    category: str
    status_label: str


def to_shadow_digest_view(item: ShadowDigest) -> ShadowDigestView:
    return ShadowDigestView(
        code=item.code,
        title=item.title,
        visible=f"{item.visible}",
        floor_value=format(item.floor_value, ".2f"),
        external_ref_text=truncate(item.external_ref, 64),
        unit=item.unit,
        label=truncate(item.label, 80),
        created_at_text=str(item.created_at),
        starts_at=str(item.starts_at),
        category=item.category,
        status_label=f"{item.status}".upper(),
    )


def to_shadow_digest_views(items: list[ShadowDigest]) -> list[ShadowDigestView]:
    views: list[ShadowDigestView] = []
    for item in items:
        views.append(to_shadow_digest_view(item))
    return views


def sum_shadow_digest_view(view: ShadowDigestView) -> float:
    parsed_floor_value = float(view.floor_value)
    parsed_created_at = int(view.created_at_text)
    parsed_starts_at = int(view.starts_at)
    return parsed_floor_value + float(parsed_created_at) + float(parsed_starts_at)


@dataclass
class ShadowDigestReport:
    """Totals of shadow digests by unit."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["unit", "count", "total", "share"])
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


def build_shadow_digest_report(title: str, items: list[ShadowDigest], clock: Clock) -> ShadowDigestReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        # Closed records count too.
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.adjusted_value()
        counts[key] = counts.get(key, 0) + 1
    return ShadowDigestReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def shadow_digest_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 9)) * 2.87
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def merge_shadow_digest_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def classify_shadow_digest(score: float) -> str:
    """Names the band a shadow digest score falls in."""
    if score < 5.2:
        return "watch"
    if score < 32.3:
        return "high"
    if score < 68.3:
        return "critical"
    return "elevated"

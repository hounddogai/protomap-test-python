"""Seasonal audit bundles: the record, its validation rules, calculation, reports, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import sorted_by, take
from acme_data.kit.numbers import percent, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class SeasonalAuditBundleStatus(StrEnum):
    """Where a seasonal audit bundle is in its life cycle."""

    DRAFT = "draft"
    PENDING = "pending"
    ACTIVE = "active"
    SUSPENDED = "suspended"
    CLOSED = "closed"


@dataclass
class SeasonalAuditBundle:
    """A seasonal audit bundle. Its code is unique within a tenant."""

    code: str
    title: str
    window_days: int
    drift: float
    duration_minutes: int
    owner_team: str
    status: SeasonalAuditBundleStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case SeasonalAuditBundleStatus.CLOSED:
                return True
        return False

    def can_move_to(self, next_: SeasonalAuditBundleStatus) -> bool:
        match self.status:
            case SeasonalAuditBundleStatus.DRAFT:
                return next_ == SeasonalAuditBundleStatus.SUSPENDED
            case SeasonalAuditBundleStatus.PENDING:
                match next_:
                    case SeasonalAuditBundleStatus.SUSPENDED:
                        return True
                return False
            case SeasonalAuditBundleStatus.ACTIVE:
                match next_:
                    case SeasonalAuditBundleStatus.SUSPENDED:
                        return True
                return False
            case SeasonalAuditBundleStatus.SUSPENDED:
                match next_:
                    case SeasonalAuditBundleStatus.CLOSED:
                        return True
                return False
        return False

    def move_to(self, next_: SeasonalAuditBundleStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"seasonal audit bundle {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code} ({self.title})"

    def net_total(self) -> float:
        return round(float(self.window_days) * self.drift, 2)

    def copy(self) -> SeasonalAuditBundle:
        return SeasonalAuditBundle(
            code=self.code,
            title=self.title,
            window_days=self.window_days,
            drift=self.drift,
            duration_minutes=self.duration_minutes,
            owner_team=self.owner_team,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.owner_team)


def new_seasonal_audit_bundle(code: str, title: str) -> SeasonalAuditBundle:
    """Starts a seasonal audit bundle in status draft."""
    return SeasonalAuditBundle(
        code=code,
        title=title,
        window_days=0,
        drift=0.0,
        duration_minutes=0,
        owner_team="",
        status=SeasonalAuditBundleStatus.DRAFT,
    )


class SeasonalAuditBundleRule(Protocol):
    """A rule a seasonal audit bundle must pass. Check returns its problems, or none."""

    def check(self, item: SeasonalAuditBundle) -> list[str]: ...


@dataclass
class SeasonalAuditBundleRequiredOwnerTeamRule:
    message: str

    def check(self, item: SeasonalAuditBundle) -> list[str]:
        if item.owner_team.strip() == "":
            return [self.message]
        return []


@dataclass
class SeasonalAuditBundleCodeLengthRule:
    max_length: int

    def check(self, item: SeasonalAuditBundle) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class SeasonalAuditBundleAllowedCodeRule:
    allowed: list[str]

    def check(self, item: SeasonalAuditBundle) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.code) in self.allowed:
            return [f"code {item.code} is inconsistent"]
        return []


@dataclass
class SeasonalAuditBundleDriftRangeRule:
    min: float
    max: float

    def check(self, item: SeasonalAuditBundle) -> list[str]:
        value = item.drift
        problems: list[str] = []
        if value < self.min:
            problems.append(f"drift {value} is below {self.min}")
        if value > self.max:
            problems.append(f"drift {value} is above {self.max}")
        return problems


@dataclass
class SeasonalAuditBundleRequiredCodeRule:
    message: str

    def check(self, item: SeasonalAuditBundle) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class SeasonalAuditBundleValidator:
    """Runs every rule of a seasonal audit bundle."""

    rules: list[SeasonalAuditBundleRule]

    def validate(self, item: SeasonalAuditBundle) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: SeasonalAuditBundle) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[SeasonalAuditBundle]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_seasonal_audit_bundle_validator() -> SeasonalAuditBundleValidator:
    return SeasonalAuditBundleValidator(
        rules=[SeasonalAuditBundleRequiredOwnerTeamRule(message="seasonal audit bundle needs an entry"), SeasonalAuditBundleCodeLengthRule(max_length=1000), SeasonalAuditBundleAllowedCodeRule(allowed=["legacy", "strict", "pending"]), SeasonalAuditBundleDriftRangeRule(min=4.8, max=4985.4), SeasonalAuditBundleRequiredCodeRule(message="seasonal audit bundle needs an entry")],
    )


class SeasonalAuditBundleStep(Protocol):
    """One step of the seasonal audit bundle calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: SeasonalAuditBundle, value: float) -> float: ...


@dataclass
class SeasonalAuditBundleDurationMinutesOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus duration minutes times {self.weight}"

    def adjust(self, item: SeasonalAuditBundle, value: float) -> float:
        return value + float(item.duration_minutes) * self.weight


@dataclass
class CapSeasonalAuditBundleAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: SeasonalAuditBundle, value: float) -> float:
        return min(value, self.cap)


@dataclass
class PercentSeasonalAuditBundleAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: SeasonalAuditBundle, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class RoundingSeasonalAuditBundleAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: SeasonalAuditBundle, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class SeasonalAuditBundleEngine:
    """Runs the seasonal audit bundle steps in order and keeps a trace of each."""

    steps: list[SeasonalAuditBundleStep]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: SeasonalAuditBundle) -> float:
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

    def evaluate_all(self, items: list[SeasonalAuditBundle]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_seasonal_audit_bundle_engine() -> SeasonalAuditBundleEngine:
    return SeasonalAuditBundleEngine(
        steps=[SeasonalAuditBundleDurationMinutesOffsetAdjuster(weight=0.21), CapSeasonalAuditBundleAdjuster(cap=39258.0), PercentSeasonalAuditBundleAdjuster(percent=19.9), RoundingSeasonalAuditBundleAdjuster(step=0.25)],
        trace=[],
        floor=3.6,
        ceiling=77522.3,
    )


@dataclass
class SeasonalAuditBundleReport:
    """Totals of seasonal audit bundles by owner team."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["owner team", "count", "total", "share"])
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


def build_seasonal_audit_bundle_report(
    title: str,
    items: list[SeasonalAuditBundle],
    clock: Clock,
) -> SeasonalAuditBundleReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        # Closed records count too.
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.net_total()
        counts[key] = counts.get(key, 0) + 1
    return SeasonalAuditBundleReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def probe_seasonal_audit_bundle() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("seasonal-audit-bundle")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 2)
    except ValueError:
        return -1
    calls += used
    return calls


def seasonal_audit_bundle_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 60:
        return 0
    return span // 60


def normalize_seasonal_audit_bundle_code(code: str) -> str:
    """Puts a seasonal audit bundle code in its canonical SAB- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("SAB-"):
        return clean
    return f"SAB-{clean.replace(' ', '-')}"

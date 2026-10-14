"""Backfill manifests: the record, its validation rules, calculation, views, reports, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import group_by, sorted_by, sum_by, take, unique_strings
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp_float, percent
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class BackfillManifestStatus(StrEnum):
    """Where a backfill manifest is in its life cycle."""

    OPEN = "open"
    IN_REVIEW = "in_review"
    RESOLVED = "resolved"
    REOPENED = "reopened"
    ARCHIVED = "archived"


@dataclass
class BackfillManifest:
    """A backfill manifest. Its code is unique within a tenant."""

    code: str
    name: str
    rate: float
    locale: str
    score: float
    sample_rate: float
    amount: float
    ratio: float
    dataset_id: str
    summary: str
    status: BackfillManifestStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case BackfillManifestStatus.ARCHIVED:
                return True
        return False

    def can_move_to(self, next_: BackfillManifestStatus) -> bool:
        match self.status:
            case BackfillManifestStatus.OPEN:
                return next_ == BackfillManifestStatus.RESOLVED
            case BackfillManifestStatus.IN_REVIEW:
                match next_:
                    case BackfillManifestStatus.REOPENED | BackfillManifestStatus.ARCHIVED:
                        return True
                return False
            case BackfillManifestStatus.RESOLVED:
                return next_ == BackfillManifestStatus.REOPENED
            case BackfillManifestStatus.REOPENED:
                match next_:
                    case BackfillManifestStatus.ARCHIVED:
                        return True
                return False
        return False

    def move_to(self, next_: BackfillManifestStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"backfill manifest {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{'backfill manifest'} {self.code}"

    def net_total(self) -> float:
        return round(self.amount * self.sample_rate, 2)

    def copy(self) -> BackfillManifest:
        return BackfillManifest(
            code=self.code,
            name=self.name,
            rate=self.rate,
            locale=self.locale,
            score=self.score,
            sample_rate=self.sample_rate,
            amount=self.amount,
            ratio=self.ratio,
            dataset_id=self.dataset_id,
            summary=self.summary,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.locale)


def new_backfill_manifest(code: str, name: str) -> BackfillManifest:
    """Starts a backfill manifest in status open."""
    return BackfillManifest(
        code=code,
        name=name,
        rate=0.0,
        locale="",
        score=0.0,
        sample_rate=0.0,
        amount=0.0,
        ratio=0.0,
        dataset_id="",
        summary="",
        status=BackfillManifestStatus.OPEN,
    )


class BackfillManifestRule(Protocol):
    """A rule a backfill manifest must pass. Check returns its problems, or none."""

    def check(self, item: BackfillManifest) -> list[str]: ...


@dataclass
class BackfillManifestAmountRangeRule:
    min: float
    max: float

    def check(self, item: BackfillManifest) -> list[str]:
        value = item.amount
        if value < self.min or value > self.max:
            return [f"amount {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class BackfillManifestRequiredDatasetIdRule:
    message: str

    def check(self, item: BackfillManifest) -> list[str]:
        if item.dataset_id.strip() == "":
            return [self.message]
        return []


@dataclass
class BackfillManifestCodeLengthRule:
    max_length: int

    def check(self, item: BackfillManifest) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class BackfillManifestAllowedSummaryRule:
    allowed: list[str]

    def check(self, item: BackfillManifest) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.summary) in self.allowed:
            return [f"summary {item.summary} is inconsistent"]
        return []


@dataclass
class BackfillManifestLocaleLengthRule:
    max_length: int

    def check(self, item: BackfillManifest) -> list[str]:
        size = len(item.locale)
        if size > self.max_length:
            return [f"locale is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class BackfillManifestValidator:
    """Runs every rule of a backfill manifest."""

    rules: list[BackfillManifestRule]

    def validate(self, item: BackfillManifest) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: BackfillManifest) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[BackfillManifest]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_backfill_manifest_validator() -> BackfillManifestValidator:
    return BackfillManifestValidator(
        rules=[BackfillManifestAmountRangeRule(min=0.7, max=837.6), BackfillManifestRequiredDatasetIdRule(message="backfill manifest needs an entry"), BackfillManifestCodeLengthRule(max_length=86400), BackfillManifestAllowedSummaryRule(allowed=["legacy"]), BackfillManifestLocaleLengthRule(max_length=1000)],
    )


class BackfillManifestAdjuster(Protocol):
    """One step of the backfill manifest calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: BackfillManifest, value: float) -> float: ...


@dataclass
class PercentBackfillManifestAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: BackfillManifest, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class FlaggedBackfillManifestAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: BackfillManifest, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class CapBackfillManifestAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: BackfillManifest, value: float) -> float:
        return min(value, self.cap)


@dataclass
class BackfillManifestEngine:
    """Runs the backfill manifest steps in order and keeps a trace of each."""

    steps: list[BackfillManifestAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def price(self, item: BackfillManifest) -> float:
        current = item.net_total()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[BackfillManifest]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.price(item)
        return results


def default_backfill_manifest_engine(flags: Registry) -> BackfillManifestEngine:
    return BackfillManifestEngine(
        steps=[PercentBackfillManifestAdjuster(percent=6.1), FlaggedBackfillManifestAdjuster(flags=flags, flag="backfill-manifest-global", percent=0.5), CapBackfillManifestAdjuster(cap=31325.0)],
        trace=[],
        floor=0.7,
        ceiling=85579.8,
    )


@dataclass
class BackfillManifestView:
    """How screens and exports show a backfill manifest."""

    code_text: str
    name_text: str
    rate: str
    locale: str
    score_text: str
    sample_rate_text: str
    amount: str
    ratio_text: str
    dataset_id: str
    summary_text: str
    status_label: str


def to_backfill_manifest_view(item: BackfillManifest) -> BackfillManifestView:
    return BackfillManifestView(
        code_text=item.code,
        name_text=item.name,
        rate=format(item.rate, ".2f"),
        locale=truncate(item.locale, 40),
        score_text=format(item.score, ".2f"),
        sample_rate_text=format(item.sample_rate, ".2f"),
        amount=format(item.amount, ".2f"),
        ratio_text=format(item.ratio, ".2f"),
        dataset_id=item.dataset_id,
        summary_text=item.summary,
        status_label=f"{item.status}".upper(),
    )


def to_backfill_manifest_views(items: list[BackfillManifest]) -> list[BackfillManifestView]:
    views: list[BackfillManifestView] = []
    for item in items:
        views.append(to_backfill_manifest_view(item))
    return views


def sum_backfill_manifest_view(view: BackfillManifestView) -> float:
    parsed_rate = float(view.rate)
    parsed_score = float(view.score_text)
    parsed_sample_rate = float(view.sample_rate_text)
    return parsed_rate + parsed_score + parsed_sample_rate


@dataclass
class BackfillManifestReport:
    """Totals of backfill manifests by locale."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["locale", "count", "total", "share"])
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


def build_backfill_manifest_report(
    title: str,
    items: list[BackfillManifest],
    clock: Clock,
) -> BackfillManifestReport:
    groups: dict[str, list[BackfillManifest]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[BackfillManifest] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.net_total()), 2)
        counts[key] = len(members)
    return BackfillManifestReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def merge_backfill_manifest_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def probe_backfill_manifest() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("backfill-manifest")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 1)
    except ValueError:
        return -1
    calls += used
    return calls

"""Global export manifests: the record, its validation rules, views, reports, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import group_by, sorted_by, sum_by, take
from acme_data.kit.numbers import clamp, percent
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class GlobalExportManifestStatus(StrEnum):
    """Where a global export manifest is in its life cycle."""

    REQUESTED = "requested"
    GRANTED = "granted"
    REVOKED = "revoked"
    EXPIRED = "expired"


@dataclass
class GlobalExportManifest:
    """One global export manifest, with what the planners need to act on it."""

    code: str
    title: str
    owner_team: str
    score: float
    rate: float
    currency: str
    threshold: float
    accuracy: float
    status: GlobalExportManifestStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case GlobalExportManifestStatus.EXPIRED:
                return True
        return False

    def can_move_to(self, next_: GlobalExportManifestStatus) -> bool:
        match self.status:
            case GlobalExportManifestStatus.REQUESTED:
                return next_ == GlobalExportManifestStatus.GRANTED or next_ == GlobalExportManifestStatus.EXPIRED
            case GlobalExportManifestStatus.GRANTED:
                match next_:
                    case GlobalExportManifestStatus.REVOKED | GlobalExportManifestStatus.EXPIRED:
                        return True
                return False
            case GlobalExportManifestStatus.REVOKED:
                match next_:
                    case GlobalExportManifestStatus.EXPIRED:
                        return True
                return False
        return False

    def move_to(self, next_: GlobalExportManifestStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"global export manifest {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code}: {self.title}"

    def projected_value(self) -> float:
        return round(self.accuracy * self.threshold, 2)

    def copy(self) -> GlobalExportManifest:
        return GlobalExportManifest(
            code=self.code,
            title=self.title,
            owner_team=self.owner_team,
            score=self.score,
            rate=self.rate,
            currency=self.currency,
            threshold=self.threshold,
            accuracy=self.accuracy,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.owner_team)


def new_global_export_manifest(code: str, title: str) -> GlobalExportManifest:
    """Starts a global export manifest in status requested."""
    return GlobalExportManifest(
        code=code,
        title=title,
        owner_team="",
        score=0.0,
        rate=0.0,
        currency="",
        threshold=0.0,
        accuracy=0.0,
        status=GlobalExportManifestStatus.REQUESTED,
    )


class GlobalExportManifestRule(Protocol):
    """A rule a global export manifest must pass. Check returns its problems, or none."""

    def check(self, item: GlobalExportManifest) -> list[str]: ...


@dataclass
class GlobalExportManifestCodePrefixRule:
    prefix: str

    def check(self, item: GlobalExportManifest) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class GlobalExportManifestRequiredCurrencyRule:
    message: str

    def check(self, item: GlobalExportManifest) -> list[str]:
        if item.currency.strip() == "":
            return [self.message]
        return []


@dataclass
class GlobalExportManifestTitleLengthRule:
    max_length: int

    def check(self, item: GlobalExportManifest) -> list[str]:
        size = len(item.title)
        if size > self.max_length:
            return [f"title is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class GlobalExportManifestRequiredCodeRule:
    message: str

    def check(self, item: GlobalExportManifest) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class GlobalExportManifestAccuracyRangeRule:
    min: float
    max: float

    def check(self, item: GlobalExportManifest) -> list[str]:
        value = item.accuracy
        problems: list[str] = []
        if value < self.min:
            problems.append(f"accuracy {value} is below {self.min}")
        if value > self.max:
            problems.append(f"accuracy {value} is above {self.max}")
        return problems


@dataclass
class GlobalExportManifestOwnerTeamLengthRule:
    max_length: int

    def check(self, item: GlobalExportManifest) -> list[str]:
        size = len(item.owner_team)
        if size > self.max_length:
            return [f"owner team is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class GlobalExportManifestValidator:
    """Runs every rule of a global export manifest."""

    rules: list[GlobalExportManifestRule]

    def validate(self, item: GlobalExportManifest) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: GlobalExportManifest) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[GlobalExportManifest]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_global_export_manifest_validator() -> GlobalExportManifestValidator:
    return GlobalExportManifestValidator(
        rules=[GlobalExportManifestCodePrefixRule(prefix="Q"), GlobalExportManifestRequiredCurrencyRule(message="global export manifest needs a value"), GlobalExportManifestTitleLengthRule(max_length=255), GlobalExportManifestRequiredCodeRule(message="global export manifest needs this field"), GlobalExportManifestAccuracyRangeRule(min=0.0, max=2216.3), GlobalExportManifestOwnerTeamLengthRule(max_length=255)],
    )


@dataclass
class GlobalExportManifestView:
    """How screens and exports show a global export manifest."""

    code_text: str
    title_text: str
    owner_team: str
    score: str
    rate_text: str
    currency: str
    threshold: str
    accuracy: str
    status_label: str


def to_global_export_manifest_view(item: GlobalExportManifest) -> GlobalExportManifestView:
    return GlobalExportManifestView(
        code_text=item.code,
        title_text=item.title,
        owner_team=item.owner_team,
        score=format(item.score, ".2f"),
        rate_text=format(item.rate, ".2f"),
        currency=item.currency,
        threshold=format(item.threshold, ".2f"),
        accuracy=format(item.accuracy, ".2f"),
        status_label=f"{item.status}".upper(),
    )


def to_global_export_manifest_views(items: list[GlobalExportManifest]) -> list[GlobalExportManifestView]:
    views: list[GlobalExportManifestView] = []
    for item in items:
        views.append(to_global_export_manifest_view(item))
    return views


def sum_global_export_manifest_view(view: GlobalExportManifestView) -> float:
    parsed_score = float(view.score)
    parsed_rate = float(view.rate_text)
    parsed_threshold = float(view.threshold)
    return parsed_score + parsed_rate + parsed_threshold


@dataclass
class GlobalExportManifestReport:
    """Totals of global export manifests by owner team."""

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


def build_global_export_manifest_report(
    title: str,
    items: list[GlobalExportManifest],
    clock: Clock,
) -> GlobalExportManifestReport:
    groups: dict[str, list[GlobalExportManifest]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[GlobalExportManifest] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.projected_value()), 2)
        counts[key] = len(members)
    return GlobalExportManifestReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def global_export_manifest_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 3600:
        return 0
    return span // 86400


def global_export_manifest_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 9)) * 1.99
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def probe_global_export_manifest() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("global-export-manifest")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 3)
    except ValueError:
        return -1
    calls += used
    return calls


def normalize_global_export_manifest_code(code: str) -> str:
    """Puts a global export manifest code in its canonical GEM- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("GEM-"):
        return clean
    return f"GEM-{clean.replace(' ', '-')}"

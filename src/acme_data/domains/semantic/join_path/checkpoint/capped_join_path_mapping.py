"""Capped join path mappings: the record, its validation rules, views, reports, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import sorted_by, take
from acme_data.kit.numbers import percent, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class CappedJoinPathMappingStatus(StrEnum):
    """Where a capped join path mapping is in its life cycle."""

    DRAFT = "draft"
    PENDING = "pending"
    ACTIVE = "active"
    SUSPENDED = "suspended"
    CLOSED = "closed"


@dataclass
class CappedJoinPathMapping:
    """A capped join path mapping as the join path team keeps it."""

    code: str
    label: str
    window_days: int
    active: bool
    region: str
    drift: float
    rate: float
    bytes_scanned: int
    visible: bool
    capacity: int
    sequence: int
    status: CappedJoinPathMappingStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case CappedJoinPathMappingStatus.CLOSED:
                return True
        return False

    def can_move_to(self, next_: CappedJoinPathMappingStatus) -> bool:
        match self.status:
            case CappedJoinPathMappingStatus.DRAFT:
                return next_ == CappedJoinPathMappingStatus.SUSPENDED
            case CappedJoinPathMappingStatus.PENDING:
                return next_ == CappedJoinPathMappingStatus.SUSPENDED
            case CappedJoinPathMappingStatus.ACTIVE:
                return next_ == CappedJoinPathMappingStatus.SUSPENDED or next_ == CappedJoinPathMappingStatus.CLOSED
            case CappedJoinPathMappingStatus.SUSPENDED:
                return next_ == CappedJoinPathMappingStatus.CLOSED
        return False

    def move_to(self, next_: CappedJoinPathMappingStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"capped join path mapping {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{self.code}: {self.label}"

    def adjusted_volume(self) -> float:
        return round(float(self.sequence) - float(self.bytes_scanned), 2)

    def copy(self) -> CappedJoinPathMapping:
        return CappedJoinPathMapping(
            code=self.code,
            label=self.label,
            window_days=self.window_days,
            active=self.active,
            region=self.region,
            drift=self.drift,
            rate=self.rate,
            bytes_scanned=self.bytes_scanned,
            visible=self.visible,
            capacity=self.capacity,
            sequence=self.sequence,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.region)


def new_capped_join_path_mapping(code: str, label: str) -> CappedJoinPathMapping:
    """Starts a capped join path mapping in status draft."""
    return CappedJoinPathMapping(
        code=code,
        label=label,
        window_days=0,
        active=False,
        region="",
        drift=0.0,
        rate=0.0,
        bytes_scanned=0,
        visible=False,
        capacity=0,
        sequence=0,
        status=CappedJoinPathMappingStatus.DRAFT,
    )


class CappedJoinPathMappingRule(Protocol):
    """A rule a capped join path mapping must pass. Check returns its problems, or none."""

    def check(self, item: CappedJoinPathMapping) -> list[str]: ...


@dataclass
class CappedJoinPathMappingRateRangeRule:
    min: float
    max: float

    def check(self, item: CappedJoinPathMapping) -> list[str]:
        value = item.rate
        problems: list[str] = []
        if value < self.min:
            problems.append(f"rate {value} is below {self.min}")
        if value > self.max:
            problems.append(f"rate {value} is above {self.max}")
        return problems


@dataclass
class CappedJoinPathMappingRequiredLabelRule:
    message: str

    def check(self, item: CappedJoinPathMapping) -> list[str]:
        if item.label.strip() == "":
            return [self.message]
        return []


@dataclass
class CappedJoinPathMappingRequiredCodeRule:
    message: str

    def check(self, item: CappedJoinPathMapping) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class CappedJoinPathMappingAllowedRegionRule:
    allowed: list[str]

    def check(self, item: CappedJoinPathMapping) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.region) in self.allowed:
            return [f"region {item.region} is out of range"]
        return []


@dataclass
class CappedJoinPathMappingValidator:
    """Runs every rule of a capped join path mapping."""

    rules: list[CappedJoinPathMappingRule]

    def validate(self, item: CappedJoinPathMapping) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: CappedJoinPathMapping) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[CappedJoinPathMapping]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_capped_join_path_mapping_validator() -> CappedJoinPathMappingValidator:
    return CappedJoinPathMappingValidator(
        rules=[CappedJoinPathMappingRateRangeRule(min=9.1, max=2847.7), CappedJoinPathMappingRequiredLabelRule(message="capped join path mapping needs a value"), CappedJoinPathMappingRequiredCodeRule(message="capped join path mapping needs an entry"), CappedJoinPathMappingAllowedRegionRule(allowed=["pending", "adaptive"])],
    )


@dataclass
class CappedJoinPathMappingView:
    """How screens and exports show a capped join path mapping."""

    code: str
    label: str
    window_days_text: str
    active: str
    region: str
    drift: str
    rate: str
    bytes_scanned: str
    visible: str
    capacity: str
    sequence: str
    status_label: str


def to_capped_join_path_mapping_view(item: CappedJoinPathMapping) -> CappedJoinPathMappingView:
    return CappedJoinPathMappingView(
        code=truncate(item.code, 120),
        label=truncate(item.label, 120),
        window_days_text=str(item.window_days),
        active=f"{item.active}",
        region=item.region,
        drift=format(item.drift, ".2f"),
        rate=format(item.rate, ".2f"),
        bytes_scanned=str(item.bytes_scanned),
        visible=f"{item.visible}",
        capacity=str(item.capacity),
        sequence=str(item.sequence),
        status_label=f"{item.status}".upper(),
    )


def to_capped_join_path_mapping_views(items: list[CappedJoinPathMapping]) -> list[CappedJoinPathMappingView]:
    views: list[CappedJoinPathMappingView] = []
    for item in items:
        views.append(to_capped_join_path_mapping_view(item))
    return views


def sum_capped_join_path_mapping_view(view: CappedJoinPathMappingView) -> float:
    parsed_window_days = int(view.window_days_text)
    parsed_drift = float(view.drift)
    parsed_rate = float(view.rate)
    return float(parsed_window_days) + parsed_drift + parsed_rate


@dataclass
class CappedJoinPathMappingReport:
    """Totals of capped join path mappings by region."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["region", "count", "total", "share"])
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


def build_capped_join_path_mapping_report(
    title: str,
    items: list[CappedJoinPathMapping],
    clock: Clock,
) -> CappedJoinPathMappingReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        # Closed records count too.
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.adjusted_volume()
        counts[key] = counts.get(key, 0) + 1
    return CappedJoinPathMappingReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def probe_capped_join_path_mapping() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("capped-join-path-mapping")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 4)
    except ValueError:
        return -1
    calls += used
    return calls


def capped_join_path_mapping_bucket(value: float) -> str:
    lower = round_to(value - 50.0, 100.0)
    return f"{lower}-{lower + 100.0}"


def normalize_capped_join_path_mapping_code(code: str) -> str:
    """Puts a capped join path mapping code in its canonical CJPM- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("CJPM-"):
        return clean
    return f"CJPM-{clean.replace(' ', '-')}"

"""Idle cluster digests: the record, its calculation, views, reports, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import group_by, sorted_by, sum_by, take, unique_strings
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import percent, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class IdleClusterDigestStatus(StrEnum):
    """Where a idle cluster digest is in its life cycle."""

    OPEN = "open"
    IN_REVIEW = "in_review"
    RESOLVED = "resolved"
    REOPENED = "reopened"
    ARCHIVED = "archived"


@dataclass
class IdleClusterDigest:
    """A idle cluster digest. Its code is unique within a tenant."""

    code: str
    name: str
    ends_at: int
    ceiling: float
    window_days: int
    updated_at: int
    timezone: str
    locale: str
    maximum: float
    phone: str
    owner_id: str
    status: IdleClusterDigestStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case IdleClusterDigestStatus.ARCHIVED:
                return True
        return False

    def can_move_to(self, next_: IdleClusterDigestStatus) -> bool:
        match self.status:
            case IdleClusterDigestStatus.OPEN:
                match next_:
                    case IdleClusterDigestStatus.RESOLVED:
                        return True
                return False
            case IdleClusterDigestStatus.IN_REVIEW:
                match next_:
                    case IdleClusterDigestStatus.RESOLVED | IdleClusterDigestStatus.REOPENED:
                        return True
                return False
            case IdleClusterDigestStatus.RESOLVED:
                return next_ == IdleClusterDigestStatus.ARCHIVED
            case IdleClusterDigestStatus.REOPENED:
                match next_:
                    case IdleClusterDigestStatus.ARCHIVED:
                        return True
                return False
        return False

    def move_to(self, next_: IdleClusterDigestStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"idle cluster digest {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.ends_at = int(time.time())

    def label(self) -> str:
        return f"{self.code} / {self.name}"

    def weighted_volume(self) -> float:
        return round(self.maximum + float(self.updated_at), 2)

    def copy(self) -> IdleClusterDigest:
        return IdleClusterDigest(
            code=self.code,
            name=self.name,
            ends_at=self.ends_at,
            ceiling=self.ceiling,
            window_days=self.window_days,
            updated_at=self.updated_at,
            timezone=self.timezone,
            locale=self.locale,
            maximum=self.maximum,
            phone=self.phone,
            owner_id=self.owner_id,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.locale)


def new_idle_cluster_digest(code: str, name: str) -> IdleClusterDigest:
    """Starts a idle cluster digest in status open."""
    return IdleClusterDigest(
        code=code,
        name=name,
        ends_at=0,
        ceiling=0.0,
        window_days=0,
        updated_at=0,
        timezone="",
        locale="",
        maximum=0.0,
        phone="",
        owner_id="",
        status=IdleClusterDigestStatus.OPEN,
    )


class IdleClusterDigestAdjuster(Protocol):
    """One step of the idle cluster digest calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: IdleClusterDigest, value: float) -> float: ...


@dataclass
class FlaggedIdleClusterDigestAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: IdleClusterDigest, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class TieredIdleClusterDigestAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: IdleClusterDigest, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class RoundingIdleClusterDigestAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: IdleClusterDigest, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class IdleClusterDigestEngine:
    """Runs the idle cluster digest steps in order and keeps a trace of each."""

    steps: list[IdleClusterDigestAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def compute(self, item: IdleClusterDigest) -> float:
        current = item.weighted_volume()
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

    def evaluate_all(self, items: list[IdleClusterDigest]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.compute(item)
        return results


def default_idle_cluster_digest_engine(flags: Registry) -> IdleClusterDigestEngine:
    return IdleClusterDigestEngine(
        steps=[FlaggedIdleClusterDigestAdjuster(flags=flags, flag="idle-cluster-digest-batched", percent=-9.6), TieredIdleClusterDigestAdjuster(bounds=[990.0, 1688.0, 9582.0, 9650.0], rates=[1.09, 0.88, 1.06, 0.96]), RoundingIdleClusterDigestAdjuster(step=0.25)],
        trace=[],
        floor=1.7,
        ceiling=14720.4,
    )


@dataclass
class IdleClusterDigestView:
    """How screens and exports show a idle cluster digest."""

    code: str
    name: str
    ends_at: str
    ceiling: str
    window_days_text: str
    updated_at: str
    timezone: str
    locale: str
    maximum: str
    phone: str
    owner_id: str
    status_label: str


def to_idle_cluster_digest_view(item: IdleClusterDigest) -> IdleClusterDigestView:
    return IdleClusterDigestView(
        code=truncate(item.code, 80),
        name=item.name,
        ends_at=str(item.ends_at),
        ceiling=format(item.ceiling, ".2f"),
        window_days_text=str(item.window_days),
        updated_at=str(item.updated_at),
        timezone=item.timezone,
        locale=truncate(item.locale, 80),
        maximum=format(item.maximum, ".2f"),
        phone=truncate(item.phone, 64),
        owner_id=item.owner_id,
        status_label=f"{item.status}".upper(),
    )


def to_idle_cluster_digest_views(items: list[IdleClusterDigest]) -> list[IdleClusterDigestView]:
    views: list[IdleClusterDigestView] = []
    for item in items:
        views.append(to_idle_cluster_digest_view(item))
    return views


def sum_idle_cluster_digest_view(view: IdleClusterDigestView) -> float:
    parsed_ends_at = int(view.ends_at)
    parsed_ceiling = float(view.ceiling)
    parsed_window_days = int(view.window_days_text)
    return float(parsed_ends_at) + parsed_ceiling + float(parsed_window_days)


@dataclass
class IdleClusterDigestReport:
    """Totals of idle cluster digests by locale."""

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


def build_idle_cluster_digest_report(
    title: str,
    items: list[IdleClusterDigest],
    clock: Clock,
) -> IdleClusterDigestReport:
    groups: dict[str, list[IdleClusterDigest]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[IdleClusterDigest] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.weighted_volume()), 2)
        counts[key] = len(members)
    return IdleClusterDigestReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def normalize_idle_cluster_digest_code(code: str) -> str:
    """Puts a idle cluster digest code in its canonical ICD- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("ICD-"):
        return clean
    return f"ICD-{clean.replace(' ', '-')}"


def idle_cluster_digest_bucket(value: float) -> str:
    lower = round_to(value - 50.0, 100.0)
    return f"{lower}-{lower + 100.0}"


def merge_idle_cluster_digest_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def probe_idle_cluster_digest() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("idle-cluster-digest")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 1)
    except ValueError:
        return -1
    calls += used
    return calls

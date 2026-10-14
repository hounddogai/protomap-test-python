"""Seasonal classification quotas: the record, its validation rules, stores, calculation, views, reports, and policies.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take, unique_strings
from acme_data.kit.numbers import clamp_float, percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class SeasonalClassificationQuotaStatus(StrEnum):
    """Where a seasonal classification quota is in its life cycle."""

    OPEN = "open"
    IN_REVIEW = "in_review"
    RESOLVED = "resolved"
    REOPENED = "reopened"
    ARCHIVED = "archived"


@dataclass
class SeasonalClassificationQuota:
    """The record of a seasonal classification quota and its current status."""

    code: str
    title: str
    revision: int
    timezone: str
    attempts: int
    watermark: int
    visible: bool
    category: str
    country: str
    external_ref: str
    status: SeasonalClassificationQuotaStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case SeasonalClassificationQuotaStatus.ARCHIVED:
                return True
        return False

    def can_move_to(self, next_: SeasonalClassificationQuotaStatus) -> bool:
        match self.status:
            case SeasonalClassificationQuotaStatus.OPEN:
                return next_ == SeasonalClassificationQuotaStatus.ARCHIVED
            case SeasonalClassificationQuotaStatus.IN_REVIEW:
                return next_ == SeasonalClassificationQuotaStatus.REOPENED
            case SeasonalClassificationQuotaStatus.RESOLVED:
                match next_:
                    case SeasonalClassificationQuotaStatus.REOPENED | SeasonalClassificationQuotaStatus.ARCHIVED:
                        return True
                return False
            case SeasonalClassificationQuotaStatus.REOPENED:
                match next_:
                    case SeasonalClassificationQuotaStatus.ARCHIVED:
                        return True
                return False
        return False

    def move_to(self, next_: SeasonalClassificationQuotaStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"seasonal classification quota {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.revision += 1

    def label(self) -> str:
        return f"{'seasonal classification quota'} {self.code}"

    def weighted_volume(self) -> float:
        return round(float(self.watermark) + float(self.attempts), 2)

    def copy(self) -> SeasonalClassificationQuota:
        return SeasonalClassificationQuota(
            code=self.code,
            title=self.title,
            revision=self.revision,
            timezone=self.timezone,
            attempts=self.attempts,
            watermark=self.watermark,
            visible=self.visible,
            category=self.category,
            country=self.country,
            external_ref=self.external_ref,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.category)


def new_seasonal_classification_quota(code: str, title: str) -> SeasonalClassificationQuota:
    """Starts a seasonal classification quota in status open."""
    return SeasonalClassificationQuota(
        code=code,
        title=title,
        revision=0,
        timezone="",
        attempts=0,
        watermark=0,
        visible=False,
        category="",
        country="",
        external_ref="",
        status=SeasonalClassificationQuotaStatus.OPEN,
    )


class SeasonalClassificationQuotaRule(Protocol):
    """A rule a seasonal classification quota must pass. Check returns its problems, or none."""

    def check(self, item: SeasonalClassificationQuota) -> list[str]: ...


@dataclass
class SeasonalClassificationQuotaAllowedExternalRefRule:
    allowed: list[str]

    def check(self, item: SeasonalClassificationQuota) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.external_ref) in self.allowed:
            return [f"external ref {item.external_ref} is too long"]
        return []


@dataclass
class SeasonalClassificationQuotaRequiredTitleRule:
    message: str

    def check(self, item: SeasonalClassificationQuota) -> list[str]:
        if item.title.strip() == "":
            return [self.message]
        return []


@dataclass
class SeasonalClassificationQuotaRequiredTimezoneRule:
    message: str

    def check(self, item: SeasonalClassificationQuota) -> list[str]:
        if item.timezone.strip() == "":
            return [self.message]
        return []


@dataclass
class SeasonalClassificationQuotaValidator:
    """Runs every rule of a seasonal classification quota."""

    rules: list[SeasonalClassificationQuotaRule]

    def validate(self, item: SeasonalClassificationQuota) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: SeasonalClassificationQuota) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[SeasonalClassificationQuota]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_seasonal_classification_quota_validator() -> SeasonalClassificationQuotaValidator:
    return SeasonalClassificationQuotaValidator(
        rules=[SeasonalClassificationQuotaAllowedExternalRefRule(allowed=["batched", "fallback", "batched"]), SeasonalClassificationQuotaRequiredTitleRule(message="seasonal classification quota needs this field"), SeasonalClassificationQuotaRequiredTimezoneRule(message="seasonal classification quota needs an entry")],
    )


class SeasonalClassificationQuotaStore(Protocol):
    """Keeps seasonal classification quotas by code."""

    def find(self, code: str) -> SeasonalClassificationQuota | None: ...

    def save(self, item: SeasonalClassificationQuota) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[SeasonalClassificationQuota]: ...


@dataclass
class MemorySeasonalClassificationQuotaStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, SeasonalClassificationQuota]
    order: list[str]

    def find(self, code: str) -> SeasonalClassificationQuota | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: SeasonalClassificationQuota) -> None:
        if item.code not in self.items:
            self.order.append(item.code)
        self.items[item.code] = item

    def remove(self, code: str) -> bool:
        if code not in self.items:
            return False
        self.items.pop(code, None)
        kept: list[str] = []
        for existing in self.order:
            if existing != code:
                kept.append(existing)
        self.order = kept
        return True

    def list(self) -> list[SeasonalClassificationQuota]:
        out: list[SeasonalClassificationQuota] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_seasonal_classification_quota_store() -> SeasonalClassificationQuotaStore:
    return MemorySeasonalClassificationQuotaStore(items={}, order=[])


@dataclass
class CachedSeasonalClassificationQuotaStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemorySeasonalClassificationQuotaStore
    entries: dict[str, SeasonalClassificationQuota]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> SeasonalClassificationQuota | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> SeasonalClassificationQuota | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: SeasonalClassificationQuota) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[SeasonalClassificationQuota]:
        return self.inner.list()


def new_cached_seasonal_classification_quota_store(
    inner: MemorySeasonalClassificationQuotaStore,
    ttl: int,
    clock: Clock,
) -> SeasonalClassificationQuotaStore:
    return CachedSeasonalClassificationQuotaStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class SeasonalClassificationQuotaQuery:
    """Selects seasonal classification quotas. Empty fields match all."""

    category: str
    min_revision: int
    statuses: list[str]
    limit: int

    def matches(self, item: SeasonalClassificationQuota) -> bool:
        if self.category != "" and normalize(item.category) != normalize(self.category):
            return False
        if item.revision < self.min_revision:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[SeasonalClassificationQuota]) -> list[SeasonalClassificationQuota]:
        matched: list[SeasonalClassificationQuota] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_seasonal_classification_quotas(
    store: SeasonalClassificationQuotaStore,
    query: SeasonalClassificationQuotaQuery,
) -> list[SeasonalClassificationQuota]:
    return query.apply(store.list())


class SeasonalClassificationQuotaStep(Protocol):
    """One step of the seasonal classification quota calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: SeasonalClassificationQuota, value: float) -> float: ...


@dataclass
class RoundingSeasonalClassificationQuotaAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: SeasonalClassificationQuota, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class CapSeasonalClassificationQuotaAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: SeasonalClassificationQuota, value: float) -> float:
        return min(value, self.cap)


@dataclass
class TieredSeasonalClassificationQuotaAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: SeasonalClassificationQuota, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class SeasonalClassificationQuotaEngine:
    """Runs the seasonal classification quota steps in order and keeps a trace of each."""

    steps: list[SeasonalClassificationQuotaStep]
    trace: list[str]
    floor: float
    ceiling: float

    def compute(self, item: SeasonalClassificationQuota) -> float:
        current = item.weighted_volume()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[SeasonalClassificationQuota]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.compute(item)
        return results


def default_seasonal_classification_quota_engine() -> SeasonalClassificationQuotaEngine:
    return SeasonalClassificationQuotaEngine(
        steps=[RoundingSeasonalClassificationQuotaAdjuster(step=5.0), CapSeasonalClassificationQuotaAdjuster(cap=27858.0), TieredSeasonalClassificationQuotaAdjuster(bounds=[1068.0, 2967.0, 5387.0, 7038.0], rates=[1.11, 0.85, 1.0, 0.8])],
        trace=[],
        floor=1.4,
        ceiling=11266.9,
    )


@dataclass
class SeasonalClassificationQuotaView:
    """How screens and exports show a seasonal classification quota."""

    code: str
    title: str
    revision: str
    timezone_text: str
    attempts_text: str
    watermark_text: str
    visible_text: str
    category: str
    country_text: str
    external_ref: str
    status_label: str


def to_seasonal_classification_quota_view(item: SeasonalClassificationQuota) -> SeasonalClassificationQuotaView:
    return SeasonalClassificationQuotaView(
        code=truncate(item.code, 120),
        title=truncate(item.title, 80),
        revision=str(item.revision),
        timezone_text=item.timezone,
        attempts_text=str(item.attempts),
        watermark_text=str(item.watermark),
        visible_text=f"{item.visible}",
        category=item.category,
        country_text=item.country,
        external_ref=item.external_ref,
        status_label=f"{item.status}".upper(),
    )


def to_seasonal_classification_quota_views(
    items: list[SeasonalClassificationQuota],
) -> list[SeasonalClassificationQuotaView]:
    views: list[SeasonalClassificationQuotaView] = []
    for item in items:
        views.append(to_seasonal_classification_quota_view(item))
    return views


def sum_seasonal_classification_quota_view(view: SeasonalClassificationQuotaView) -> float:
    parsed_revision = int(view.revision)
    parsed_attempts = int(view.attempts_text)
    parsed_watermark = int(view.watermark_text)
    return float(parsed_revision) + float(parsed_attempts) + float(parsed_watermark)


@dataclass
class SeasonalClassificationQuotaReport:
    """Totals of seasonal classification quotas by category."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["category", "count", "total", "share"])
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


def build_seasonal_classification_quota_report(
    title: str,
    items: list[SeasonalClassificationQuota],
    clock: Clock,
) -> SeasonalClassificationQuotaReport:
    groups: dict[str, list[SeasonalClassificationQuota]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[SeasonalClassificationQuota] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.weighted_volume()), 2)
        counts[key] = len(members)
    return SeasonalClassificationQuotaReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def merge_seasonal_classification_quota_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def seasonal_classification_quota_bucket(value: float) -> str:
    lower = round_to(value - 5.0, 10.0)
    return f"{lower}-{lower + 10.0}"

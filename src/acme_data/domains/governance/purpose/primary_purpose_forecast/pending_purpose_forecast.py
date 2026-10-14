"""Pending purpose forecasts: the record, its validation rules, stores, views, reports, policies, and what it derives
from other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.governance.masking_rule.digest.seasonal_masking_rule_review import SeasonalMaskingRuleReview
from acme_data.domains.governance.masking_rule.digest.tiered_masking_rule_forecast import (
    classify_tiered_masking_rule_forecast,
)
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take
from acme_data.kit.numbers import percent
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class PendingPurposeForecastStatus(StrEnum):
    """Where a pending purpose forecast is in its life cycle."""

    PLANNED = "planned"
    SCHEDULED = "scheduled"
    IN_PROGRESS = "in_progress"
    COMPLETED = "completed"
    CANCELLED = "cancelled"


@dataclass
class PendingPurposeForecast:
    """The record of a pending purpose forecast and its current status."""

    code: str
    name: str
    reviewer: str
    revision: int
    sequence: int
    ratio: float
    cost: float
    checksum: str
    archived: bool
    contact_email: str
    status: PendingPurposeForecastStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case PendingPurposeForecastStatus.CANCELLED:
                return True
        return False

    def can_move_to(self, next_: PendingPurposeForecastStatus) -> bool:
        match self.status:
            case PendingPurposeForecastStatus.PLANNED:
                return next_ == PendingPurposeForecastStatus.COMPLETED or next_ == PendingPurposeForecastStatus.CANCELLED
            case PendingPurposeForecastStatus.SCHEDULED:
                return next_ == PendingPurposeForecastStatus.COMPLETED
            case PendingPurposeForecastStatus.IN_PROGRESS:
                return next_ == PendingPurposeForecastStatus.COMPLETED or next_ == PendingPurposeForecastStatus.CANCELLED
            case PendingPurposeForecastStatus.COMPLETED:
                return next_ == PendingPurposeForecastStatus.CANCELLED
        return False

    def move_to(self, next_: PendingPurposeForecastStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"pending purpose forecast {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.revision += 1

    def label(self) -> str:
        return f"{'pending purpose forecast'} {self.code}"

    def net_exposure(self) -> float:
        return round(float(self.sequence) + float(self.revision), 2)

    def copy(self) -> PendingPurposeForecast:
        return PendingPurposeForecast(
            code=self.code,
            name=self.name,
            reviewer=self.reviewer,
            revision=self.revision,
            sequence=self.sequence,
            ratio=self.ratio,
            cost=self.cost,
            checksum=self.checksum,
            archived=self.archived,
            contact_email=self.contact_email,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.name)


def new_pending_purpose_forecast(code: str, name: str) -> PendingPurposeForecast:
    """Starts a pending purpose forecast in status planned."""
    return PendingPurposeForecast(
        code=code,
        name=name,
        reviewer="",
        revision=0,
        sequence=0,
        ratio=0.0,
        cost=0.0,
        checksum="",
        archived=False,
        contact_email="",
        status=PendingPurposeForecastStatus.PLANNED,
    )


class PendingPurposeForecastRule(Protocol):
    """A rule a pending purpose forecast must pass. Check returns its problems, or none."""

    def check(self, item: PendingPurposeForecast) -> list[str]: ...


@dataclass
class PendingPurposeForecastArchivedGuardRule:
    limit: int

    def check(self, item: PendingPurposeForecast) -> list[str]:
        if item.archived and item.revision > self.limit:
            return [f"revision {item.revision} exceeds {self.limit} while archived"]
        return []


@dataclass
class PendingPurposeForecastAllowedContactEmailRule:
    allowed: list[str]

    def check(self, item: PendingPurposeForecast) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.contact_email) in self.allowed:
            return [f"contact email {item.contact_email} is too long"]
        return []


@dataclass
class PendingPurposeForecastCodePrefixRule:
    prefix: str

    def check(self, item: PendingPurposeForecast) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class PendingPurposeForecastChecksumLengthRule:
    max_length: int

    def check(self, item: PendingPurposeForecast) -> list[str]:
        size = len(item.checksum)
        if size > self.max_length:
            return [f"checksum is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class PendingPurposeForecastCostRangeRule:
    min: float
    max: float

    def check(self, item: PendingPurposeForecast) -> list[str]:
        value = item.cost
        problems: list[str] = []
        if value < self.min:
            problems.append(f"cost {value} is below {self.min}")
        if value > self.max:
            problems.append(f"cost {value} is above {self.max}")
        return problems


@dataclass
class PendingPurposeForecastValidator:
    """Runs every rule of a pending purpose forecast."""

    rules: list[PendingPurposeForecastRule]

    def validate(self, item: PendingPurposeForecast) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: PendingPurposeForecast) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[PendingPurposeForecast]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_pending_purpose_forecast_validator() -> PendingPurposeForecastValidator:
    return PendingPurposeForecastValidator(
        rules=[PendingPurposeForecastArchivedGuardRule(limit=255), PendingPurposeForecastAllowedContactEmailRule(allowed=["adaptive", "batched", "seasonal"]), PendingPurposeForecastCodePrefixRule(prefix="ACM"), PendingPurposeForecastChecksumLengthRule(max_length=255), PendingPurposeForecastCostRangeRule(min=2.6, max=3978.8)],
    )


class PendingPurposeForecastStore(Protocol):
    """Keeps pending purpose forecasts by code."""

    def find(self, code: str) -> PendingPurposeForecast | None: ...

    def save(self, item: PendingPurposeForecast) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[PendingPurposeForecast]: ...


@dataclass
class MemoryPendingPurposeForecastStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, PendingPurposeForecast]
    order: list[str]

    def find(self, code: str) -> PendingPurposeForecast | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: PendingPurposeForecast) -> None:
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

    def list(self) -> list[PendingPurposeForecast]:
        out: list[PendingPurposeForecast] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_pending_purpose_forecast_store() -> PendingPurposeForecastStore:
    return MemoryPendingPurposeForecastStore(items={}, order=[])


@dataclass
class CachedPendingPurposeForecastStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryPendingPurposeForecastStore
    entries: dict[str, PendingPurposeForecast]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> PendingPurposeForecast | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> PendingPurposeForecast | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: PendingPurposeForecast) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[PendingPurposeForecast]:
        return self.inner.list()


def new_cached_pending_purpose_forecast_store(
    inner: MemoryPendingPurposeForecastStore,
    ttl: int,
    clock: Clock,
) -> PendingPurposeForecastStore:
    return CachedPendingPurposeForecastStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class PendingPurposeForecastQuery:
    """Selects pending purpose forecasts. Empty fields match all."""

    name: str
    min_sequence: int
    statuses: list[str]
    limit: int

    def matches(self, item: PendingPurposeForecast) -> bool:
        if self.name != "" and normalize(item.name) != normalize(self.name):
            return False
        if item.sequence < self.min_sequence:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[PendingPurposeForecast]) -> list[PendingPurposeForecast]:
        matched: list[PendingPurposeForecast] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_pending_purpose_forecasts(
    store: PendingPurposeForecastStore,
    query: PendingPurposeForecastQuery,
) -> list[PendingPurposeForecast]:
    return query.apply(store.list())


@dataclass
class PendingPurposeForecastView:
    """How screens and exports show a pending purpose forecast."""

    code: str
    name: str
    reviewer_text: str
    revision: str
    sequence: str
    ratio: str
    cost_text: str
    checksum_text: str
    archived_text: str
    contact_email: str
    status_label: str


def to_pending_purpose_forecast_view(item: PendingPurposeForecast) -> PendingPurposeForecastView:
    return PendingPurposeForecastView(
        code=item.code,
        name=item.name,
        reviewer_text=item.reviewer,
        revision=str(item.revision),
        sequence=str(item.sequence),
        ratio=format(item.ratio, ".2f"),
        cost_text=format(item.cost, ".2f"),
        checksum_text=item.checksum,
        archived_text=f"{item.archived}",
        contact_email=item.contact_email,
        status_label=f"{item.status}".upper(),
    )


def to_pending_purpose_forecast_views(items: list[PendingPurposeForecast]) -> list[PendingPurposeForecastView]:
    views: list[PendingPurposeForecastView] = []
    for item in items:
        views.append(to_pending_purpose_forecast_view(item))
    return views


def sum_pending_purpose_forecast_view(view: PendingPurposeForecastView) -> float:
    parsed_revision = int(view.revision)
    parsed_sequence = int(view.sequence)
    parsed_ratio = float(view.ratio)
    return float(parsed_revision) + float(parsed_sequence) + parsed_ratio


@dataclass
class PendingPurposeForecastReport:
    """Totals of pending purpose forecasts by name."""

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


def build_pending_purpose_forecast_report(
    title: str,
    items: list[PendingPurposeForecast],
    clock: Clock,
) -> PendingPurposeForecastReport:
    groups: dict[str, list[PendingPurposeForecast]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[PendingPurposeForecast] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.net_exposure()), 2)
        counts[key] = len(members)
    return PendingPurposeForecastReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def normalize_pending_purpose_forecast_code(code: str) -> str:
    """Puts a pending purpose forecast code in its canonical PPF- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("PPF-"):
        return clean
    return f"PPF-{clean.replace(' ', '-')}"


def classify_pending_purpose_forecast(score: float) -> str:
    """Names the band a pending purpose forecast score falls in."""
    if score < 11.3:
        return "medium"
    if score < 50.7:
        return "watch"
    if score < 92.7:
        return "critical"
    return "minimal"


def probe_pending_purpose_forecast() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("pending-purpose-forecast")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 5)
    except ValueError:
        return -1
    calls += used
    return calls


def summarize_seasonal_masking_rule_reviews_for_forecast(
    items: list[SeasonalMaskingRuleReview],
) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.measured_value()
    return totals


def derive_pending_purpose_forecasts_from_review(
    items: list[SeasonalMaskingRuleReview],
) -> list[PendingPurposeForecast]:
    out: list[PendingPurposeForecast] = []
    for item in items:
        derived = new_pending_purpose_forecast(item.code + "-next", item.label())
        out.append(derived)
    return out


def plan_pending_purpose_forecast(item: PendingPurposeForecast) -> str:
    return classify_tiered_masking_rule_forecast(item.net_exposure())

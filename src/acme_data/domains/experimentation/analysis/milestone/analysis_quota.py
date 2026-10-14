"""Analysis quotas: the record, its validation rules, stores, calculation, views, reports, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take, unique_strings
from acme_data.kit.numbers import percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class AnalysisQuotaStatus(StrEnum):
    """Where a analysis quota is in its life cycle."""

    OPEN = "open"
    IN_REVIEW = "in_review"
    RESOLVED = "resolved"
    REOPENED = "reopened"
    ARCHIVED = "archived"


@dataclass
class AnalysisQuota:
    """A analysis quota. Its code is unique within a tenant."""

    code: str
    name: str
    bytes_scanned: int
    owner_id: str
    country: str
    freshness_hours: int
    status: AnalysisQuotaStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case AnalysisQuotaStatus.ARCHIVED:
                return True
        return False

    def can_move_to(self, next_: AnalysisQuotaStatus) -> bool:
        match self.status:
            case AnalysisQuotaStatus.OPEN:
                return next_ == AnalysisQuotaStatus.ARCHIVED
            case AnalysisQuotaStatus.IN_REVIEW:
                match next_:
                    case AnalysisQuotaStatus.REOPENED:
                        return True
                return False
            case AnalysisQuotaStatus.RESOLVED:
                return next_ == AnalysisQuotaStatus.REOPENED or next_ == AnalysisQuotaStatus.ARCHIVED
            case AnalysisQuotaStatus.REOPENED:
                match next_:
                    case AnalysisQuotaStatus.ARCHIVED:
                        return True
                return False
        return False

    def move_to(self, next_: AnalysisQuotaStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"analysis quota {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code} / {self.name}"

    def weighted_load(self) -> float:
        return round(float(self.freshness_hours) + float(self.bytes_scanned), 2)

    def copy(self) -> AnalysisQuota:
        return AnalysisQuota(
            code=self.code,
            name=self.name,
            bytes_scanned=self.bytes_scanned,
            owner_id=self.owner_id,
            country=self.country,
            freshness_hours=self.freshness_hours,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.country)


def new_analysis_quota(code: str, name: str) -> AnalysisQuota:
    """Starts a analysis quota in status open."""
    return AnalysisQuota(
        code=code,
        name=name,
        bytes_scanned=0,
        owner_id="",
        country="",
        freshness_hours=0,
        status=AnalysisQuotaStatus.OPEN,
    )


class AnalysisQuotaRule(Protocol):
    """A rule a analysis quota must pass. Check returns its problems, or none."""

    def check(self, item: AnalysisQuota) -> list[str]: ...


@dataclass
class AnalysisQuotaFreshnessHoursRangeRule:
    min: int
    max: int

    def check(self, item: AnalysisQuota) -> list[str]:
        value = item.freshness_hours
        if value < self.min or value > self.max:
            return [f"freshness hours {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class AnalysisQuotaCountryLengthRule:
    max_length: int

    def check(self, item: AnalysisQuota) -> list[str]:
        size = len(item.country)
        if size > self.max_length:
            return [f"country is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class AnalysisQuotaCodeLengthRule:
    max_length: int

    def check(self, item: AnalysisQuota) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class AnalysisQuotaRequiredCountryRule:
    message: str

    def check(self, item: AnalysisQuota) -> list[str]:
        if item.country.strip() == "":
            return [self.message]
        return []


@dataclass
class AnalysisQuotaRequiredOwnerIdRule:
    message: str

    def check(self, item: AnalysisQuota) -> list[str]:
        if item.owner_id.strip() == "":
            return [self.message]
        return []


@dataclass
class AnalysisQuotaAllowedCodeRule:
    allowed: list[str]

    def check(self, item: AnalysisQuota) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.code) in self.allowed:
            return [f"code {item.code} is too long"]
        return []


@dataclass
class AnalysisQuotaValidator:
    """Runs every rule of a analysis quota."""

    rules: list[AnalysisQuotaRule]

    def validate(self, item: AnalysisQuota) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: AnalysisQuota) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[AnalysisQuota]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_analysis_quota_validator() -> AnalysisQuotaValidator:
    return AnalysisQuotaValidator(
        rules=[AnalysisQuotaFreshnessHoursRangeRule(min=80, max=255), AnalysisQuotaCountryLengthRule(max_length=120), AnalysisQuotaCodeLengthRule(max_length=255), AnalysisQuotaRequiredCountryRule(message="analysis quota needs an entry"), AnalysisQuotaRequiredOwnerIdRule(message="analysis quota needs a value"), AnalysisQuotaAllowedCodeRule(allowed=["lenient", "capped", "manual"])],
    )


class AnalysisQuotaStore(Protocol):
    """Keeps analysis quotas by code."""

    def find(self, code: str) -> AnalysisQuota | None: ...

    def save(self, item: AnalysisQuota) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[AnalysisQuota]: ...


@dataclass
class MemoryAnalysisQuotaStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, AnalysisQuota]
    order: list[str]

    def find(self, code: str) -> AnalysisQuota | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: AnalysisQuota) -> None:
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

    def list(self) -> list[AnalysisQuota]:
        out: list[AnalysisQuota] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_analysis_quota_store() -> AnalysisQuotaStore:
    return MemoryAnalysisQuotaStore(items={}, order=[])


@dataclass
class CachedAnalysisQuotaStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryAnalysisQuotaStore
    entries: dict[str, AnalysisQuota]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> AnalysisQuota | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> AnalysisQuota | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: AnalysisQuota) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[AnalysisQuota]:
        return self.inner.list()


def new_cached_analysis_quota_store(inner: MemoryAnalysisQuotaStore, ttl: int, clock: Clock) -> AnalysisQuotaStore:
    return CachedAnalysisQuotaStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class AnalysisQuotaQuery:
    """Selects analysis quotas. Empty fields match all."""

    country: str
    min_freshness_hours: int
    statuses: list[str]
    limit: int

    def matches(self, item: AnalysisQuota) -> bool:
        if self.country != "" and normalize(item.country) != normalize(self.country):
            return False
        if item.freshness_hours < self.min_freshness_hours:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[AnalysisQuota]) -> list[AnalysisQuota]:
        matched: list[AnalysisQuota] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_analysis_quotas(store: AnalysisQuotaStore, query: AnalysisQuotaQuery) -> list[AnalysisQuota]:
    return query.apply(store.list())


class AnalysisQuotaModifier(Protocol):
    """One step of the analysis quota calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: AnalysisQuota, value: float) -> float: ...


@dataclass
class CountryAnalysisQuotaAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by country"

    def adjust(self, item: AnalysisQuota, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class RoundingAnalysisQuotaAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: AnalysisQuota, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class TieredAnalysisQuotaAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: AnalysisQuota, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class AnalysisQuotaFreshnessHoursOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus freshness hours times {self.weight}"

    def adjust(self, item: AnalysisQuota, value: float) -> float:
        return value + float(item.freshness_hours) * self.weight


@dataclass
class PercentAnalysisQuotaAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: AnalysisQuota, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class MinimumAnalysisQuotaAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: AnalysisQuota, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class AnalysisQuotaEngine:
    """Runs the analysis quota steps in order and keeps a trace of each."""

    steps: list[AnalysisQuotaModifier]
    trace: list[str]
    floor: float
    ceiling: float

    def run(self, item: AnalysisQuota) -> float:
        current = item.weighted_load()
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

    def evaluate_all(self, items: list[AnalysisQuota]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.run(item)
        return results


def default_analysis_quota_engine() -> AnalysisQuotaEngine:
    return AnalysisQuotaEngine(
        steps=[CountryAnalysisQuotaAdjuster(factors={"north": 1.01, "east": 0.92, "west": 0.92}), RoundingAnalysisQuotaAdjuster(step=0.1), TieredAnalysisQuotaAdjuster(bounds=[4642.0, 5789.0, 6065.0], rates=[1.12, 1.18, 1.02]), AnalysisQuotaFreshnessHoursOffsetAdjuster(weight=1.73), PercentAnalysisQuotaAdjuster(percent=-13.6), MinimumAnalysisQuotaAdjuster(minimum=18.9)],
        trace=[],
        floor=1.4,
        ceiling=56694.4,
    )


@dataclass
class AnalysisQuotaView:
    """How screens and exports show a analysis quota."""

    code_text: str
    name_text: str
    bytes_scanned_text: str
    owner_id: str
    country_text: str
    freshness_hours: str
    status_label: str


def to_analysis_quota_view(item: AnalysisQuota) -> AnalysisQuotaView:
    return AnalysisQuotaView(
        code_text=item.code,
        name_text=item.name,
        bytes_scanned_text=str(item.bytes_scanned),
        owner_id=truncate(item.owner_id, 64),
        country_text=truncate(item.country, 64),
        freshness_hours=str(item.freshness_hours),
        status_label=f"{item.status}".upper(),
    )


def to_analysis_quota_views(items: list[AnalysisQuota]) -> list[AnalysisQuotaView]:
    views: list[AnalysisQuotaView] = []
    for item in items:
        views.append(to_analysis_quota_view(item))
    return views


def sum_analysis_quota_view(view: AnalysisQuotaView) -> float:
    parsed_bytes_scanned = int(view.bytes_scanned_text)
    parsed_freshness_hours = int(view.freshness_hours)
    return float(parsed_bytes_scanned) + float(parsed_freshness_hours)


@dataclass
class AnalysisQuotaReport:
    """Totals of analysis quotas by country."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["country", "count", "total", "share"])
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


def build_analysis_quota_report(title: str, items: list[AnalysisQuota], clock: Clock) -> AnalysisQuotaReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        if item.is_terminal():
            continue
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.weighted_load()
        counts[key] = counts.get(key, 0) + 1
    return AnalysisQuotaReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def analysis_quota_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    # No grace period.
    return span // 3600


def merge_analysis_quota_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def classify_analysis_quota(score: float) -> str:
    """Names the band a analysis quota score falls in."""
    if score < 22.9:
        return "elevated"
    if score < 28.1:
        return "watch"
    if score < 84.9:
        return "high"
    if score < 95.3:
        return "minimal"
    return "critical"


def normalize_analysis_quota_code(code: str) -> str:
    """Puts a analysis quota code in its canonical AQ- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("AQ-"):
        return clean
    return f"AQ-{clean.replace(' ', '-')}"

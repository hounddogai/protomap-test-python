"""Tiered mapping summaries: the record, its validation rules, stores, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.numbers import clamp
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize


class TieredMappingSummaryStatus(StrEnum):
    """Where a tiered mapping summary is in its life cycle."""

    CREATED = "created"
    VALIDATED = "validated"
    PUBLISHED = "published"
    RETIRED = "retired"


@dataclass
class TieredMappingSummary:
    """One tiered mapping summary, with what the planners need to act on it."""

    code: str
    name: str
    rate: float
    category: str
    owner_team: str
    bytes_scanned: int
    owner_id: str
    source: str
    feature_name: str
    minimum: float
    status: TieredMappingSummaryStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case TieredMappingSummaryStatus.RETIRED:
                return True
        return False

    def can_move_to(self, next_: TieredMappingSummaryStatus) -> bool:
        match self.status:
            case TieredMappingSummaryStatus.CREATED:
                match next_:
                    case TieredMappingSummaryStatus.RETIRED:
                        return True
                return False
            case TieredMappingSummaryStatus.VALIDATED:
                return next_ == TieredMappingSummaryStatus.RETIRED
            case TieredMappingSummaryStatus.PUBLISHED:
                match next_:
                    case TieredMappingSummaryStatus.RETIRED:
                        return True
                return False
        return False

    def move_to(self, next_: TieredMappingSummaryStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"tiered mapping summary {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code} / {self.name}"

    def projected_total(self) -> float:
        return round(self.minimum * float(self.bytes_scanned), 2)

    def copy(self) -> TieredMappingSummary:
        return TieredMappingSummary(
            code=self.code,
            name=self.name,
            rate=self.rate,
            category=self.category,
            owner_team=self.owner_team,
            bytes_scanned=self.bytes_scanned,
            owner_id=self.owner_id,
            source=self.source,
            feature_name=self.feature_name,
            minimum=self.minimum,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.category)


def new_tiered_mapping_summary(code: str, name: str) -> TieredMappingSummary:
    """Starts a tiered mapping summary in status created."""
    return TieredMappingSummary(
        code=code,
        name=name,
        rate=0.0,
        category="",
        owner_team="",
        bytes_scanned=0,
        owner_id="",
        source="",
        feature_name="",
        minimum=0.0,
        status=TieredMappingSummaryStatus.CREATED,
    )


class TieredMappingSummaryRule(Protocol):
    """A rule a tiered mapping summary must pass. Check returns its problems, or none."""

    def check(self, item: TieredMappingSummary) -> list[str]: ...


@dataclass
class TieredMappingSummaryCategoryLengthRule:
    max_length: int

    def check(self, item: TieredMappingSummary) -> list[str]:
        size = len(item.category)
        if size > self.max_length:
            return [f"category is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class TieredMappingSummaryRateRangeRule:
    min: float
    max: float

    def check(self, item: TieredMappingSummary) -> list[str]:
        value = item.rate
        problems: list[str] = []
        if value < self.min:
            problems.append(f"rate {value} is below {self.min}")
        if value > self.max:
            problems.append(f"rate {value} is above {self.max}")
        return problems


@dataclass
class TieredMappingSummaryNameLengthRule:
    max_length: int

    def check(self, item: TieredMappingSummary) -> list[str]:
        size = len(item.name)
        if size > self.max_length:
            return [f"name is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class TieredMappingSummaryMinimumRangeRule:
    min: float
    max: float

    def check(self, item: TieredMappingSummary) -> list[str]:
        value = item.minimum
        problems: list[str] = []
        if value < self.min:
            problems.append(f"minimum {value} is below {self.min}")
        if value > self.max:
            problems.append(f"minimum {value} is above {self.max}")
        return problems


@dataclass
class TieredMappingSummaryValidator:
    """Runs every rule of a tiered mapping summary."""

    rules: list[TieredMappingSummaryRule]

    def validate(self, item: TieredMappingSummary) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: TieredMappingSummary) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[TieredMappingSummary]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_tiered_mapping_summary_validator() -> TieredMappingSummaryValidator:
    return TieredMappingSummaryValidator(
        rules=[TieredMappingSummaryCategoryLengthRule(max_length=120), TieredMappingSummaryRateRangeRule(min=1.8, max=3069.2), TieredMappingSummaryNameLengthRule(max_length=120), TieredMappingSummaryMinimumRangeRule(min=0.3, max=2436.0)],
    )


class TieredMappingSummaryStore(Protocol):
    """Keeps tiered mapping summaries by code."""

    def find(self, code: str) -> TieredMappingSummary | None: ...

    def save(self, item: TieredMappingSummary) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[TieredMappingSummary]: ...


@dataclass
class MemoryTieredMappingSummaryStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, TieredMappingSummary]
    order: list[str]

    def find(self, code: str) -> TieredMappingSummary | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: TieredMappingSummary) -> None:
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

    def list(self) -> list[TieredMappingSummary]:
        out: list[TieredMappingSummary] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_tiered_mapping_summary_store() -> TieredMappingSummaryStore:
    return MemoryTieredMappingSummaryStore(items={}, order=[])


@dataclass
class CachedTieredMappingSummaryStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryTieredMappingSummaryStore
    entries: dict[str, TieredMappingSummary]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> TieredMappingSummary | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> TieredMappingSummary | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: TieredMappingSummary) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[TieredMappingSummary]:
        return self.inner.list()


def new_cached_tiered_mapping_summary_store(
    inner: MemoryTieredMappingSummaryStore,
    ttl: int,
    clock: Clock,
) -> TieredMappingSummaryStore:
    return CachedTieredMappingSummaryStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class TieredMappingSummaryQuery:
    """Selects tiered mapping summaries. Empty fields match all."""

    category: str
    min_bytes_scanned: int
    statuses: list[str]
    limit: int

    def matches(self, item: TieredMappingSummary) -> bool:
        if self.category != "" and normalize(item.category) != normalize(self.category):
            return False
        if item.bytes_scanned < self.min_bytes_scanned:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[TieredMappingSummary]) -> list[TieredMappingSummary]:
        matched: list[TieredMappingSummary] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_tiered_mapping_summaries(
    store: TieredMappingSummaryStore,
    query: TieredMappingSummaryQuery,
) -> list[TieredMappingSummary]:
    return query.apply(store.list())


def normalize_tiered_mapping_summary_code(code: str) -> str:
    """Puts a tiered mapping summary code in its canonical TMS- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("TMS-"):
        return clean
    return f"TMS-{clean.replace(' ', '-')}"


def tiered_mapping_summary_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 10)) * 1.34
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def probe_tiered_mapping_summary() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("tiered-mapping-summary")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 5)
    except ValueError:
        return -1
    calls += used
    return calls


def classify_tiered_mapping_summary(score: float) -> str:
    """Names the band a tiered mapping summary score falls in."""
    if score < 2.4:
        return "medium"
    if score < 48.0:
        return "elevated"
    return "low"

"""Default consent quotas: the record, its validation rules, stores, calculation, reports, workflow, and policies.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take, unique_strings
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp, clamp_float, percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class DefaultConsentQuotaStatus(StrEnum):
    """Where a default consent quota is in its life cycle."""

    PLANNED = "planned"
    SCHEDULED = "scheduled"
    IN_PROGRESS = "in_progress"
    COMPLETED = "completed"
    CANCELLED = "cancelled"


@dataclass
class DefaultConsentQuota:
    """A default consent quota as the consent team keeps it."""

    code: str
    title: str
    minimum: float
    row_count: int
    dataset_id: str
    status: DefaultConsentQuotaStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case DefaultConsentQuotaStatus.CANCELLED:
                return True
        return False

    def can_move_to(self, next_: DefaultConsentQuotaStatus) -> bool:
        match self.status:
            case DefaultConsentQuotaStatus.PLANNED:
                match next_:
                    case DefaultConsentQuotaStatus.COMPLETED:
                        return True
                return False
            case DefaultConsentQuotaStatus.SCHEDULED:
                return next_ == DefaultConsentQuotaStatus.IN_PROGRESS or next_ == DefaultConsentQuotaStatus.COMPLETED
            case DefaultConsentQuotaStatus.IN_PROGRESS:
                return next_ == DefaultConsentQuotaStatus.CANCELLED
            case DefaultConsentQuotaStatus.COMPLETED:
                return next_ == DefaultConsentQuotaStatus.CANCELLED
        return False

    def move_to(self, next_: DefaultConsentQuotaStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"default consent quota {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code}: {self.title}"

    def net_exposure(self) -> float:
        return round(self.minimum + float(self.row_count), 2)

    def copy(self) -> DefaultConsentQuota:
        return DefaultConsentQuota(
            code=self.code,
            title=self.title,
            minimum=self.minimum,
            row_count=self.row_count,
            dataset_id=self.dataset_id,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.title)


def new_default_consent_quota(code: str, title: str) -> DefaultConsentQuota:
    """Starts a default consent quota in status planned."""
    return DefaultConsentQuota(
        code=code,
        title=title,
        minimum=0.0,
        row_count=0,
        dataset_id="",
        status=DefaultConsentQuotaStatus.PLANNED,
    )


class DefaultConsentQuotaRule(Protocol):
    """A rule a default consent quota must pass. Check returns its problems, or none."""

    def check(self, item: DefaultConsentQuota) -> list[str]: ...


@dataclass
class DefaultConsentQuotaRequiredTitleRule:
    message: str

    def check(self, item: DefaultConsentQuota) -> list[str]:
        if item.title.strip() == "":
            return [self.message]
        return []


@dataclass
class DefaultConsentQuotaRequiredCodeRule:
    message: str

    def check(self, item: DefaultConsentQuota) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class DefaultConsentQuotaRequiredDatasetIdRule:
    message: str

    def check(self, item: DefaultConsentQuota) -> list[str]:
        if item.dataset_id.strip() == "":
            return [self.message]
        return []


@dataclass
class DefaultConsentQuotaTitleLengthRule:
    max_length: int

    def check(self, item: DefaultConsentQuota) -> list[str]:
        size = len(item.title)
        if size > self.max_length:
            return [f"title is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class DefaultConsentQuotaValidator:
    """Runs every rule of a default consent quota."""

    rules: list[DefaultConsentQuotaRule]

    def validate(self, item: DefaultConsentQuota) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: DefaultConsentQuota) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[DefaultConsentQuota]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_default_consent_quota_validator() -> DefaultConsentQuotaValidator:
    return DefaultConsentQuotaValidator(
        rules=[DefaultConsentQuotaRequiredTitleRule(message="default consent quota needs an entry"), DefaultConsentQuotaRequiredCodeRule(message="default consent quota needs this field"), DefaultConsentQuotaRequiredDatasetIdRule(message="default consent quota needs an entry"), DefaultConsentQuotaTitleLengthRule(max_length=32)],
    )


class DefaultConsentQuotaStore(Protocol):
    """Keeps default consent quotas by code."""

    def find(self, code: str) -> DefaultConsentQuota | None: ...

    def save(self, item: DefaultConsentQuota) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[DefaultConsentQuota]: ...


@dataclass
class MemoryDefaultConsentQuotaStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, DefaultConsentQuota]
    order: list[str]

    def find(self, code: str) -> DefaultConsentQuota | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: DefaultConsentQuota) -> None:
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

    def list(self) -> list[DefaultConsentQuota]:
        out: list[DefaultConsentQuota] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_default_consent_quota_store() -> DefaultConsentQuotaStore:
    return MemoryDefaultConsentQuotaStore(items={}, order=[])


@dataclass
class CachedDefaultConsentQuotaStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryDefaultConsentQuotaStore
    entries: dict[str, DefaultConsentQuota]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> DefaultConsentQuota | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> DefaultConsentQuota | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: DefaultConsentQuota) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[DefaultConsentQuota]:
        return self.inner.list()


def new_cached_default_consent_quota_store(
    inner: MemoryDefaultConsentQuotaStore,
    ttl: int,
    clock: Clock,
) -> DefaultConsentQuotaStore:
    return CachedDefaultConsentQuotaStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class DefaultConsentQuotaQuery:
    """Selects default consent quotas. Empty fields match all."""

    title: str
    min_minimum: float
    statuses: list[str]
    limit: int

    def matches(self, item: DefaultConsentQuota) -> bool:
        if self.title != "" and normalize(item.title) != normalize(self.title):
            return False
        if item.minimum < self.min_minimum:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[DefaultConsentQuota]) -> list[DefaultConsentQuota]:
        matched: list[DefaultConsentQuota] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_default_consent_quotas(
    store: DefaultConsentQuotaStore,
    query: DefaultConsentQuotaQuery,
) -> list[DefaultConsentQuota]:
    return query.apply(store.list())


class DefaultConsentQuotaFactor(Protocol):
    """One step of the default consent quota calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: DefaultConsentQuota, value: float) -> float: ...


@dataclass
class PercentDefaultConsentQuotaAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: DefaultConsentQuota, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class FlaggedDefaultConsentQuotaAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: DefaultConsentQuota, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class TieredDefaultConsentQuotaAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: DefaultConsentQuota, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class DefaultConsentQuotaRowCountOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus row count times {self.weight}"

    def adjust(self, item: DefaultConsentQuota, value: float) -> float:
        return value + float(item.row_count) * self.weight


@dataclass
class RoundingDefaultConsentQuotaAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: DefaultConsentQuota, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class MinimumDefaultConsentQuotaAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: DefaultConsentQuota, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class DefaultConsentQuotaEngine:
    """Runs the default consent quota steps in order and keeps a trace of each."""

    steps: list[DefaultConsentQuotaFactor]
    trace: list[str]
    floor: float
    ceiling: float

    def compute(self, item: DefaultConsentQuota) -> float:
        current = item.net_exposure()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[DefaultConsentQuota]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.compute(item)
        return results


def default_default_consent_quota_engine(flags: Registry) -> DefaultConsentQuotaEngine:
    return DefaultConsentQuotaEngine(
        steps=[PercentDefaultConsentQuotaAdjuster(percent=22.2), FlaggedDefaultConsentQuotaAdjuster(flags=flags, flag="default-consent-quota-rolling", percent=-8.7), TieredDefaultConsentQuotaAdjuster(bounds=[3841.0, 7987.0], rates=[1.0, 0.83]), DefaultConsentQuotaRowCountOffsetAdjuster(weight=1.71), RoundingDefaultConsentQuotaAdjuster(step=5.0), MinimumDefaultConsentQuotaAdjuster(minimum=44.3)],
        trace=[],
        floor=1.7,
        ceiling=56969.1,
    )


@dataclass
class DefaultConsentQuotaReport:
    """Totals of default consent quotas by title."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["title", "count", "total", "share"])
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


def build_default_consent_quota_report(
    title: str,
    items: list[DefaultConsentQuota],
    clock: Clock,
) -> DefaultConsentQuotaReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        if item.is_terminal():
            continue
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.net_exposure()
        counts[key] = counts.get(key, 0) + 1
    return DefaultConsentQuotaReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class DefaultConsentQuotaDesk:
    """Moves default consent quotas through their life cycle and keeps a journal of what it did."""

    store: DefaultConsentQuotaStore
    validator: DefaultConsentQuotaValidator
    clock: Clock
    journal: list[str]
    engine: DefaultConsentQuotaEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def start(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"default consent quota {code} not found")
        self.validator.require_valid(item)
        item.move_to(DefaultConsentQuotaStatus.SCHEDULED)
        self.store.save(item)
        self._note(f"{code} is scheduled")

    def finish(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"default consent quota {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(DefaultConsentQuotaStatus.CANCELLED)
        self.store.save(item)
        self._note(f"{code} is cancelled: {reason}")

    def score(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"default consent quota {code} not found")
        result = self.engine.compute(item)
        self._note(f"{code} evaluated at {result}")
        return result

    def review_stale(self, cutoff: int) -> int:
        changed = 0
        for item in self.store.list():
            if item.is_terminal():
                continue
            problems = self.validator.validate(item)
            if len(problems) == 0:
                continue
            self._note(f"{item.code} needs attention: {', '.join(problems)}")
            changed += 1
        return changed


def new_default_consent_quota_desk(
    store: DefaultConsentQuotaStore,
    clock: Clock,
    flags: Registry,
) -> DefaultConsentQuotaDesk:
    return DefaultConsentQuotaDesk(
        store=store,
        validator=default_default_consent_quota_validator(),
        clock=clock,
        journal=[],
        engine=default_default_consent_quota_engine(flags),
    )


def classify_default_consent_quota(score: float) -> str:
    """Names the band a default consent quota score falls in."""
    if score < 22.7:
        return "watch"
    if score < 42.3:
        return "critical"
    if score < 65.3:
        return "low"
    if score < 74.7:
        return "minimal"
    return "elevated"


def merge_default_consent_quota_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def default_consent_quota_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    # No grace period.
    return span // 60


def default_consent_quota_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 10)) * 2.81
    if not active:
        weight = weight / 2.0
    return round(weight, 2)

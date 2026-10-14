"""Regional chargeback summaries: the record, its validation rules, stores, calculation, views, workflow, and policies.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.numbers import clamp_float, round_to
from acme_data.kit.text import normalize, truncate


class RegionalChargebackSummaryStatus(StrEnum):
    """Where a regional chargeback summary is in its life cycle."""

    OPEN = "open"
    IN_REVIEW = "in_review"
    RESOLVED = "resolved"
    REOPENED = "reopened"
    ARCHIVED = "archived"


@dataclass
class RegionalChargebackSummary:
    """A regional chargeback summary. Its code is unique within a tenant."""

    code: str
    name: str
    reviewer: str
    feature_name: str
    partition: str
    attributes: dict[str, str]
    expires_at: int
    attempts: int
    sample_rate: float
    active: bool
    model_id: str
    status: RegionalChargebackSummaryStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case RegionalChargebackSummaryStatus.ARCHIVED:
                return True
        return False

    def can_move_to(self, next_: RegionalChargebackSummaryStatus) -> bool:
        match self.status:
            case RegionalChargebackSummaryStatus.OPEN:
                return next_ == RegionalChargebackSummaryStatus.IN_REVIEW or next_ == RegionalChargebackSummaryStatus.ARCHIVED
            case RegionalChargebackSummaryStatus.IN_REVIEW:
                return next_ == RegionalChargebackSummaryStatus.RESOLVED
            case RegionalChargebackSummaryStatus.RESOLVED:
                match next_:
                    case RegionalChargebackSummaryStatus.REOPENED | RegionalChargebackSummaryStatus.ARCHIVED:
                        return True
                return False
            case RegionalChargebackSummaryStatus.REOPENED:
                return next_ == RegionalChargebackSummaryStatus.ARCHIVED
        return False

    def move_to(self, next_: RegionalChargebackSummaryStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"regional chargeback summary {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.expires_at = int(time.time())

    def label(self) -> str:
        return f"{'regional chargeback summary'} {self.code}"

    def attribute(self, key: str, fallback: str) -> str:
        found = self.attributes.get(key)
        if found is None:
            return fallback
        if found.strip() == "":
            return fallback
        return found

    def adjusted_exposure(self) -> float:
        return round(float(self.expires_at) + self.sample_rate, 2)

    def copy(self) -> RegionalChargebackSummary:
        return RegionalChargebackSummary(
            code=self.code,
            name=self.name,
            reviewer=self.reviewer,
            feature_name=self.feature_name,
            partition=self.partition,
            attributes=self.attributes,
            expires_at=self.expires_at,
            attempts=self.attempts,
            sample_rate=self.sample_rate,
            active=self.active,
            model_id=self.model_id,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.name)


def new_regional_chargeback_summary(code: str, name: str) -> RegionalChargebackSummary:
    """Starts a regional chargeback summary in status open."""
    return RegionalChargebackSummary(
        code=code,
        name=name,
        reviewer="",
        feature_name="",
        partition="",
        attributes={},
        expires_at=0,
        attempts=0,
        sample_rate=0.0,
        active=False,
        model_id="",
        status=RegionalChargebackSummaryStatus.OPEN,
    )


class RegionalChargebackSummaryRule(Protocol):
    """A rule a regional chargeback summary must pass. Check returns its problems, or none."""

    def check(self, item: RegionalChargebackSummary) -> list[str]: ...


@dataclass
class RegionalChargebackSummaryCodePrefixRule:
    prefix: str

    def check(self, item: RegionalChargebackSummary) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class RegionalChargebackSummaryFeatureNameLengthRule:
    max_length: int

    def check(self, item: RegionalChargebackSummary) -> list[str]:
        size = len(item.feature_name)
        if size > self.max_length:
            return [f"feature name is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class RegionalChargebackSummaryAttemptsRangeRule:
    min: int
    max: int

    def check(self, item: RegionalChargebackSummary) -> list[str]:
        value = item.attempts
        problems: list[str] = []
        if value < self.min:
            problems.append(f"attempts {value} is below {self.min}")
        if value > self.max:
            problems.append(f"attempts {value} is above {self.max}")
        return problems


@dataclass
class RegionalChargebackSummaryCodeLengthRule:
    max_length: int

    def check(self, item: RegionalChargebackSummary) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class RegionalChargebackSummaryAllowedModelIdRule:
    allowed: list[str]

    def check(self, item: RegionalChargebackSummary) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.model_id) in self.allowed:
            return [f"model id {item.model_id} is inconsistent"]
        return []


@dataclass
class RegionalChargebackSummaryExpiresAtRangeRule:
    min: int
    max: int

    def check(self, item: RegionalChargebackSummary) -> list[str]:
        value = item.expires_at
        problems: list[str] = []
        if value < self.min:
            problems.append(f"expires at {value} is below {self.min}")
        if value > self.max:
            problems.append(f"expires at {value} is above {self.max}")
        return problems


@dataclass
class RegionalChargebackSummaryValidator:
    """Runs every rule of a regional chargeback summary."""

    rules: list[RegionalChargebackSummaryRule]

    def validate(self, item: RegionalChargebackSummary) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: RegionalChargebackSummary) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[RegionalChargebackSummary]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_regional_chargeback_summary_validator() -> RegionalChargebackSummaryValidator:
    return RegionalChargebackSummaryValidator(
        rules=[RegionalChargebackSummaryCodePrefixRule(prefix="Q"), RegionalChargebackSummaryFeatureNameLengthRule(max_length=80), RegionalChargebackSummaryAttemptsRangeRule(min=120, max=1000), RegionalChargebackSummaryCodeLengthRule(max_length=80), RegionalChargebackSummaryAllowedModelIdRule(allowed=[]), RegionalChargebackSummaryExpiresAtRangeRule(min=16, max=1000)],
    )


class RegionalChargebackSummaryStore(Protocol):
    """Keeps regional chargeback summaries by code."""

    def find(self, code: str) -> RegionalChargebackSummary | None: ...

    def save(self, item: RegionalChargebackSummary) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[RegionalChargebackSummary]: ...


@dataclass
class MemoryRegionalChargebackSummaryStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, RegionalChargebackSummary]
    order: list[str]

    def find(self, code: str) -> RegionalChargebackSummary | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: RegionalChargebackSummary) -> None:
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

    def list(self) -> list[RegionalChargebackSummary]:
        out: list[RegionalChargebackSummary] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_regional_chargeback_summary_store() -> RegionalChargebackSummaryStore:
    return MemoryRegionalChargebackSummaryStore(items={}, order=[])


@dataclass
class CachedRegionalChargebackSummaryStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryRegionalChargebackSummaryStore
    entries: dict[str, RegionalChargebackSummary]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> RegionalChargebackSummary | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> RegionalChargebackSummary | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: RegionalChargebackSummary) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[RegionalChargebackSummary]:
        return self.inner.list()


def new_cached_regional_chargeback_summary_store(
    inner: MemoryRegionalChargebackSummaryStore,
    ttl: int,
    clock: Clock,
) -> RegionalChargebackSummaryStore:
    return CachedRegionalChargebackSummaryStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class RegionalChargebackSummaryQuery:
    """Selects regional chargeback summaries. Empty fields match all."""

    name: str
    min_expires_at: int
    statuses: list[str]
    limit: int

    def matches(self, item: RegionalChargebackSummary) -> bool:
        if self.name != "" and normalize(item.name) != normalize(self.name):
            return False
        if item.expires_at < self.min_expires_at:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[RegionalChargebackSummary]) -> list[RegionalChargebackSummary]:
        matched: list[RegionalChargebackSummary] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_regional_chargeback_summaries(
    store: RegionalChargebackSummaryStore,
    query: RegionalChargebackSummaryQuery,
) -> list[RegionalChargebackSummary]:
    return query.apply(store.list())


class RegionalChargebackSummaryStep(Protocol):
    """One step of the regional chargeback summary calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: RegionalChargebackSummary, value: float) -> float: ...


@dataclass
class RoundingRegionalChargebackSummaryAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: RegionalChargebackSummary, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class RegionalChargebackSummaryExpiresAtOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus expires at times {self.weight}"

    def adjust(self, item: RegionalChargebackSummary, value: float) -> float:
        return value + float(item.expires_at) * self.weight


@dataclass
class TieredRegionalChargebackSummaryAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: RegionalChargebackSummary, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class RegionalChargebackSummaryEngine:
    """Runs the regional chargeback summary steps in order and keeps a trace of each."""

    steps: list[RegionalChargebackSummaryStep]
    trace: list[str]
    floor: float
    ceiling: float

    def compute(self, item: RegionalChargebackSummary) -> float:
        current = item.adjusted_exposure()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[RegionalChargebackSummary]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.compute(item)
        return results


def default_regional_chargeback_summary_engine() -> RegionalChargebackSummaryEngine:
    return RegionalChargebackSummaryEngine(
        steps=[RoundingRegionalChargebackSummaryAdjuster(step=0.25), RegionalChargebackSummaryExpiresAtOffsetAdjuster(weight=0.47), TieredRegionalChargebackSummaryAdjuster(bounds=[1354.0, 4063.0, 4273.0, 5181.0], rates=[0.84, 0.85, 0.87, 0.8])],
        trace=[],
        floor=2.3,
        ceiling=71044.8,
    )


@dataclass
class RegionalChargebackSummaryView:
    """How screens and exports show a regional chargeback summary."""

    code: str
    name_text: str
    reviewer_text: str
    feature_name: str
    partition: str
    expires_at: str
    attempts: str
    sample_rate: str
    active: str
    model_id_text: str
    status_label: str


def to_regional_chargeback_summary_view(item: RegionalChargebackSummary) -> RegionalChargebackSummaryView:
    return RegionalChargebackSummaryView(
        code=item.code,
        name_text=truncate(item.name, 40),
        reviewer_text=truncate(item.reviewer, 80),
        feature_name=item.feature_name,
        partition=item.partition,
        expires_at=str(item.expires_at),
        attempts=str(item.attempts),
        sample_rate=format(item.sample_rate, ".2f"),
        active=f"{item.active}",
        model_id_text=truncate(item.model_id, 40),
        status_label=f"{item.status}".upper(),
    )


def to_regional_chargeback_summary_views(
    items: list[RegionalChargebackSummary],
) -> list[RegionalChargebackSummaryView]:
    views: list[RegionalChargebackSummaryView] = []
    for item in items:
        views.append(to_regional_chargeback_summary_view(item))
    return views


def sum_regional_chargeback_summary_view(view: RegionalChargebackSummaryView) -> float:
    parsed_expires_at = int(view.expires_at)
    parsed_attempts = int(view.attempts)
    parsed_sample_rate = float(view.sample_rate)
    return float(parsed_expires_at) + float(parsed_attempts) + parsed_sample_rate


@dataclass
class RegionalChargebackSummaryManager:
    """Moves regional chargeback summaries through their life cycle and keeps a journal of what it did."""

    store: RegionalChargebackSummaryStore
    validator: RegionalChargebackSummaryValidator
    clock: Clock
    journal: list[str]
    engine: RegionalChargebackSummaryEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def submit(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"regional chargeback summary {code} not found")
        self.validator.require_valid(item)
        item.move_to(RegionalChargebackSummaryStatus.IN_REVIEW)
        self.store.save(item)
        self._note(f"{code} is in review")

    def complete(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"regional chargeback summary {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(RegionalChargebackSummaryStatus.ARCHIVED)
        self.store.save(item)
        self._note(f"{code} is archived: {reason}")

    def quote(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"regional chargeback summary {code} not found")
        result = self.engine.compute(item)
        self._note(f"{code} evaluated at {result}")
        return result

    def scan(self, cutoff: int) -> int:
        changed = 0
        for item in self.store.list():
            if item.is_terminal():
                continue
            if item.expires_at > cutoff:
                continue
            problems = self.validator.validate(item)
            if len(problems) == 0:
                continue
            self._note(f"{item.code} needs attention: {', '.join(problems)}")
            changed += 1
        return changed


def new_regional_chargeback_summary_manager(
    store: RegionalChargebackSummaryStore,
    clock: Clock,
) -> RegionalChargebackSummaryManager:
    return RegionalChargebackSummaryManager(
        store=store,
        validator=default_regional_chargeback_summary_validator(),
        clock=clock,
        journal=[],
        engine=default_regional_chargeback_summary_engine(),
    )


def regional_chargeback_summary_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    # No grace period.
    return span // 60


def regional_chargeback_summary_bucket(value: float) -> str:
    lower = round_to(value - 2.5, 5.0)
    return f"{lower}-{lower + 5.0}"

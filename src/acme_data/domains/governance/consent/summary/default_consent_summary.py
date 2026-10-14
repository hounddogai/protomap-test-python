"""Default consent summaries: the record, its validation rules, stores, calculation, reports, policies, and what it
derives from other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.governance.access_request.cycle.access_request_cycle import (
    normalize_access_request_cycle_code,
)
from acme_data.domains.governance.access_request.cycle.fallback_access_request_slot import FallbackAccessRequestSlot
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take, unique_strings
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import percent, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class DefaultConsentSummaryStatus(StrEnum):
    """Where a default consent summary is in its life cycle."""

    CREATED = "created"
    VALIDATED = "validated"
    PUBLISHED = "published"
    RETIRED = "retired"


@dataclass
class DefaultConsentSummary:
    """The record of a default consent summary and its current status."""

    code: str
    label: str
    drift: float
    description: str
    schema_version: int
    status: DefaultConsentSummaryStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case DefaultConsentSummaryStatus.RETIRED:
                return True
        return False

    def can_move_to(self, next_: DefaultConsentSummaryStatus) -> bool:
        match self.status:
            case DefaultConsentSummaryStatus.CREATED:
                match next_:
                    case DefaultConsentSummaryStatus.VALIDATED | DefaultConsentSummaryStatus.RETIRED:
                        return True
                return False
            case DefaultConsentSummaryStatus.VALIDATED:
                match next_:
                    case DefaultConsentSummaryStatus.PUBLISHED | DefaultConsentSummaryStatus.RETIRED:
                        return True
                return False
            case DefaultConsentSummaryStatus.PUBLISHED:
                return next_ == DefaultConsentSummaryStatus.RETIRED
        return False

    def move_to(self, next_: DefaultConsentSummaryStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"default consent summary {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.schema_version += 1

    def display_label(self) -> str:
        return f"{self.code} / {self.label}"

    def net_exposure(self) -> float:
        return round(self.drift * float(self.schema_version), 2)

    def copy(self) -> DefaultConsentSummary:
        return DefaultConsentSummary(
            code=self.code,
            label=self.label,
            drift=self.drift,
            description=self.description,
            schema_version=self.schema_version,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.label)


def new_default_consent_summary(code: str, label: str) -> DefaultConsentSummary:
    """Starts a default consent summary in status created."""
    return DefaultConsentSummary(
        code=code,
        label=label,
        drift=0.0,
        description="",
        schema_version=0,
        status=DefaultConsentSummaryStatus.CREATED,
    )


class DefaultConsentSummaryRule(Protocol):
    """A rule a default consent summary must pass. Check returns its problems, or none."""

    def check(self, item: DefaultConsentSummary) -> list[str]: ...


@dataclass
class DefaultConsentSummaryDescriptionLengthRule:
    max_length: int

    def check(self, item: DefaultConsentSummary) -> list[str]:
        size = len(item.description)
        if size > self.max_length:
            return [f"description is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class DefaultConsentSummaryDriftRangeRule:
    min: float
    max: float

    def check(self, item: DefaultConsentSummary) -> list[str]:
        value = item.drift
        if value < self.min or value > self.max:
            return [f"drift {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class DefaultConsentSummaryAllowedDescriptionRule:
    allowed: list[str]

    def check(self, item: DefaultConsentSummary) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.description) in self.allowed:
            return [f"description {item.description} is stale"]
        return []


@dataclass
class DefaultConsentSummaryCodeLengthRule:
    max_length: int

    def check(self, item: DefaultConsentSummary) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class DefaultConsentSummaryValidator:
    """Runs every rule of a default consent summary."""

    rules: list[DefaultConsentSummaryRule]

    def validate(self, item: DefaultConsentSummary) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: DefaultConsentSummary) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[DefaultConsentSummary]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_default_consent_summary_validator() -> DefaultConsentSummaryValidator:
    return DefaultConsentSummaryValidator(
        rules=[DefaultConsentSummaryDescriptionLengthRule(max_length=3600), DefaultConsentSummaryDriftRangeRule(min=5.5, max=4743.4), DefaultConsentSummaryAllowedDescriptionRule(allowed=[]), DefaultConsentSummaryCodeLengthRule(max_length=64)],
    )


class DefaultConsentSummaryStore(Protocol):
    """Keeps default consent summaries by code."""

    def find(self, code: str) -> DefaultConsentSummary | None: ...

    def save(self, item: DefaultConsentSummary) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[DefaultConsentSummary]: ...


@dataclass
class MemoryDefaultConsentSummaryStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, DefaultConsentSummary]
    order: list[str]

    def find(self, code: str) -> DefaultConsentSummary | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: DefaultConsentSummary) -> None:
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

    def list(self) -> list[DefaultConsentSummary]:
        out: list[DefaultConsentSummary] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_default_consent_summary_store() -> DefaultConsentSummaryStore:
    return MemoryDefaultConsentSummaryStore(items={}, order=[])


@dataclass
class CachedDefaultConsentSummaryStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryDefaultConsentSummaryStore
    entries: dict[str, DefaultConsentSummary]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> DefaultConsentSummary | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> DefaultConsentSummary | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: DefaultConsentSummary) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[DefaultConsentSummary]:
        return self.inner.list()


def new_cached_default_consent_summary_store(
    inner: MemoryDefaultConsentSummaryStore,
    ttl: int,
    clock: Clock,
) -> DefaultConsentSummaryStore:
    return CachedDefaultConsentSummaryStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class DefaultConsentSummaryQuery:
    """Selects default consent summaries. Empty fields match all."""

    label: str
    min_drift: float
    statuses: list[str]
    limit: int

    def matches(self, item: DefaultConsentSummary) -> bool:
        if self.label != "" and normalize(item.label) != normalize(self.label):
            return False
        if item.drift < self.min_drift:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[DefaultConsentSummary]) -> list[DefaultConsentSummary]:
        matched: list[DefaultConsentSummary] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_default_consent_summaries(
    store: DefaultConsentSummaryStore,
    query: DefaultConsentSummaryQuery,
) -> list[DefaultConsentSummary]:
    return query.apply(store.list())


class DefaultConsentSummaryAdjuster(Protocol):
    """One step of the default consent summary calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: DefaultConsentSummary, value: float) -> float: ...


@dataclass
class PercentDefaultConsentSummaryAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: DefaultConsentSummary, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class TieredDefaultConsentSummaryAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: DefaultConsentSummary, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class LabelDefaultConsentSummaryAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by label"

    def adjust(self, item: DefaultConsentSummary, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class FlaggedDefaultConsentSummaryAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: DefaultConsentSummary, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class CapDefaultConsentSummaryAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: DefaultConsentSummary, value: float) -> float:
        return min(value, self.cap)


@dataclass
class RoundingDefaultConsentSummaryAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: DefaultConsentSummary, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class DefaultConsentSummaryEngine:
    """Runs the default consent summary steps in order and keeps a trace of each."""

    steps: list[DefaultConsentSummaryAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def price(self, item: DefaultConsentSummary) -> float:
        current = item.net_exposure()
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

    def evaluate_all(self, items: list[DefaultConsentSummary]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.price(item)
        return results


def default_default_consent_summary_engine(flags: Registry) -> DefaultConsentSummaryEngine:
    return DefaultConsentSummaryEngine(
        steps=[PercentDefaultConsentSummaryAdjuster(percent=8.4), TieredDefaultConsentSummaryAdjuster(bounds=[3225.0, 4928.0], rates=[1.04, 0.8]), LabelDefaultConsentSummaryAdjuster(factors={"online": 1.08, "central": 1.23}), FlaggedDefaultConsentSummaryAdjuster(flags=flags, flag="default-consent-summary-batched", percent=1.3), CapDefaultConsentSummaryAdjuster(cap=16159.0), RoundingDefaultConsentSummaryAdjuster(step=1.0)],
        trace=[],
        floor=0.5,
        ceiling=16859.7,
    )


@dataclass
class DefaultConsentSummaryReport:
    """Totals of default consent summaries by label."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["label", "count", "total", "share"])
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


def build_default_consent_summary_report(
    title: str,
    items: list[DefaultConsentSummary],
    clock: Clock,
) -> DefaultConsentSummaryReport:
    groups: dict[str, list[DefaultConsentSummary]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[DefaultConsentSummary] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.net_exposure()), 2)
        counts[key] = len(members)
    return DefaultConsentSummaryReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def probe_default_consent_summary() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("default-consent-summary")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 3)
    except ValueError:
        return -1
    calls += used
    return calls


def normalize_default_consent_summary_code(code: str) -> str:
    """Puts a default consent summary code in its canonical DCS- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("DCS-"):
        return clean
    return f"DCS-{clean.replace(' ', '-')}"


def default_consent_summary_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    # No grace period.
    return span // 60


def merge_default_consent_summary_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def summarize_fallback_access_request_slots_for_summary(items: list[FallbackAccessRequestSlot]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.net_load()
    return totals


def derive_default_consent_summaries_from_slot(
    items: list[FallbackAccessRequestSlot],
) -> list[DefaultConsentSummary]:
    out: list[DefaultConsentSummary] = []
    for item in items:
        derived = new_default_consent_summary(item.code + "-draft", item.label())
        out.append(derived)
    return out


def estimate_default_consent_summary(item: DefaultConsentSummary) -> str:
    return normalize_access_request_cycle_code(item.code)

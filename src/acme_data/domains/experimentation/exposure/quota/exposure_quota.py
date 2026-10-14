"""Exposure quotas: the record, its validation rules, stores, calculation, reports, workflow, policies, and what it
derives from other records.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.experimentation.metric.claim.adaptive_metric_segment import AdaptiveMetricSegment
from acme_data.domains.experimentation.metric.claim.pending_metric_claim import normalize_pending_metric_claim_code
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take, unique_strings
from acme_data.kit.numbers import clamp_float, percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class ExposureQuotaStatus(StrEnum):
    """Where a exposure quota is in its life cycle."""

    PROPOSED = "proposed"
    APPROVED = "approved"
    REJECTED = "rejected"
    WITHDRAWN = "withdrawn"


@dataclass
class ExposureQuota:
    """A exposure quota. Its code is unique within a tenant."""

    code: str
    name: str
    column: str
    locale: str
    updated_at: int
    rate: float
    status: ExposureQuotaStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ExposureQuotaStatus.WITHDRAWN:
                return True
        return False

    def can_move_to(self, next_: ExposureQuotaStatus) -> bool:
        match self.status:
            case ExposureQuotaStatus.PROPOSED:
                return next_ == ExposureQuotaStatus.APPROVED or next_ == ExposureQuotaStatus.REJECTED
            case ExposureQuotaStatus.APPROVED:
                match next_:
                    case ExposureQuotaStatus.REJECTED | ExposureQuotaStatus.WITHDRAWN:
                        return True
                return False
            case ExposureQuotaStatus.REJECTED:
                match next_:
                    case ExposureQuotaStatus.WITHDRAWN:
                        return True
                return False
        return False

    def move_to(self, next_: ExposureQuotaStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"exposure quota {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.updated_at = int(time.time())

    def label(self) -> str:
        return f"{'exposure quota'} {self.code}"

    def effective_value(self) -> float:
        return round(self.rate + float(self.updated_at), 2)

    def copy(self) -> ExposureQuota:
        return ExposureQuota(
            code=self.code,
            name=self.name,
            column=self.column,
            locale=self.locale,
            updated_at=self.updated_at,
            rate=self.rate,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.locale)


def new_exposure_quota(code: str, name: str) -> ExposureQuota:
    """Starts a exposure quota in status proposed."""
    return ExposureQuota(
        code=code,
        name=name,
        column="",
        locale="",
        updated_at=0,
        rate=0.0,
        status=ExposureQuotaStatus.PROPOSED,
    )


class ExposureQuotaRule(Protocol):
    """A rule a exposure quota must pass. Check returns its problems, or none."""

    def check(self, item: ExposureQuota) -> list[str]: ...


@dataclass
class ExposureQuotaNameLengthRule:
    max_length: int

    def check(self, item: ExposureQuota) -> list[str]:
        size = len(item.name)
        if size > self.max_length:
            return [f"name is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ExposureQuotaRateRangeRule:
    min: float
    max: float

    def check(self, item: ExposureQuota) -> list[str]:
        value = item.rate
        problems: list[str] = []
        if value < self.min:
            problems.append(f"rate {value} is below {self.min}")
        if value > self.max:
            problems.append(f"rate {value} is above {self.max}")
        return problems


@dataclass
class ExposureQuotaLocaleLengthRule:
    max_length: int

    def check(self, item: ExposureQuota) -> list[str]:
        size = len(item.locale)
        if size > self.max_length:
            return [f"locale is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ExposureQuotaRequiredNameRule:
    message: str

    def check(self, item: ExposureQuota) -> list[str]:
        if item.name.strip() == "":
            return [self.message]
        return []


@dataclass
class ExposureQuotaUpdatedAtRangeRule:
    min: int
    max: int

    def check(self, item: ExposureQuota) -> list[str]:
        value = item.updated_at
        problems: list[str] = []
        if value < self.min:
            problems.append(f"updated at {value} is below {self.min}")
        if value > self.max:
            problems.append(f"updated at {value} is above {self.max}")
        return problems


@dataclass
class ExposureQuotaRequiredColumnRule:
    message: str

    def check(self, item: ExposureQuota) -> list[str]:
        if item.column.strip() == "":
            return [self.message]
        return []


@dataclass
class ExposureQuotaValidator:
    """Runs every rule of a exposure quota."""

    rules: list[ExposureQuotaRule]

    def validate(self, item: ExposureQuota) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: ExposureQuota) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[ExposureQuota]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_exposure_quota_validator() -> ExposureQuotaValidator:
    return ExposureQuotaValidator(
        rules=[ExposureQuotaNameLengthRule(max_length=64), ExposureQuotaRateRangeRule(min=8.4, max=4717.1), ExposureQuotaLocaleLengthRule(max_length=32), ExposureQuotaRequiredNameRule(message="exposure quota needs this field"), ExposureQuotaUpdatedAtRangeRule(min=32, max=64), ExposureQuotaRequiredColumnRule(message="exposure quota needs a value")],
    )


class ExposureQuotaStore(Protocol):
    """Keeps exposure quotas by code."""

    def find(self, code: str) -> ExposureQuota | None: ...

    def save(self, item: ExposureQuota) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[ExposureQuota]: ...


@dataclass
class MemoryExposureQuotaStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, ExposureQuota]
    order: list[str]

    def find(self, code: str) -> ExposureQuota | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: ExposureQuota) -> None:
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

    def list(self) -> list[ExposureQuota]:
        out: list[ExposureQuota] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_exposure_quota_store() -> ExposureQuotaStore:
    return MemoryExposureQuotaStore(items={}, order=[])


@dataclass
class CachedExposureQuotaStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryExposureQuotaStore
    entries: dict[str, ExposureQuota]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> ExposureQuota | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> ExposureQuota | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: ExposureQuota) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[ExposureQuota]:
        return self.inner.list()


def new_cached_exposure_quota_store(inner: MemoryExposureQuotaStore, ttl: int, clock: Clock) -> ExposureQuotaStore:
    return CachedExposureQuotaStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class ExposureQuotaQuery:
    """Selects exposure quotas. Empty fields match all."""

    locale: str
    min_updated_at: int
    statuses: list[str]
    limit: int

    def matches(self, item: ExposureQuota) -> bool:
        if self.locale != "" and normalize(item.locale) != normalize(self.locale):
            return False
        if item.updated_at < self.min_updated_at:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[ExposureQuota]) -> list[ExposureQuota]:
        matched: list[ExposureQuota] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_exposure_quotas(store: ExposureQuotaStore, query: ExposureQuotaQuery) -> list[ExposureQuota]:
    return query.apply(store.list())


class ExposureQuotaModifier(Protocol):
    """One step of the exposure quota calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: ExposureQuota, value: float) -> float: ...


@dataclass
class ExposureQuotaUpdatedAtOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus updated at times {self.weight}"

    def adjust(self, item: ExposureQuota, value: float) -> float:
        return value + float(item.updated_at) * self.weight


@dataclass
class LocaleExposureQuotaAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by locale"

    def adjust(self, item: ExposureQuota, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class PercentExposureQuotaAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: ExposureQuota, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class RoundingExposureQuotaAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: ExposureQuota, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class CapExposureQuotaAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: ExposureQuota, value: float) -> float:
        return min(value, self.cap)


@dataclass
class MinimumExposureQuotaAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: ExposureQuota, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class ExposureQuotaEngine:
    """Runs the exposure quota steps in order and keeps a trace of each."""

    steps: list[ExposureQuotaModifier]
    trace: list[str]
    floor: float
    ceiling: float

    def compute(self, item: ExposureQuota) -> float:
        current = item.effective_value()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[ExposureQuota]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.compute(item)
        return results


def default_exposure_quota_engine() -> ExposureQuotaEngine:
    return ExposureQuotaEngine(
        steps=[ExposureQuotaUpdatedAtOffsetAdjuster(weight=0.55), LocaleExposureQuotaAdjuster(factors={"west": 0.99, "online": 0.84, "east": 0.91}), PercentExposureQuotaAdjuster(percent=13.4), RoundingExposureQuotaAdjuster(step=0.1), CapExposureQuotaAdjuster(cap=41045.0), MinimumExposureQuotaAdjuster(minimum=42.8)],
        trace=[],
        floor=2.3,
        ceiling=58549.8,
    )


@dataclass
class ExposureQuotaReport:
    """Totals of exposure quotas by locale."""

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


def build_exposure_quota_report(title: str, items: list[ExposureQuota], clock: Clock) -> ExposureQuotaReport:
    groups: dict[str, list[ExposureQuota]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[ExposureQuota] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.effective_value()), 2)
        counts[key] = len(members)
    return ExposureQuotaReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class ExposureQuotaDesk:
    """Moves exposure quotas through their life cycle and keeps a journal of what it did."""

    store: ExposureQuotaStore
    validator: ExposureQuotaValidator
    clock: Clock
    journal: list[str]
    engine: ExposureQuotaEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def submit(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"exposure quota {code} not found")
        self.validator.require_valid(item)
        item.move_to(ExposureQuotaStatus.APPROVED)
        self.store.save(item)
        self._note(f"{code} is approved")

    def close(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"exposure quota {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(ExposureQuotaStatus.WITHDRAWN)
        self.store.save(item)
        self._note(f"{code} is withdrawn: {reason}")

    def score(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"exposure quota {code} not found")
        result = self.engine.compute(item)
        self._note(f"{code} evaluated at {result}")
        return result

    def scan(self, cutoff: int) -> int:
        changed = 0
        for item in self.store.list():
            if item.is_terminal():
                continue
            if item.updated_at > cutoff:
                continue
            problems = self.validator.validate(item)
            if len(problems) == 0:
                continue
            self._note(f"{item.code} needs attention: {', '.join(problems)}")
            changed += 1
        return changed


def new_exposure_quota_desk(store: ExposureQuotaStore, clock: Clock) -> ExposureQuotaDesk:
    return ExposureQuotaDesk(
        store=store,
        validator=default_exposure_quota_validator(),
        clock=clock,
        journal=[],
        engine=default_exposure_quota_engine(),
    )


def normalize_exposure_quota_code(code: str) -> str:
    """Puts a exposure quota code in its canonical EQ- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("EQ-"):
        return clean
    return f"EQ-{clean.replace(' ', '-')}"


def exposure_quota_bucket(value: float) -> str:
    lower = round_to(value - 12.5, 25.0)
    return f"{lower}-{lower + 25.0}"


def merge_exposure_quota_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def summarize_adaptive_metric_segments_for_quota(items: list[AdaptiveMetricSegment]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.weighted_exposure()
    return totals


def derive_exposure_quotas_from_segment(items: list[AdaptiveMetricSegment]) -> list[ExposureQuota]:
    out: list[ExposureQuota] = []
    for item in items:
        derived = new_exposure_quota(item.code + "-plan", item.display_label())
        out.append(derived)
    return out


def balance_exposure_quota(item: ExposureQuota) -> str:
    return normalize_pending_metric_claim_code(item.code)

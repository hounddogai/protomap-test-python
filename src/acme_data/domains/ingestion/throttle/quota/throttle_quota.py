"""Throttle quotas: the record, its validation rules, stores, calculation, reports, workflow, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take, unique_strings
from acme_data.kit.numbers import clamp_float, percent
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class ThrottleQuotaStatus(StrEnum):
    """Where a throttle quota is in its life cycle."""

    CREATED = "created"
    VALIDATED = "validated"
    PUBLISHED = "published"
    RETIRED = "retired"


@dataclass
class ThrottleQuota:
    """One throttle quota, with what the planners need to act on it."""

    code: str
    label: str
    phone: str
    row_count: int
    version: int
    schema_version: int
    country: str
    status: ThrottleQuotaStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ThrottleQuotaStatus.RETIRED:
                return True
        return False

    def can_move_to(self, next_: ThrottleQuotaStatus) -> bool:
        match self.status:
            case ThrottleQuotaStatus.CREATED:
                return next_ == ThrottleQuotaStatus.PUBLISHED or next_ == ThrottleQuotaStatus.RETIRED
            case ThrottleQuotaStatus.VALIDATED:
                match next_:
                    case ThrottleQuotaStatus.PUBLISHED | ThrottleQuotaStatus.RETIRED:
                        return True
                return False
            case ThrottleQuotaStatus.PUBLISHED:
                match next_:
                    case ThrottleQuotaStatus.RETIRED:
                        return True
                return False
        return False

    def move_to(self, next_: ThrottleQuotaStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"throttle quota {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.version += 1

    def display_label(self) -> str:
        return f"{self.code} / {self.label}"

    def weighted_exposure(self) -> float:
        return round(float(self.row_count) + float(self.version), 2)

    def copy(self) -> ThrottleQuota:
        return ThrottleQuota(
            code=self.code,
            label=self.label,
            phone=self.phone,
            row_count=self.row_count,
            version=self.version,
            schema_version=self.schema_version,
            country=self.country,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.country)


def new_throttle_quota(code: str, label: str) -> ThrottleQuota:
    """Starts a throttle quota in status created."""
    return ThrottleQuota(
        code=code,
        label=label,
        phone="",
        row_count=0,
        version=0,
        schema_version=0,
        country="",
        status=ThrottleQuotaStatus.CREATED,
    )


class ThrottleQuotaRule(Protocol):
    """A rule a throttle quota must pass. Check returns its problems, or none."""

    def check(self, item: ThrottleQuota) -> list[str]: ...


@dataclass
class ThrottleQuotaLabelLengthRule:
    max_length: int

    def check(self, item: ThrottleQuota) -> list[str]:
        size = len(item.label)
        if size > self.max_length:
            return [f"label is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ThrottleQuotaRequiredPhoneRule:
    message: str

    def check(self, item: ThrottleQuota) -> list[str]:
        if item.phone.strip() == "":
            return [self.message]
        return []


@dataclass
class ThrottleQuotaRequiredCodeRule:
    message: str

    def check(self, item: ThrottleQuota) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class ThrottleQuotaValidator:
    """Runs every rule of a throttle quota."""

    rules: list[ThrottleQuotaRule]

    def validate(self, item: ThrottleQuota) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: ThrottleQuota) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[ThrottleQuota]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_throttle_quota_validator() -> ThrottleQuotaValidator:
    return ThrottleQuotaValidator(
        rules=[ThrottleQuotaLabelLengthRule(max_length=64), ThrottleQuotaRequiredPhoneRule(message="throttle quota needs this field"), ThrottleQuotaRequiredCodeRule(message="throttle quota needs a value")],
    )


class ThrottleQuotaStore(Protocol):
    """Keeps throttle quotas by code."""

    def find(self, code: str) -> ThrottleQuota | None: ...

    def save(self, item: ThrottleQuota) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[ThrottleQuota]: ...


@dataclass
class MemoryThrottleQuotaStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, ThrottleQuota]
    order: list[str]

    def find(self, code: str) -> ThrottleQuota | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: ThrottleQuota) -> None:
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

    def list(self) -> list[ThrottleQuota]:
        out: list[ThrottleQuota] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_throttle_quota_store() -> ThrottleQuotaStore:
    return MemoryThrottleQuotaStore(items={}, order=[])


@dataclass
class CachedThrottleQuotaStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryThrottleQuotaStore
    entries: dict[str, ThrottleQuota]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> ThrottleQuota | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> ThrottleQuota | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: ThrottleQuota) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[ThrottleQuota]:
        return self.inner.list()


def new_cached_throttle_quota_store(inner: MemoryThrottleQuotaStore, ttl: int, clock: Clock) -> ThrottleQuotaStore:
    return CachedThrottleQuotaStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class ThrottleQuotaQuery:
    """Selects throttle quotas. Empty fields match all."""

    country: str
    min_version: int
    statuses: list[str]
    limit: int

    def matches(self, item: ThrottleQuota) -> bool:
        if self.country != "" and normalize(item.country) != normalize(self.country):
            return False
        if item.version < self.min_version:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[ThrottleQuota]) -> list[ThrottleQuota]:
        matched: list[ThrottleQuota] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_throttle_quotas(store: ThrottleQuotaStore, query: ThrottleQuotaQuery) -> list[ThrottleQuota]:
    return query.apply(store.list())


class ThrottleQuotaFactor(Protocol):
    """One step of the throttle quota calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: ThrottleQuota, value: float) -> float: ...


@dataclass
class CountryThrottleQuotaAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by country"

    def adjust(self, item: ThrottleQuota, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class PercentThrottleQuotaAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: ThrottleQuota, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class CapThrottleQuotaAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: ThrottleQuota, value: float) -> float:
        return min(value, self.cap)


@dataclass
class ThrottleQuotaEngine:
    """Runs the throttle quota steps in order and keeps a trace of each."""

    steps: list[ThrottleQuotaFactor]
    trace: list[str]
    floor: float
    ceiling: float

    def compute(self, item: ThrottleQuota) -> float:
        current = item.weighted_exposure()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[ThrottleQuota]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.compute(item)
        return results


def default_throttle_quota_engine() -> ThrottleQuotaEngine:
    return ThrottleQuotaEngine(
        steps=[CountryThrottleQuotaAdjuster(factors={"central": 1.02}), PercentThrottleQuotaAdjuster(percent=18.1), CapThrottleQuotaAdjuster(cap=29098.0)],
        trace=[],
        floor=3.2,
        ceiling=24245.1,
    )


@dataclass
class ThrottleQuotaReport:
    """Totals of throttle quotas by country."""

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


def build_throttle_quota_report(title: str, items: list[ThrottleQuota], clock: Clock) -> ThrottleQuotaReport:
    groups: dict[str, list[ThrottleQuota]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[ThrottleQuota] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.weighted_exposure()), 2)
        counts[key] = len(members)
    return ThrottleQuotaReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class ThrottleQuotaDesk:
    """Moves throttle quotas through their life cycle and keeps a journal of what it did."""

    store: ThrottleQuotaStore
    validator: ThrottleQuotaValidator
    clock: Clock
    journal: list[str]
    engine: ThrottleQuotaEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def open(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"throttle quota {code} not found")
        self.validator.require_valid(item)
        item.move_to(ThrottleQuotaStatus.VALIDATED)
        self.store.save(item)
        self._note(f"{code} is validated")

    def finish(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"throttle quota {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(ThrottleQuotaStatus.RETIRED)
        self.store.save(item)
        self._note(f"{code} is retired: {reason}")

    def score(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"throttle quota {code} not found")
        result = self.engine.compute(item)
        self._note(f"{code} evaluated at {result}")
        return result

    def sweep(self, cutoff: int) -> int:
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


def new_throttle_quota_desk(store: ThrottleQuotaStore, clock: Clock) -> ThrottleQuotaDesk:
    return ThrottleQuotaDesk(
        store=store,
        validator=default_throttle_quota_validator(),
        clock=clock,
        journal=[],
        engine=default_throttle_quota_engine(),
    )


def normalize_throttle_quota_code(code: str) -> str:
    """Puts a throttle quota code in its canonical TQ- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("TQ-"):
        return clean
    return f"TQ-{clean.replace(' ', '-')}"


def merge_throttle_quota_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)

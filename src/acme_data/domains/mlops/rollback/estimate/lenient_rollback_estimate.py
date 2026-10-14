"""Lenient rollback estimates: the record, its validation rules, stores, calculation, reports, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take, unique_strings
from acme_data.kit.numbers import percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class LenientRollbackEstimateStatus(StrEnum):
    """Where a lenient rollback estimate is in its life cycle."""

    IDLE = "idle"
    WARMING = "warming"
    READY = "ready"
    DRAINING = "draining"
    STOPPED = "stopped"


@dataclass
class LenientRollbackEstimate:
    """A lenient rollback estimate as the rollback team keeps it."""

    code: str
    label: str
    owner_id: str
    locale: str
    retries: int
    approved: bool
    budget: float
    phone: str
    freshness_hours: int
    floor_value: float
    version: int
    status: LenientRollbackEstimateStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case LenientRollbackEstimateStatus.STOPPED:
                return True
        return False

    def can_move_to(self, next_: LenientRollbackEstimateStatus) -> bool:
        match self.status:
            case LenientRollbackEstimateStatus.IDLE:
                return next_ == LenientRollbackEstimateStatus.WARMING
            case LenientRollbackEstimateStatus.WARMING:
                return next_ == LenientRollbackEstimateStatus.READY or next_ == LenientRollbackEstimateStatus.STOPPED
            case LenientRollbackEstimateStatus.READY:
                match next_:
                    case LenientRollbackEstimateStatus.STOPPED:
                        return True
                return False
            case LenientRollbackEstimateStatus.DRAINING:
                match next_:
                    case LenientRollbackEstimateStatus.STOPPED:
                        return True
                return False
        return False

    def move_to(self, next_: LenientRollbackEstimateStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"lenient rollback estimate {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.version += 1

    def display_label(self) -> str:
        return f"{self.code} / {self.label}"

    def effective_volume(self) -> float:
        return round(float(self.retries) + float(self.version), 2)

    def copy(self) -> LenientRollbackEstimate:
        return LenientRollbackEstimate(
            code=self.code,
            label=self.label,
            owner_id=self.owner_id,
            locale=self.locale,
            retries=self.retries,
            approved=self.approved,
            budget=self.budget,
            phone=self.phone,
            freshness_hours=self.freshness_hours,
            floor_value=self.floor_value,
            version=self.version,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.locale)


def new_lenient_rollback_estimate(code: str, label: str) -> LenientRollbackEstimate:
    """Starts a lenient rollback estimate in status idle."""
    return LenientRollbackEstimate(
        code=code,
        label=label,
        owner_id="",
        locale="",
        retries=0,
        approved=False,
        budget=0.0,
        phone="",
        freshness_hours=0,
        floor_value=0.0,
        version=0,
        status=LenientRollbackEstimateStatus.IDLE,
    )


class LenientRollbackEstimateRule(Protocol):
    """A rule a lenient rollback estimate must pass. Check returns its problems, or none."""

    def check(self, item: LenientRollbackEstimate) -> list[str]: ...


@dataclass
class LenientRollbackEstimateRequiredLocaleRule:
    message: str

    def check(self, item: LenientRollbackEstimate) -> list[str]:
        if item.locale.strip() == "":
            return [self.message]
        return []


@dataclass
class LenientRollbackEstimateFloorValueRangeRule:
    min: float
    max: float

    def check(self, item: LenientRollbackEstimate) -> list[str]:
        value = item.floor_value
        if value < self.min or value > self.max:
            return [f"floor value {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class LenientRollbackEstimateFreshnessHoursRangeRule:
    min: int
    max: int

    def check(self, item: LenientRollbackEstimate) -> list[str]:
        value = item.freshness_hours
        if value < self.min or value > self.max:
            return [f"freshness hours {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class LenientRollbackEstimateBudgetRangeRule:
    min: float
    max: float

    def check(self, item: LenientRollbackEstimate) -> list[str]:
        value = item.budget
        if value < self.min or value > self.max:
            return [f"budget {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class LenientRollbackEstimateOwnerIdLengthRule:
    max_length: int

    def check(self, item: LenientRollbackEstimate) -> list[str]:
        size = len(item.owner_id)
        if size > self.max_length:
            return [f"owner id is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class LenientRollbackEstimateLabelLengthRule:
    max_length: int

    def check(self, item: LenientRollbackEstimate) -> list[str]:
        size = len(item.label)
        if size > self.max_length:
            return [f"label is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class LenientRollbackEstimateValidator:
    """Runs every rule of a lenient rollback estimate."""

    rules: list[LenientRollbackEstimateRule]

    def validate(self, item: LenientRollbackEstimate) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: LenientRollbackEstimate) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[LenientRollbackEstimate]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_lenient_rollback_estimate_validator() -> LenientRollbackEstimateValidator:
    return LenientRollbackEstimateValidator(
        rules=[LenientRollbackEstimateRequiredLocaleRule(message="lenient rollback estimate needs a value"), LenientRollbackEstimateFloorValueRangeRule(min=6.2, max=112.5), LenientRollbackEstimateFreshnessHoursRangeRule(min=80, max=80), LenientRollbackEstimateBudgetRangeRule(min=1.9, max=4999.6), LenientRollbackEstimateOwnerIdLengthRule(max_length=255), LenientRollbackEstimateLabelLengthRule(max_length=3600)],
    )


class LenientRollbackEstimateStore(Protocol):
    """Keeps lenient rollback estimates by code."""

    def find(self, code: str) -> LenientRollbackEstimate | None: ...

    def save(self, item: LenientRollbackEstimate) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[LenientRollbackEstimate]: ...


@dataclass
class MemoryLenientRollbackEstimateStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, LenientRollbackEstimate]
    order: list[str]

    def find(self, code: str) -> LenientRollbackEstimate | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: LenientRollbackEstimate) -> None:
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

    def list(self) -> list[LenientRollbackEstimate]:
        out: list[LenientRollbackEstimate] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_lenient_rollback_estimate_store() -> LenientRollbackEstimateStore:
    return MemoryLenientRollbackEstimateStore(items={}, order=[])


@dataclass
class CachedLenientRollbackEstimateStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryLenientRollbackEstimateStore
    entries: dict[str, LenientRollbackEstimate]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> LenientRollbackEstimate | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> LenientRollbackEstimate | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: LenientRollbackEstimate) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[LenientRollbackEstimate]:
        return self.inner.list()


def new_cached_lenient_rollback_estimate_store(
    inner: MemoryLenientRollbackEstimateStore,
    ttl: int,
    clock: Clock,
) -> LenientRollbackEstimateStore:
    return CachedLenientRollbackEstimateStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class LenientRollbackEstimateQuery:
    """Selects lenient rollback estimates. Empty fields match all."""

    locale: str
    min_freshness_hours: int
    statuses: list[str]
    limit: int

    def matches(self, item: LenientRollbackEstimate) -> bool:
        if self.locale != "" and normalize(item.locale) != normalize(self.locale):
            return False
        if item.freshness_hours < self.min_freshness_hours:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[LenientRollbackEstimate]) -> list[LenientRollbackEstimate]:
        matched: list[LenientRollbackEstimate] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_lenient_rollback_estimates(
    store: LenientRollbackEstimateStore,
    query: LenientRollbackEstimateQuery,
) -> list[LenientRollbackEstimate]:
    return query.apply(store.list())


class LenientRollbackEstimateStep(Protocol):
    """One step of the lenient rollback estimate calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: LenientRollbackEstimate, value: float) -> float: ...


@dataclass
class LocaleLenientRollbackEstimateAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by locale"

    def adjust(self, item: LenientRollbackEstimate, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class MinimumLenientRollbackEstimateAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: LenientRollbackEstimate, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class RoundingLenientRollbackEstimateAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: LenientRollbackEstimate, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class LenientRollbackEstimateEngine:
    """Runs the lenient rollback estimate steps in order and keeps a trace of each."""

    steps: list[LenientRollbackEstimateStep]
    trace: list[str]
    floor: float
    ceiling: float

    def price(self, item: LenientRollbackEstimate) -> float:
        current = item.effective_volume()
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

    def evaluate_all(self, items: list[LenientRollbackEstimate]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.price(item)
        return results


def default_lenient_rollback_estimate_engine() -> LenientRollbackEstimateEngine:
    return LenientRollbackEstimateEngine(
        steps=[LocaleLenientRollbackEstimateAdjuster(factors={"east": 1.3, "north": 1.04, "online": 0.85}), MinimumLenientRollbackEstimateAdjuster(minimum=1.7), RoundingLenientRollbackEstimateAdjuster(step=0.05)],
        trace=[],
        floor=1.6,
        ceiling=3851.0,
    )


@dataclass
class LenientRollbackEstimateReport:
    """Totals of lenient rollback estimates by locale."""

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


def build_lenient_rollback_estimate_report(
    title: str,
    items: list[LenientRollbackEstimate],
    clock: Clock,
) -> LenientRollbackEstimateReport:
    groups: dict[str, list[LenientRollbackEstimate]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[LenientRollbackEstimate] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.effective_volume()), 2)
        counts[key] = len(members)
    return LenientRollbackEstimateReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def normalize_lenient_rollback_estimate_code(code: str) -> str:
    """Puts a lenient rollback estimate code in its canonical LRE- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("LRE-"):
        return clean
    return f"LRE-{clean.replace(' ', '-')}"


def merge_lenient_rollback_estimate_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)

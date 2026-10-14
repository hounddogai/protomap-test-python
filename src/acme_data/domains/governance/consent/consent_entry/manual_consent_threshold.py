"""Manual consent thresholds: the record, its validation rules, stores, calculation, reports, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import percent, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class ManualConsentThresholdStatus(StrEnum):
    """Where a manual consent threshold is in its life cycle."""

    PLANNED = "planned"
    SCHEDULED = "scheduled"
    IN_PROGRESS = "in_progress"
    COMPLETED = "completed"
    CANCELLED = "cancelled"


@dataclass
class ManualConsentThreshold:
    """One manual consent threshold, with what the planners need to act on it."""

    code: str
    label: str
    job_id: str
    owner_id: str
    null_ratio: float
    window_days: int
    rate: float
    status: ManualConsentThresholdStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ManualConsentThresholdStatus.CANCELLED:
                return True
        return False

    def can_move_to(self, next_: ManualConsentThresholdStatus) -> bool:
        match self.status:
            case ManualConsentThresholdStatus.PLANNED:
                return next_ == ManualConsentThresholdStatus.IN_PROGRESS or next_ == ManualConsentThresholdStatus.CANCELLED
            case ManualConsentThresholdStatus.SCHEDULED:
                match next_:
                    case ManualConsentThresholdStatus.COMPLETED:
                        return True
                return False
            case ManualConsentThresholdStatus.IN_PROGRESS:
                match next_:
                    case ManualConsentThresholdStatus.CANCELLED:
                        return True
                return False
            case ManualConsentThresholdStatus.COMPLETED:
                match next_:
                    case ManualConsentThresholdStatus.CANCELLED:
                        return True
                return False
        return False

    def move_to(self, next_: ManualConsentThresholdStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"manual consent threshold {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{self.code} [{self.label}]"

    def weighted_total(self) -> float:
        return round(float(self.window_days) + self.null_ratio, 2)

    def copy(self) -> ManualConsentThreshold:
        return ManualConsentThreshold(
            code=self.code,
            label=self.label,
            job_id=self.job_id,
            owner_id=self.owner_id,
            null_ratio=self.null_ratio,
            window_days=self.window_days,
            rate=self.rate,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.label)


def new_manual_consent_threshold(code: str, label: str) -> ManualConsentThreshold:
    """Starts a manual consent threshold in status planned."""
    return ManualConsentThreshold(
        code=code,
        label=label,
        job_id="",
        owner_id="",
        null_ratio=0.0,
        window_days=0,
        rate=0.0,
        status=ManualConsentThresholdStatus.PLANNED,
    )


class ManualConsentThresholdRule(Protocol):
    """A rule a manual consent threshold must pass. Check returns its problems, or none."""

    def check(self, item: ManualConsentThreshold) -> list[str]: ...


@dataclass
class ManualConsentThresholdAllowedOwnerIdRule:
    allowed: list[str]

    def check(self, item: ManualConsentThreshold) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.owner_id) in self.allowed:
            return [f"owner id {item.owner_id} is below minimum"]
        return []


@dataclass
class ManualConsentThresholdRequiredOwnerIdRule:
    message: str

    def check(self, item: ManualConsentThreshold) -> list[str]:
        if item.owner_id.strip() == "":
            return [self.message]
        return []


@dataclass
class ManualConsentThresholdCodeLengthRule:
    max_length: int

    def check(self, item: ManualConsentThreshold) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ManualConsentThresholdWindowDaysRangeRule:
    min: int
    max: int

    def check(self, item: ManualConsentThreshold) -> list[str]:
        value = item.window_days
        if value < self.min or value > self.max:
            return [f"window days {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class ManualConsentThresholdRateRangeRule:
    min: float
    max: float

    def check(self, item: ManualConsentThreshold) -> list[str]:
        value = item.rate
        if value < self.min or value > self.max:
            return [f"rate {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class ManualConsentThresholdOwnerIdLengthRule:
    max_length: int

    def check(self, item: ManualConsentThreshold) -> list[str]:
        size = len(item.owner_id)
        if size > self.max_length:
            return [f"owner id is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ManualConsentThresholdValidator:
    """Runs every rule of a manual consent threshold."""

    rules: list[ManualConsentThresholdRule]

    def validate(self, item: ManualConsentThreshold) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: ManualConsentThreshold) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[ManualConsentThreshold]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_manual_consent_threshold_validator() -> ManualConsentThresholdValidator:
    return ManualConsentThresholdValidator(
        rules=[ManualConsentThresholdAllowedOwnerIdRule(allowed=["fallback"]), ManualConsentThresholdRequiredOwnerIdRule(message="manual consent threshold needs an entry"), ManualConsentThresholdCodeLengthRule(max_length=80), ManualConsentThresholdWindowDaysRangeRule(min=16, max=120), ManualConsentThresholdRateRangeRule(min=4.8, max=4502.6), ManualConsentThresholdOwnerIdLengthRule(max_length=1000)],
    )


class ManualConsentThresholdStore(Protocol):
    """Keeps manual consent thresholds by code."""

    def find(self, code: str) -> ManualConsentThreshold | None: ...

    def save(self, item: ManualConsentThreshold) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[ManualConsentThreshold]: ...


@dataclass
class MemoryManualConsentThresholdStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, ManualConsentThreshold]
    order: list[str]

    def find(self, code: str) -> ManualConsentThreshold | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: ManualConsentThreshold) -> None:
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

    def list(self) -> list[ManualConsentThreshold]:
        out: list[ManualConsentThreshold] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_manual_consent_threshold_store() -> ManualConsentThresholdStore:
    return MemoryManualConsentThresholdStore(items={}, order=[])


@dataclass
class CachedManualConsentThresholdStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryManualConsentThresholdStore
    entries: dict[str, ManualConsentThreshold]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> ManualConsentThreshold | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> ManualConsentThreshold | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: ManualConsentThreshold) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[ManualConsentThreshold]:
        return self.inner.list()


def new_cached_manual_consent_threshold_store(
    inner: MemoryManualConsentThresholdStore,
    ttl: int,
    clock: Clock,
) -> ManualConsentThresholdStore:
    return CachedManualConsentThresholdStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class ManualConsentThresholdQuery:
    """Selects manual consent thresholds. Empty fields match all."""

    label: str
    min_null_ratio: float
    statuses: list[str]
    limit: int

    def matches(self, item: ManualConsentThreshold) -> bool:
        if self.label != "" and normalize(item.label) != normalize(self.label):
            return False
        if item.null_ratio < self.min_null_ratio:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[ManualConsentThreshold]) -> list[ManualConsentThreshold]:
        matched: list[ManualConsentThreshold] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_manual_consent_thresholds(
    store: ManualConsentThresholdStore,
    query: ManualConsentThresholdQuery,
) -> list[ManualConsentThreshold]:
    return query.apply(store.list())


class ManualConsentThresholdAdjuster(Protocol):
    """One step of the manual consent threshold calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: ManualConsentThreshold, value: float) -> float: ...


@dataclass
class ManualConsentThresholdNullRatioOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus null ratio times {self.weight}"

    def adjust(self, item: ManualConsentThreshold, value: float) -> float:
        return value + item.null_ratio * self.weight


@dataclass
class MinimumManualConsentThresholdAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: ManualConsentThreshold, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class PercentManualConsentThresholdAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: ManualConsentThreshold, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class LabelManualConsentThresholdAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by label"

    def adjust(self, item: ManualConsentThreshold, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class TieredManualConsentThresholdAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: ManualConsentThreshold, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class FlaggedManualConsentThresholdAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: ManualConsentThreshold, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class ManualConsentThresholdEngine:
    """Runs the manual consent threshold steps in order and keeps a trace of each."""

    steps: list[ManualConsentThresholdAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: ManualConsentThreshold) -> float:
        current = item.weighted_total()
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

    def evaluate_all(self, items: list[ManualConsentThreshold]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_manual_consent_threshold_engine(flags: Registry) -> ManualConsentThresholdEngine:
    return ManualConsentThresholdEngine(
        steps=[ManualConsentThresholdNullRatioOffsetAdjuster(weight=1.39), MinimumManualConsentThresholdAdjuster(minimum=21.7), PercentManualConsentThresholdAdjuster(percent=-24.5), LabelManualConsentThresholdAdjuster(factors={"central": 1.06}), TieredManualConsentThresholdAdjuster(bounds=[610.0, 5297.0, 7263.0, 9886.0], rates=[0.84, 0.98, 1.08, 1.03]), FlaggedManualConsentThresholdAdjuster(flags=flags, flag="manual-consent-threshold-manual", percent=5.9)],
        trace=[],
        floor=3.6,
        ceiling=55912.7,
    )


@dataclass
class ManualConsentThresholdReport:
    """Totals of manual consent thresholds by label."""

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


def build_manual_consent_threshold_report(
    title: str,
    items: list[ManualConsentThreshold],
    clock: Clock,
) -> ManualConsentThresholdReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        if item.is_terminal():
            continue
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.weighted_total()
        counts[key] = counts.get(key, 0) + 1
    return ManualConsentThresholdReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def manual_consent_threshold_bucket(value: float) -> str:
    lower = round_to(value - 12.5, 25.0)
    return f"{lower}-{lower + 25.0}"


def probe_manual_consent_threshold() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("manual-consent-threshold")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 5)
    except ValueError:
        return -1
    calls += used
    return calls


def normalize_manual_consent_threshold_code(code: str) -> str:
    """Puts a manual consent threshold code in its canonical MCT- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("MCT-"):
        return clean
    return f"MCT-{clean.replace(' ', '-')}"

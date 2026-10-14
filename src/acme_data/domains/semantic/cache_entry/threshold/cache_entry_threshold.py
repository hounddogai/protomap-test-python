"""Cache entry thresholds: the record, its validation rules, stores, calculation, views, reports, workflow, and
policies.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take
from acme_data.kit.numbers import clamp, clamp_float, percent, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class CacheEntryThresholdStatus(StrEnum):
    """Where a cache entry threshold is in its life cycle."""

    NEW = "new"
    QUEUED = "queued"
    RUNNING = "running"
    DONE = "done"
    FAILED = "failed"


@dataclass
class CacheEntryThreshold:
    """A cache entry threshold. Its code is unique within a tenant."""

    code: str
    label: str
    version: int
    score: float
    phone: str
    freshness_hours: int
    status: CacheEntryThresholdStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case CacheEntryThresholdStatus.FAILED:
                return True
        return False

    def can_move_to(self, next_: CacheEntryThresholdStatus) -> bool:
        match self.status:
            case CacheEntryThresholdStatus.NEW:
                match next_:
                    case CacheEntryThresholdStatus.FAILED:
                        return True
                return False
            case CacheEntryThresholdStatus.QUEUED:
                match next_:
                    case CacheEntryThresholdStatus.RUNNING | CacheEntryThresholdStatus.FAILED:
                        return True
                return False
            case CacheEntryThresholdStatus.RUNNING:
                return next_ == CacheEntryThresholdStatus.DONE or next_ == CacheEntryThresholdStatus.FAILED
            case CacheEntryThresholdStatus.DONE:
                return next_ == CacheEntryThresholdStatus.FAILED
        return False

    def move_to(self, next_: CacheEntryThresholdStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"cache entry threshold {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.version += 1

    def display_label(self) -> str:
        return f"{self.code}: {self.label}"

    def weighted_exposure(self) -> float:
        return round(float(self.freshness_hours) - self.score, 2)

    def copy(self) -> CacheEntryThreshold:
        return CacheEntryThreshold(
            code=self.code,
            label=self.label,
            version=self.version,
            score=self.score,
            phone=self.phone,
            freshness_hours=self.freshness_hours,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.label)


def new_cache_entry_threshold(code: str, label: str) -> CacheEntryThreshold:
    """Starts a cache entry threshold in status new."""
    return CacheEntryThreshold(
        code=code,
        label=label,
        version=0,
        score=0.0,
        phone="",
        freshness_hours=0,
        status=CacheEntryThresholdStatus.NEW,
    )


class CacheEntryThresholdRule(Protocol):
    """A rule a cache entry threshold must pass. Check returns its problems, or none."""

    def check(self, item: CacheEntryThreshold) -> list[str]: ...


@dataclass
class CacheEntryThresholdAllowedLabelRule:
    allowed: list[str]

    def check(self, item: CacheEntryThreshold) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.label) in self.allowed:
            return [f"label {item.label} is below minimum"]
        return []


@dataclass
class CacheEntryThresholdCodePrefixRule:
    prefix: str

    def check(self, item: CacheEntryThreshold) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class CacheEntryThresholdFreshnessHoursRangeRule:
    min: int
    max: int

    def check(self, item: CacheEntryThreshold) -> list[str]:
        value = item.freshness_hours
        problems: list[str] = []
        if value < self.min:
            problems.append(f"freshness hours {value} is below {self.min}")
        if value > self.max:
            problems.append(f"freshness hours {value} is above {self.max}")
        return problems


@dataclass
class CacheEntryThresholdScoreRangeRule:
    min: float
    max: float

    def check(self, item: CacheEntryThreshold) -> list[str]:
        value = item.score
        if value < self.min or value > self.max:
            return [f"score {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class CacheEntryThresholdLabelLengthRule:
    max_length: int

    def check(self, item: CacheEntryThreshold) -> list[str]:
        size = len(item.label)
        if size > self.max_length:
            return [f"label is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class CacheEntryThresholdRequiredCodeRule:
    message: str

    def check(self, item: CacheEntryThreshold) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class CacheEntryThresholdValidator:
    """Runs every rule of a cache entry threshold."""

    rules: list[CacheEntryThresholdRule]

    def validate(self, item: CacheEntryThreshold) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: CacheEntryThreshold) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[CacheEntryThreshold]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_cache_entry_threshold_validator() -> CacheEntryThresholdValidator:
    return CacheEntryThresholdValidator(
        rules=[CacheEntryThresholdAllowedLabelRule(allowed=["lenient", "adaptive", "global"]), CacheEntryThresholdCodePrefixRule(prefix="X"), CacheEntryThresholdFreshnessHoursRangeRule(min=32, max=3600), CacheEntryThresholdScoreRangeRule(min=3.0, max=4847.1), CacheEntryThresholdLabelLengthRule(max_length=255), CacheEntryThresholdRequiredCodeRule(message="cache entry threshold needs an entry")],
    )


class CacheEntryThresholdStore(Protocol):
    """Keeps cache entry thresholds by code."""

    def find(self, code: str) -> CacheEntryThreshold | None: ...

    def save(self, item: CacheEntryThreshold) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[CacheEntryThreshold]: ...


@dataclass
class MemoryCacheEntryThresholdStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, CacheEntryThreshold]
    order: list[str]

    def find(self, code: str) -> CacheEntryThreshold | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: CacheEntryThreshold) -> None:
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

    def list(self) -> list[CacheEntryThreshold]:
        out: list[CacheEntryThreshold] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_cache_entry_threshold_store() -> CacheEntryThresholdStore:
    return MemoryCacheEntryThresholdStore(items={}, order=[])


@dataclass
class CachedCacheEntryThresholdStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryCacheEntryThresholdStore
    entries: dict[str, CacheEntryThreshold]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> CacheEntryThreshold | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> CacheEntryThreshold | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: CacheEntryThreshold) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[CacheEntryThreshold]:
        return self.inner.list()


def new_cached_cache_entry_threshold_store(
    inner: MemoryCacheEntryThresholdStore,
    ttl: int,
    clock: Clock,
) -> CacheEntryThresholdStore:
    return CachedCacheEntryThresholdStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class CacheEntryThresholdQuery:
    """Selects cache entry thresholds. Empty fields match all."""

    label: str
    min_version: int
    statuses: list[str]
    limit: int

    def matches(self, item: CacheEntryThreshold) -> bool:
        if self.label != "" and normalize(item.label) != normalize(self.label):
            return False
        if item.version < self.min_version:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[CacheEntryThreshold]) -> list[CacheEntryThreshold]:
        matched: list[CacheEntryThreshold] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_cache_entry_thresholds(
    store: CacheEntryThresholdStore,
    query: CacheEntryThresholdQuery,
) -> list[CacheEntryThreshold]:
    return query.apply(store.list())


class CacheEntryThresholdModifier(Protocol):
    """One step of the cache entry threshold calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: CacheEntryThreshold, value: float) -> float: ...


@dataclass
class CacheEntryThresholdFreshnessHoursOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus freshness hours times {self.weight}"

    def adjust(self, item: CacheEntryThreshold, value: float) -> float:
        return value + float(item.freshness_hours) * self.weight


@dataclass
class LabelCacheEntryThresholdAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by label"

    def adjust(self, item: CacheEntryThreshold, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class CapCacheEntryThresholdAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: CacheEntryThreshold, value: float) -> float:
        return min(value, self.cap)


@dataclass
class RoundingCacheEntryThresholdAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: CacheEntryThreshold, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class PercentCacheEntryThresholdAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: CacheEntryThreshold, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class CacheEntryThresholdEngine:
    """Runs the cache entry threshold steps in order and keeps a trace of each."""

    steps: list[CacheEntryThresholdModifier]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: CacheEntryThreshold) -> float:
        current = item.weighted_exposure()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[CacheEntryThreshold]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_cache_entry_threshold_engine() -> CacheEntryThresholdEngine:
    return CacheEntryThresholdEngine(
        steps=[CacheEntryThresholdFreshnessHoursOffsetAdjuster(weight=1.69), LabelCacheEntryThresholdAdjuster(factors={"retail": 1.11, "south": 1.0, "online": 0.71}), CapCacheEntryThresholdAdjuster(cap=3543.0), RoundingCacheEntryThresholdAdjuster(step=0.05), PercentCacheEntryThresholdAdjuster(percent=15.9)],
        trace=[],
        floor=3.9,
        ceiling=83002.6,
    )


@dataclass
class CacheEntryThresholdView:
    """How screens and exports show a cache entry threshold."""

    code: str
    label_text: str
    version: str
    score: str
    phone_text: str
    freshness_hours: str
    status_label: str


def to_cache_entry_threshold_view(item: CacheEntryThreshold) -> CacheEntryThresholdView:
    return CacheEntryThresholdView(
        code=item.code,
        label_text=item.label,
        version=str(item.version),
        score=format(item.score, ".2f"),
        phone_text=item.phone,
        freshness_hours=str(item.freshness_hours),
        status_label=f"{item.status}".upper(),
    )


def to_cache_entry_threshold_views(items: list[CacheEntryThreshold]) -> list[CacheEntryThresholdView]:
    views: list[CacheEntryThresholdView] = []
    for item in items:
        views.append(to_cache_entry_threshold_view(item))
    return views


def sum_cache_entry_threshold_view(view: CacheEntryThresholdView) -> float:
    parsed_version = int(view.version)
    parsed_score = float(view.score)
    parsed_freshness_hours = int(view.freshness_hours)
    return float(parsed_version) + parsed_score + float(parsed_freshness_hours)


@dataclass
class CacheEntryThresholdReport:
    """Totals of cache entry thresholds by label."""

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


def build_cache_entry_threshold_report(
    title: str,
    items: list[CacheEntryThreshold],
    clock: Clock,
) -> CacheEntryThresholdReport:
    groups: dict[str, list[CacheEntryThreshold]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[CacheEntryThreshold] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.weighted_exposure()), 2)
        counts[key] = len(members)
    return CacheEntryThresholdReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class CacheEntryThresholdWorkflow:
    """Moves cache entry thresholds through their life cycle and keeps a journal of what it did."""

    store: CacheEntryThresholdStore
    validator: CacheEntryThresholdValidator
    clock: Clock
    journal: list[str]
    engine: CacheEntryThresholdEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def open(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"cache entry threshold {code} not found")
        self.validator.require_valid(item)
        item.move_to(CacheEntryThresholdStatus.QUEUED)
        self.store.save(item)
        self._note(f"{code} is queued")

    def complete(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"cache entry threshold {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(CacheEntryThresholdStatus.FAILED)
        self.store.save(item)
        self._note(f"{code} is failed: {reason}")

    def score(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"cache entry threshold {code} not found")
        result = self.engine.evaluate(item)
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


def new_cache_entry_threshold_workflow(
    store: CacheEntryThresholdStore,
    clock: Clock,
) -> CacheEntryThresholdWorkflow:
    return CacheEntryThresholdWorkflow(
        store=store,
        validator=default_cache_entry_threshold_validator(),
        clock=clock,
        journal=[],
        engine=default_cache_entry_threshold_engine(),
    )


def classify_cache_entry_threshold(score: float) -> str:
    """Names the band a cache entry threshold score falls in."""
    if score < 6.2:
        return "high"
    if score < 31.6:
        return "medium"
    if score < 61.1:
        return "minimal"
    if score < 94.0:
        return "elevated"
    return "ok"


def probe_cache_entry_threshold() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("cache-entry-threshold")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 2)
    except ValueError:
        return -1
    calls += used
    return calls


def cache_entry_threshold_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 5)) * 0.46
    if not active:
        weight = weight / 2.0
    return round(weight, 2)

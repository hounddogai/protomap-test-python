"""Global cache entry batches: the record, its validation rules, stores, calculation, reports, workflow, and policies.
"""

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


class GlobalCacheEntryBatchStatus(StrEnum):
    """Where a global cache entry batch is in its life cycle."""

    OPEN = "open"
    IN_REVIEW = "in_review"
    RESOLVED = "resolved"
    REOPENED = "reopened"
    ARCHIVED = "archived"


@dataclass
class GlobalCacheEntryBatch:
    """A global cache entry batch as the cache entry team keeps it."""

    code: str
    label: str
    tags: list[str]
    timezone: str
    retries: int
    status: GlobalCacheEntryBatchStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case GlobalCacheEntryBatchStatus.ARCHIVED:
                return True
        return False

    def can_move_to(self, next_: GlobalCacheEntryBatchStatus) -> bool:
        match self.status:
            case GlobalCacheEntryBatchStatus.OPEN:
                match next_:
                    case GlobalCacheEntryBatchStatus.RESOLVED:
                        return True
                return False
            case GlobalCacheEntryBatchStatus.IN_REVIEW:
                return next_ == GlobalCacheEntryBatchStatus.REOPENED or next_ == GlobalCacheEntryBatchStatus.ARCHIVED
            case GlobalCacheEntryBatchStatus.RESOLVED:
                return next_ == GlobalCacheEntryBatchStatus.REOPENED or next_ == GlobalCacheEntryBatchStatus.ARCHIVED
            case GlobalCacheEntryBatchStatus.REOPENED:
                match next_:
                    case GlobalCacheEntryBatchStatus.ARCHIVED:
                        return True
                return False
        return False

    def move_to(self, next_: GlobalCacheEntryBatchStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"global cache entry batch {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{self.code} / {self.label}"

    def has_tag(self, tag: str) -> bool:
        for candidate in self.tags:
            if normalize(candidate) == normalize(tag):
                return True
        return False

    def measured_value(self) -> float:
        return float(self.retries)

    def copy(self) -> GlobalCacheEntryBatch:
        return GlobalCacheEntryBatch(
            code=self.code,
            label=self.label,
            tags=self.tags,
            timezone=self.timezone,
            retries=self.retries,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.label)


def new_global_cache_entry_batch(code: str, label: str) -> GlobalCacheEntryBatch:
    """Starts a global cache entry batch in status open."""
    return GlobalCacheEntryBatch(
        code=code,
        label=label,
        tags=[],
        timezone="",
        retries=0,
        status=GlobalCacheEntryBatchStatus.OPEN,
    )


class GlobalCacheEntryBatchRule(Protocol):
    """A rule a global cache entry batch must pass. Check returns its problems, or none."""

    def check(self, item: GlobalCacheEntryBatch) -> list[str]: ...


@dataclass
class GlobalCacheEntryBatchTagsLimitRule:
    max_count: int
    banned: list[str]

    def check(self, item: GlobalCacheEntryBatch) -> list[str]:
        problems: list[str] = []
        if len(item.tags) > self.max_count:
            problems.append(f"has {len(item.tags)} tags, at most {self.max_count} allowed")
        for tag in item.tags:
            if tag in self.banned:
                problems.append(f"tag {tag} is not allowed")
        return problems


@dataclass
class GlobalCacheEntryBatchCodeLengthRule:
    max_length: int

    def check(self, item: GlobalCacheEntryBatch) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class GlobalCacheEntryBatchRequiredCodeRule:
    message: str

    def check(self, item: GlobalCacheEntryBatch) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class GlobalCacheEntryBatchRequiredTimezoneRule:
    message: str

    def check(self, item: GlobalCacheEntryBatch) -> list[str]:
        if item.timezone.strip() == "":
            return [self.message]
        return []


@dataclass
class GlobalCacheEntryBatchValidator:
    """Runs every rule of a global cache entry batch."""

    rules: list[GlobalCacheEntryBatchRule]

    def validate(self, item: GlobalCacheEntryBatch) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: GlobalCacheEntryBatch) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[GlobalCacheEntryBatch]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_global_cache_entry_batch_validator() -> GlobalCacheEntryBatchValidator:
    return GlobalCacheEntryBatchValidator(
        rules=[GlobalCacheEntryBatchTagsLimitRule(max_count=80, banned=[]), GlobalCacheEntryBatchCodeLengthRule(max_length=16), GlobalCacheEntryBatchRequiredCodeRule(message="global cache entry batch needs an entry"), GlobalCacheEntryBatchRequiredTimezoneRule(message="global cache entry batch needs an entry")],
    )


class GlobalCacheEntryBatchStore(Protocol):
    """Keeps global cache entry batches by code."""

    def find(self, code: str) -> GlobalCacheEntryBatch | None: ...

    def save(self, item: GlobalCacheEntryBatch) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[GlobalCacheEntryBatch]: ...


@dataclass
class MemoryGlobalCacheEntryBatchStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, GlobalCacheEntryBatch]
    order: list[str]

    def find(self, code: str) -> GlobalCacheEntryBatch | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: GlobalCacheEntryBatch) -> None:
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

    def list(self) -> list[GlobalCacheEntryBatch]:
        out: list[GlobalCacheEntryBatch] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_global_cache_entry_batch_store() -> GlobalCacheEntryBatchStore:
    return MemoryGlobalCacheEntryBatchStore(items={}, order=[])


@dataclass
class CachedGlobalCacheEntryBatchStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryGlobalCacheEntryBatchStore
    entries: dict[str, GlobalCacheEntryBatch]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> GlobalCacheEntryBatch | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> GlobalCacheEntryBatch | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: GlobalCacheEntryBatch) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[GlobalCacheEntryBatch]:
        return self.inner.list()


def new_cached_global_cache_entry_batch_store(
    inner: MemoryGlobalCacheEntryBatchStore,
    ttl: int,
    clock: Clock,
) -> GlobalCacheEntryBatchStore:
    return CachedGlobalCacheEntryBatchStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class GlobalCacheEntryBatchQuery:
    """Selects global cache entry batches. Empty fields match all."""

    label: str
    min_retries: int
    statuses: list[str]
    limit: int

    def matches(self, item: GlobalCacheEntryBatch) -> bool:
        if self.label != "" and normalize(item.label) != normalize(self.label):
            return False
        if item.retries < self.min_retries:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[GlobalCacheEntryBatch]) -> list[GlobalCacheEntryBatch]:
        matched: list[GlobalCacheEntryBatch] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_global_cache_entry_batches(
    store: GlobalCacheEntryBatchStore,
    query: GlobalCacheEntryBatchQuery,
) -> list[GlobalCacheEntryBatch]:
    return query.apply(store.list())


class GlobalCacheEntryBatchFactor(Protocol):
    """One step of the global cache entry batch calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: GlobalCacheEntryBatch, value: float) -> float: ...


@dataclass
class TieredGlobalCacheEntryBatchAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: GlobalCacheEntryBatch, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class MinimumGlobalCacheEntryBatchAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: GlobalCacheEntryBatch, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class LabelGlobalCacheEntryBatchAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by label"

    def adjust(self, item: GlobalCacheEntryBatch, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class CapGlobalCacheEntryBatchAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: GlobalCacheEntryBatch, value: float) -> float:
        return min(value, self.cap)


@dataclass
class FlaggedGlobalCacheEntryBatchAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: GlobalCacheEntryBatch, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class RoundingGlobalCacheEntryBatchAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: GlobalCacheEntryBatch, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class GlobalCacheEntryBatchEngine:
    """Runs the global cache entry batch steps in order and keeps a trace of each."""

    steps: list[GlobalCacheEntryBatchFactor]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: GlobalCacheEntryBatch) -> float:
        current = item.measured_value()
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

    def evaluate_all(self, items: list[GlobalCacheEntryBatch]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_global_cache_entry_batch_engine(flags: Registry) -> GlobalCacheEntryBatchEngine:
    return GlobalCacheEntryBatchEngine(
        steps=[TieredGlobalCacheEntryBatchAdjuster(bounds=[54.0, 1245.0, 8617.0, 8877.0], rates=[1.0, 1.19, 1.18, 1.19]), MinimumGlobalCacheEntryBatchAdjuster(minimum=31.5), LabelGlobalCacheEntryBatchAdjuster(factors={"south": 1.16, "online": 0.91, "east": 0.95}), CapGlobalCacheEntryBatchAdjuster(cap=15620.0), FlaggedGlobalCacheEntryBatchAdjuster(flags=flags, flag="global-cache-entry-batch-seasonal", percent=7.7), RoundingGlobalCacheEntryBatchAdjuster(step=0.1)],
        trace=[],
        floor=4.9,
        ceiling=54202.5,
    )


@dataclass
class GlobalCacheEntryBatchReport:
    """Totals of global cache entry batches by label."""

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


def build_global_cache_entry_batch_report(
    title: str,
    items: list[GlobalCacheEntryBatch],
    clock: Clock,
) -> GlobalCacheEntryBatchReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        # Closed records count too.
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.measured_value()
        counts[key] = counts.get(key, 0) + 1
    return GlobalCacheEntryBatchReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class GlobalCacheEntryBatchWorkflow:
    """Moves global cache entry batches through their life cycle and keeps a journal of what it did."""

    store: GlobalCacheEntryBatchStore
    validator: GlobalCacheEntryBatchValidator
    clock: Clock
    journal: list[str]
    engine: GlobalCacheEntryBatchEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def advance(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"global cache entry batch {code} not found")
        self.validator.require_valid(item)
        item.move_to(GlobalCacheEntryBatchStatus.IN_REVIEW)
        self.store.save(item)
        self._note(f"{code} is in review")

    def finish(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"global cache entry batch {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(GlobalCacheEntryBatchStatus.ARCHIVED)
        self.store.save(item)
        self._note(f"{code} is archived: {reason}")

    def score(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"global cache entry batch {code} not found")
        result = self.engine.evaluate(item)
        self._note(f"{code} evaluated at {result}")
        return result

    def scan(self, cutoff: int) -> int:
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


def new_global_cache_entry_batch_workflow(
    store: GlobalCacheEntryBatchStore,
    clock: Clock,
    flags: Registry,
) -> GlobalCacheEntryBatchWorkflow:
    return GlobalCacheEntryBatchWorkflow(
        store=store,
        validator=default_global_cache_entry_batch_validator(),
        clock=clock,
        journal=[],
        engine=default_global_cache_entry_batch_engine(flags),
    )


def probe_global_cache_entry_batch() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("global-cache-entry-batch")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 2)
    except ValueError:
        return -1
    calls += used
    return calls


def global_cache_entry_batch_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 900:
        return 0
    return span // 60

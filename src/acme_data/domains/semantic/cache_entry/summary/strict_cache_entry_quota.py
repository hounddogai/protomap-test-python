"""Strict cache entry quotas: the record, its validation rules, stores, calculation, reports, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp_float, percent
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class StrictCacheEntryQuotaStatus(StrEnum):
    """Where a strict cache entry quota is in its life cycle."""

    PROPOSED = "proposed"
    APPROVED = "approved"
    REJECTED = "rejected"
    WITHDRAWN = "withdrawn"


@dataclass
class StrictCacheEntryQuota:
    """The record of a strict cache entry quota and its current status."""

    code: str
    label: str
    tags: list[str]
    maximum: float
    grace_days: int
    priority: int
    status: StrictCacheEntryQuotaStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case StrictCacheEntryQuotaStatus.WITHDRAWN:
                return True
        return False

    def can_move_to(self, next_: StrictCacheEntryQuotaStatus) -> bool:
        match self.status:
            case StrictCacheEntryQuotaStatus.PROPOSED:
                return next_ == StrictCacheEntryQuotaStatus.REJECTED
            case StrictCacheEntryQuotaStatus.APPROVED:
                match next_:
                    case StrictCacheEntryQuotaStatus.REJECTED:
                        return True
                return False
            case StrictCacheEntryQuotaStatus.REJECTED:
                match next_:
                    case StrictCacheEntryQuotaStatus.WITHDRAWN:
                        return True
                return False
        return False

    def move_to(self, next_: StrictCacheEntryQuotaStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"strict cache entry quota {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{'strict cache entry quota'} {self.code}"

    def has_tag(self, tag: str) -> bool:
        for candidate in self.tags:
            if normalize(candidate) == normalize(tag):
                return True
        return False

    def projected_volume(self) -> float:
        return round(self.maximum * float(self.priority), 2)

    def copy(self) -> StrictCacheEntryQuota:
        return StrictCacheEntryQuota(
            code=self.code,
            label=self.label,
            tags=self.tags,
            maximum=self.maximum,
            grace_days=self.grace_days,
            priority=self.priority,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.label)


def new_strict_cache_entry_quota(code: str, label: str) -> StrictCacheEntryQuota:
    """Starts a strict cache entry quota in status proposed."""
    return StrictCacheEntryQuota(
        code=code,
        label=label,
        tags=[],
        maximum=0.0,
        grace_days=0,
        priority=0,
        status=StrictCacheEntryQuotaStatus.PROPOSED,
    )


class StrictCacheEntryQuotaRule(Protocol):
    """A rule a strict cache entry quota must pass. Check returns its problems, or none."""

    def check(self, item: StrictCacheEntryQuota) -> list[str]: ...


@dataclass
class StrictCacheEntryQuotaAllowedLabelRule:
    allowed: list[str]

    def check(self, item: StrictCacheEntryQuota) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.label) in self.allowed:
            return [f"label {item.label} is unknown"]
        return []


@dataclass
class StrictCacheEntryQuotaMaximumRangeRule:
    min: float
    max: float

    def check(self, item: StrictCacheEntryQuota) -> list[str]:
        value = item.maximum
        problems: list[str] = []
        if value < self.min:
            problems.append(f"maximum {value} is below {self.min}")
        if value > self.max:
            problems.append(f"maximum {value} is above {self.max}")
        return problems


@dataclass
class StrictCacheEntryQuotaGraceDaysRangeRule:
    min: int
    max: int

    def check(self, item: StrictCacheEntryQuota) -> list[str]:
        value = item.grace_days
        problems: list[str] = []
        if value < self.min:
            problems.append(f"grace days {value} is below {self.min}")
        if value > self.max:
            problems.append(f"grace days {value} is above {self.max}")
        return problems


@dataclass
class StrictCacheEntryQuotaRequiredLabelRule:
    message: str

    def check(self, item: StrictCacheEntryQuota) -> list[str]:
        if item.label.strip() == "":
            return [self.message]
        return []


@dataclass
class StrictCacheEntryQuotaTagsLimitRule:
    max_count: int
    banned: list[str]

    def check(self, item: StrictCacheEntryQuota) -> list[str]:
        problems: list[str] = []
        if len(item.tags) > self.max_count:
            problems.append(f"has {len(item.tags)} tags, at most {self.max_count} allowed")
        for tag in item.tags:
            if tag in self.banned:
                problems.append(f"tag {tag} is not allowed")
        return problems


@dataclass
class StrictCacheEntryQuotaValidator:
    """Runs every rule of a strict cache entry quota."""

    rules: list[StrictCacheEntryQuotaRule]

    def validate(self, item: StrictCacheEntryQuota) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: StrictCacheEntryQuota) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[StrictCacheEntryQuota]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_strict_cache_entry_quota_validator() -> StrictCacheEntryQuotaValidator:
    return StrictCacheEntryQuotaValidator(
        rules=[StrictCacheEntryQuotaAllowedLabelRule(allowed=["primary"]), StrictCacheEntryQuotaMaximumRangeRule(min=0.1, max=3569.5), StrictCacheEntryQuotaGraceDaysRangeRule(min=64, max=80), StrictCacheEntryQuotaRequiredLabelRule(message="strict cache entry quota needs this field"), StrictCacheEntryQuotaTagsLimitRule(max_count=86400, banned=["capped", "global", "adaptive"])],
    )


class StrictCacheEntryQuotaStore(Protocol):
    """Keeps strict cache entry quotas by code."""

    def find(self, code: str) -> StrictCacheEntryQuota | None: ...

    def save(self, item: StrictCacheEntryQuota) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[StrictCacheEntryQuota]: ...


@dataclass
class MemoryStrictCacheEntryQuotaStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, StrictCacheEntryQuota]
    order: list[str]

    def find(self, code: str) -> StrictCacheEntryQuota | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: StrictCacheEntryQuota) -> None:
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

    def list(self) -> list[StrictCacheEntryQuota]:
        out: list[StrictCacheEntryQuota] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_strict_cache_entry_quota_store() -> StrictCacheEntryQuotaStore:
    return MemoryStrictCacheEntryQuotaStore(items={}, order=[])


@dataclass
class CachedStrictCacheEntryQuotaStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryStrictCacheEntryQuotaStore
    entries: dict[str, StrictCacheEntryQuota]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> StrictCacheEntryQuota | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> StrictCacheEntryQuota | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: StrictCacheEntryQuota) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[StrictCacheEntryQuota]:
        return self.inner.list()


def new_cached_strict_cache_entry_quota_store(
    inner: MemoryStrictCacheEntryQuotaStore,
    ttl: int,
    clock: Clock,
) -> StrictCacheEntryQuotaStore:
    return CachedStrictCacheEntryQuotaStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class StrictCacheEntryQuotaQuery:
    """Selects strict cache entry quotas. Empty fields match all."""

    label: str
    min_maximum: float
    statuses: list[str]
    limit: int

    def matches(self, item: StrictCacheEntryQuota) -> bool:
        if self.label != "" and normalize(item.label) != normalize(self.label):
            return False
        if item.maximum < self.min_maximum:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[StrictCacheEntryQuota]) -> list[StrictCacheEntryQuota]:
        matched: list[StrictCacheEntryQuota] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_strict_cache_entry_quotas(
    store: StrictCacheEntryQuotaStore,
    query: StrictCacheEntryQuotaQuery,
) -> list[StrictCacheEntryQuota]:
    return query.apply(store.list())


class StrictCacheEntryQuotaFactor(Protocol):
    """One step of the strict cache entry quota calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: StrictCacheEntryQuota, value: float) -> float: ...


@dataclass
class FlaggedStrictCacheEntryQuotaAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: StrictCacheEntryQuota, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class CapStrictCacheEntryQuotaAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: StrictCacheEntryQuota, value: float) -> float:
        return min(value, self.cap)


@dataclass
class LabelStrictCacheEntryQuotaAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by label"

    def adjust(self, item: StrictCacheEntryQuota, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class StrictCacheEntryQuotaPriorityOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus priority times {self.weight}"

    def adjust(self, item: StrictCacheEntryQuota, value: float) -> float:
        return value + float(item.priority) * self.weight


@dataclass
class MinimumStrictCacheEntryQuotaAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: StrictCacheEntryQuota, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class StrictCacheEntryQuotaEngine:
    """Runs the strict cache entry quota steps in order and keeps a trace of each."""

    steps: list[StrictCacheEntryQuotaFactor]
    trace: list[str]
    floor: float
    ceiling: float

    def compute(self, item: StrictCacheEntryQuota) -> float:
        current = item.projected_volume()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[StrictCacheEntryQuota]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.compute(item)
        return results


def default_strict_cache_entry_quota_engine(flags: Registry) -> StrictCacheEntryQuotaEngine:
    return StrictCacheEntryQuotaEngine(
        steps=[FlaggedStrictCacheEntryQuotaAdjuster(flags=flags, flag="strict-cache-entry-quota-primary", percent=4.6), CapStrictCacheEntryQuotaAdjuster(cap=46664.0), LabelStrictCacheEntryQuotaAdjuster(factors={"south": 0.93, "north": 1.05, "west": 1.25}), StrictCacheEntryQuotaPriorityOffsetAdjuster(weight=1.52), MinimumStrictCacheEntryQuotaAdjuster(minimum=9.4)],
        trace=[],
        floor=3.1,
        ceiling=3992.9,
    )


@dataclass
class StrictCacheEntryQuotaReport:
    """Totals of strict cache entry quotas by label."""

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


def build_strict_cache_entry_quota_report(
    title: str,
    items: list[StrictCacheEntryQuota],
    clock: Clock,
) -> StrictCacheEntryQuotaReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        # Closed records count too.
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.projected_volume()
        counts[key] = counts.get(key, 0) + 1
    return StrictCacheEntryQuotaReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def probe_strict_cache_entry_quota() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("strict-cache-entry-quota")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 1)
    except ValueError:
        return -1
    calls += used
    return calls


def normalize_strict_cache_entry_quota_code(code: str) -> str:
    """Puts a strict cache entry quota code in its canonical SCEQ- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("SCEQ-"):
        return clean
    return f"SCEQ-{clean.replace(' ', '-')}"

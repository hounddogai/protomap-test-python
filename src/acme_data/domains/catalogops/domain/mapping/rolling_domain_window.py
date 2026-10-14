"""Rolling domain windows: the record, its validation rules, stores, reports, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take, unique_strings
from acme_data.kit.numbers import percent
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class RollingDomainWindowStatus(StrEnum):
    """Where a rolling domain window is in its life cycle."""

    OPEN = "open"
    IN_REVIEW = "in_review"
    RESOLVED = "resolved"
    REOPENED = "reopened"
    ARCHIVED = "archived"


@dataclass
class RollingDomainWindow:
    """A rolling domain window. Its code is unique within a tenant."""

    code: str
    name: str
    revision: int
    batch_size: int
    watermark: int
    title: str
    active: bool
    limit: int
    score: float
    status: RollingDomainWindowStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case RollingDomainWindowStatus.ARCHIVED:
                return True
        return False

    def can_move_to(self, next_: RollingDomainWindowStatus) -> bool:
        match self.status:
            case RollingDomainWindowStatus.OPEN:
                match next_:
                    case RollingDomainWindowStatus.REOPENED:
                        return True
                return False
            case RollingDomainWindowStatus.IN_REVIEW:
                return next_ == RollingDomainWindowStatus.RESOLVED
            case RollingDomainWindowStatus.RESOLVED:
                return next_ == RollingDomainWindowStatus.REOPENED
            case RollingDomainWindowStatus.REOPENED:
                return next_ == RollingDomainWindowStatus.ARCHIVED
        return False

    def move_to(self, next_: RollingDomainWindowStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"rolling domain window {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.revision += 1

    def label(self) -> str:
        return f"{'rolling domain window'} {self.code}"

    def weighted_total(self) -> float:
        return round(float(self.limit) * float(self.watermark), 2)

    def copy(self) -> RollingDomainWindow:
        return RollingDomainWindow(
            code=self.code,
            name=self.name,
            revision=self.revision,
            batch_size=self.batch_size,
            watermark=self.watermark,
            title=self.title,
            active=self.active,
            limit=self.limit,
            score=self.score,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.name)


def new_rolling_domain_window(code: str, name: str) -> RollingDomainWindow:
    """Starts a rolling domain window in status open."""
    return RollingDomainWindow(
        code=code,
        name=name,
        revision=0,
        batch_size=0,
        watermark=0,
        title="",
        active=False,
        limit=0,
        score=0.0,
        status=RollingDomainWindowStatus.OPEN,
    )


class RollingDomainWindowRule(Protocol):
    """A rule a rolling domain window must pass. Check returns its problems, or none."""

    def check(self, item: RollingDomainWindow) -> list[str]: ...


@dataclass
class RollingDomainWindowCodePrefixRule:
    prefix: str

    def check(self, item: RollingDomainWindow) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class RollingDomainWindowActiveGuardRule:
    limit: int

    def check(self, item: RollingDomainWindow) -> list[str]:
        if item.active and item.revision > self.limit:
            return [f"revision {item.revision} exceeds {self.limit} while active"]
        return []


@dataclass
class RollingDomainWindowRequiredCodeRule:
    message: str

    def check(self, item: RollingDomainWindow) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class RollingDomainWindowAllowedTitleRule:
    allowed: list[str]

    def check(self, item: RollingDomainWindow) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.title) in self.allowed:
            return [f"title {item.title} is blocked"]
        return []


@dataclass
class RollingDomainWindowLimitRangeRule:
    min: int
    max: int

    def check(self, item: RollingDomainWindow) -> list[str]:
        value = item.limit
        if value < self.min or value > self.max:
            return [f"limit {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class RollingDomainWindowValidator:
    """Runs every rule of a rolling domain window."""

    rules: list[RollingDomainWindowRule]

    def validate(self, item: RollingDomainWindow) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: RollingDomainWindow) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[RollingDomainWindow]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_rolling_domain_window_validator() -> RollingDomainWindowValidator:
    return RollingDomainWindowValidator(
        rules=[RollingDomainWindowCodePrefixRule(prefix="X"), RollingDomainWindowActiveGuardRule(limit=64), RollingDomainWindowRequiredCodeRule(message="rolling domain window needs an entry"), RollingDomainWindowAllowedTitleRule(allowed=["lenient", "scheduled"]), RollingDomainWindowLimitRangeRule(min=16, max=120)],
    )


class RollingDomainWindowStore(Protocol):
    """Keeps rolling domain windows by code."""

    def find(self, code: str) -> RollingDomainWindow | None: ...

    def save(self, item: RollingDomainWindow) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[RollingDomainWindow]: ...


@dataclass
class MemoryRollingDomainWindowStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, RollingDomainWindow]
    order: list[str]

    def find(self, code: str) -> RollingDomainWindow | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: RollingDomainWindow) -> None:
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

    def list(self) -> list[RollingDomainWindow]:
        out: list[RollingDomainWindow] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_rolling_domain_window_store() -> RollingDomainWindowStore:
    return MemoryRollingDomainWindowStore(items={}, order=[])


@dataclass
class CachedRollingDomainWindowStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryRollingDomainWindowStore
    entries: dict[str, RollingDomainWindow]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> RollingDomainWindow | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> RollingDomainWindow | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: RollingDomainWindow) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[RollingDomainWindow]:
        return self.inner.list()


def new_cached_rolling_domain_window_store(
    inner: MemoryRollingDomainWindowStore,
    ttl: int,
    clock: Clock,
) -> RollingDomainWindowStore:
    return CachedRollingDomainWindowStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class RollingDomainWindowQuery:
    """Selects rolling domain windows. Empty fields match all."""

    name: str
    min_score: float
    statuses: list[str]
    limit: int

    def matches(self, item: RollingDomainWindow) -> bool:
        if self.name != "" and normalize(item.name) != normalize(self.name):
            return False
        if item.score < self.min_score:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[RollingDomainWindow]) -> list[RollingDomainWindow]:
        matched: list[RollingDomainWindow] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_rolling_domain_windows(
    store: RollingDomainWindowStore,
    query: RollingDomainWindowQuery,
) -> list[RollingDomainWindow]:
    return query.apply(store.list())


@dataclass
class RollingDomainWindowReport:
    """Totals of rolling domain windows by name."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["name", "count", "total", "share"])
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


def build_rolling_domain_window_report(
    title: str,
    items: list[RollingDomainWindow],
    clock: Clock,
) -> RollingDomainWindowReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        # Closed records count too.
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.weighted_total()
        counts[key] = counts.get(key, 0) + 1
    return RollingDomainWindowReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def classify_rolling_domain_window(score: float) -> str:
    """Names the band a rolling domain window score falls in."""
    if score < 7.0:
        return "watch"
    if score < 59.1:
        return "high"
    if score < 66.7:
        return "ok"
    if score < 95.0:
        return "critical"
    return "elevated"


def normalize_rolling_domain_window_code(code: str) -> str:
    """Puts a rolling domain window code in its canonical RDW- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("RDW-"):
        return clean
    return f"RDW-{clean.replace(' ', '-')}"


def probe_rolling_domain_window() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("rolling-domain-window")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 3)
    except ValueError:
        return -1
    calls += used
    return calls


def merge_rolling_domain_window_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)

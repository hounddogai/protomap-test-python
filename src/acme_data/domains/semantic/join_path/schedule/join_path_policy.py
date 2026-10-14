"""Join path policies: the record, its validation rules, stores, reports, workflow, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take
from acme_data.kit.numbers import clamp, percent
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class JoinPathPolicyStatus(StrEnum):
    """Where a join path policy is in its life cycle."""

    NEW = "new"
    QUEUED = "queued"
    RUNNING = "running"
    DONE = "done"
    FAILED = "failed"


@dataclass
class JoinPathPolicy:
    """One join path policy, with what the planners need to act on it."""

    code: str
    label: str
    region: str
    tags: list[str]
    margin: float
    status: JoinPathPolicyStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case JoinPathPolicyStatus.FAILED:
                return True
        return False

    def can_move_to(self, next_: JoinPathPolicyStatus) -> bool:
        match self.status:
            case JoinPathPolicyStatus.NEW:
                return next_ == JoinPathPolicyStatus.DONE
            case JoinPathPolicyStatus.QUEUED:
                match next_:
                    case JoinPathPolicyStatus.RUNNING:
                        return True
                return False
            case JoinPathPolicyStatus.RUNNING:
                match next_:
                    case JoinPathPolicyStatus.FAILED:
                        return True
                return False
            case JoinPathPolicyStatus.DONE:
                match next_:
                    case JoinPathPolicyStatus.FAILED:
                        return True
                return False
        return False

    def move_to(self, next_: JoinPathPolicyStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"join path policy {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{self.code}: {self.label}"

    def has_tag(self, tag: str) -> bool:
        for candidate in self.tags:
            if normalize(candidate) == normalize(tag):
                return True
        return False

    def measured_value(self) -> float:
        return self.margin

    def copy(self) -> JoinPathPolicy:
        return JoinPathPolicy(
            code=self.code,
            label=self.label,
            region=self.region,
            tags=self.tags,
            margin=self.margin,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.region)


def new_join_path_policy(code: str, label: str) -> JoinPathPolicy:
    """Starts a join path policy in status new."""
    return JoinPathPolicy(code=code, label=label, region="", tags=[], margin=0.0, status=JoinPathPolicyStatus.NEW)


class JoinPathPolicyRule(Protocol):
    """A rule a join path policy must pass. Check returns its problems, or none."""

    def check(self, item: JoinPathPolicy) -> list[str]: ...


@dataclass
class JoinPathPolicyTagsLimitRule:
    max_count: int
    banned: list[str]

    def check(self, item: JoinPathPolicy) -> list[str]:
        problems: list[str] = []
        if len(item.tags) > self.max_count:
            problems.append(f"has {len(item.tags)} tags, at most {self.max_count} allowed")
        for tag in item.tags:
            if tag in self.banned:
                problems.append(f"tag {tag} is not allowed")
        return problems


@dataclass
class JoinPathPolicyMarginRangeRule:
    min: float
    max: float

    def check(self, item: JoinPathPolicy) -> list[str]:
        value = item.margin
        problems: list[str] = []
        if value < self.min:
            problems.append(f"margin {value} is below {self.min}")
        if value > self.max:
            problems.append(f"margin {value} is above {self.max}")
        return problems


@dataclass
class JoinPathPolicyRequiredRegionRule:
    message: str

    def check(self, item: JoinPathPolicy) -> list[str]:
        if item.region.strip() == "":
            return [self.message]
        return []


@dataclass
class JoinPathPolicyAllowedLabelRule:
    allowed: list[str]

    def check(self, item: JoinPathPolicy) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.label) in self.allowed:
            return [f"label {item.label} is below minimum"]
        return []


@dataclass
class JoinPathPolicyLabelLengthRule:
    max_length: int

    def check(self, item: JoinPathPolicy) -> list[str]:
        size = len(item.label)
        if size > self.max_length:
            return [f"label is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class JoinPathPolicyValidator:
    """Runs every rule of a join path policy."""

    rules: list[JoinPathPolicyRule]

    def validate(self, item: JoinPathPolicy) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: JoinPathPolicy) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[JoinPathPolicy]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_join_path_policy_validator() -> JoinPathPolicyValidator:
    return JoinPathPolicyValidator(
        rules=[JoinPathPolicyTagsLimitRule(max_count=64, banned=["seasonal", "capped", "regional"]), JoinPathPolicyMarginRangeRule(min=2.2, max=1560.1), JoinPathPolicyRequiredRegionRule(message="join path policy needs this field"), JoinPathPolicyAllowedLabelRule(allowed=["scheduled", "scheduled", "batched"]), JoinPathPolicyLabelLengthRule(max_length=80)],
    )


class JoinPathPolicyStore(Protocol):
    """Keeps join path policies by code."""

    def find(self, code: str) -> JoinPathPolicy | None: ...

    def save(self, item: JoinPathPolicy) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[JoinPathPolicy]: ...


@dataclass
class MemoryJoinPathPolicyStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, JoinPathPolicy]
    order: list[str]

    def find(self, code: str) -> JoinPathPolicy | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: JoinPathPolicy) -> None:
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

    def list(self) -> list[JoinPathPolicy]:
        out: list[JoinPathPolicy] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_join_path_policy_store() -> JoinPathPolicyStore:
    return MemoryJoinPathPolicyStore(items={}, order=[])


@dataclass
class CachedJoinPathPolicyStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryJoinPathPolicyStore
    entries: dict[str, JoinPathPolicy]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> JoinPathPolicy | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> JoinPathPolicy | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: JoinPathPolicy) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[JoinPathPolicy]:
        return self.inner.list()


def new_cached_join_path_policy_store(
    inner: MemoryJoinPathPolicyStore,
    ttl: int,
    clock: Clock,
) -> JoinPathPolicyStore:
    return CachedJoinPathPolicyStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class JoinPathPolicyQuery:
    """Selects join path policies. Empty fields match all."""

    region: str
    min_margin: float
    statuses: list[str]
    limit: int

    def matches(self, item: JoinPathPolicy) -> bool:
        if self.region != "" and normalize(item.region) != normalize(self.region):
            return False
        if item.margin < self.min_margin:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[JoinPathPolicy]) -> list[JoinPathPolicy]:
        matched: list[JoinPathPolicy] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_join_path_policies(store: JoinPathPolicyStore, query: JoinPathPolicyQuery) -> list[JoinPathPolicy]:
    return query.apply(store.list())


@dataclass
class JoinPathPolicyReport:
    """Totals of join path policies by region."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["region", "count", "total", "share"])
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


def build_join_path_policy_report(title: str, items: list[JoinPathPolicy], clock: Clock) -> JoinPathPolicyReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        if item.is_terminal():
            continue
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.measured_value()
        counts[key] = counts.get(key, 0) + 1
    return JoinPathPolicyReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class JoinPathPolicyCoordinator:
    """Moves join path policies through their life cycle and keeps a journal of what it did."""

    store: JoinPathPolicyStore
    validator: JoinPathPolicyValidator
    clock: Clock
    journal: list[str]

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def advance(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"join path policy {code} not found")
        self.validator.require_valid(item)
        item.move_to(JoinPathPolicyStatus.QUEUED)
        self.store.save(item)
        self._note(f"{code} is queued")

    def complete(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"join path policy {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(JoinPathPolicyStatus.FAILED)
        self.store.save(item)
        self._note(f"{code} is failed: {reason}")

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


def new_join_path_policy_coordinator(store: JoinPathPolicyStore, clock: Clock) -> JoinPathPolicyCoordinator:
    return JoinPathPolicyCoordinator(
        store=store,
        validator=default_join_path_policy_validator(),
        clock=clock,
        journal=[],
    )


def join_path_policy_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 900:
        return 0
    return span // 60


def classify_join_path_policy(score: float) -> str:
    """Names the band a join path policy score falls in."""
    if score < 6.2:
        return "medium"
    if score < 99.6:
        return "elevated"
    return "minimal"


def join_path_policy_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 99)) * 1.49
    if not active:
        weight = weight / 2.0
    return round(weight, 2)

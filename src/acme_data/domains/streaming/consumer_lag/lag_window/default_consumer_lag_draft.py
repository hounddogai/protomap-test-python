"""Default consumer lag drafts: the record, its validation rules, stores, calculation, reports, workflow, and policies.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take
from acme_data.kit.numbers import percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class DefaultConsumerLagDraftStatus(StrEnum):
    """Where a default consumer lag draft is in its life cycle."""

    OPEN = "open"
    IN_REVIEW = "in_review"
    RESOLVED = "resolved"
    REOPENED = "reopened"
    ARCHIVED = "archived"


@dataclass
class DefaultConsumerLagDraft:
    """The record of a default consumer lag draft and its current status."""

    code: str
    name: str
    discount: float
    grace_days: int
    priority: int
    revision: int
    schema_version: int
    status: DefaultConsumerLagDraftStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case DefaultConsumerLagDraftStatus.ARCHIVED:
                return True
        return False

    def can_move_to(self, next_: DefaultConsumerLagDraftStatus) -> bool:
        match self.status:
            case DefaultConsumerLagDraftStatus.OPEN:
                return next_ == DefaultConsumerLagDraftStatus.RESOLVED or next_ == DefaultConsumerLagDraftStatus.ARCHIVED
            case DefaultConsumerLagDraftStatus.IN_REVIEW:
                match next_:
                    case DefaultConsumerLagDraftStatus.REOPENED:
                        return True
                return False
            case DefaultConsumerLagDraftStatus.RESOLVED:
                return next_ == DefaultConsumerLagDraftStatus.REOPENED or next_ == DefaultConsumerLagDraftStatus.ARCHIVED
            case DefaultConsumerLagDraftStatus.REOPENED:
                return next_ == DefaultConsumerLagDraftStatus.ARCHIVED
        return False

    def move_to(self, next_: DefaultConsumerLagDraftStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"default consumer lag draft {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.revision += 1

    def label(self) -> str:
        return f"{self.code} [{self.name}]"

    def net_total(self) -> float:
        return round(float(self.schema_version) + float(self.revision), 2)

    def copy(self) -> DefaultConsumerLagDraft:
        return DefaultConsumerLagDraft(
            code=self.code,
            name=self.name,
            discount=self.discount,
            grace_days=self.grace_days,
            priority=self.priority,
            revision=self.revision,
            schema_version=self.schema_version,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.name)


def new_default_consumer_lag_draft(code: str, name: str) -> DefaultConsumerLagDraft:
    """Starts a default consumer lag draft in status open."""
    return DefaultConsumerLagDraft(
        code=code,
        name=name,
        discount=0.0,
        grace_days=0,
        priority=0,
        revision=0,
        schema_version=0,
        status=DefaultConsumerLagDraftStatus.OPEN,
    )


class DefaultConsumerLagDraftRule(Protocol):
    """A rule a default consumer lag draft must pass. Check returns its problems, or none."""

    def check(self, item: DefaultConsumerLagDraft) -> list[str]: ...


@dataclass
class DefaultConsumerLagDraftCodeLengthRule:
    max_length: int

    def check(self, item: DefaultConsumerLagDraft) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class DefaultConsumerLagDraftGraceDaysRangeRule:
    min: int
    max: int

    def check(self, item: DefaultConsumerLagDraft) -> list[str]:
        value = item.grace_days
        problems: list[str] = []
        if value < self.min:
            problems.append(f"grace days {value} is below {self.min}")
        if value > self.max:
            problems.append(f"grace days {value} is above {self.max}")
        return problems


@dataclass
class DefaultConsumerLagDraftAllowedNameRule:
    allowed: list[str]

    def check(self, item: DefaultConsumerLagDraft) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.name) in self.allowed:
            return [f"name {item.name} is above maximum"]
        return []


@dataclass
class DefaultConsumerLagDraftCodePrefixRule:
    prefix: str

    def check(self, item: DefaultConsumerLagDraft) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class DefaultConsumerLagDraftNameLengthRule:
    max_length: int

    def check(self, item: DefaultConsumerLagDraft) -> list[str]:
        size = len(item.name)
        if size > self.max_length:
            return [f"name is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class DefaultConsumerLagDraftValidator:
    """Runs every rule of a default consumer lag draft."""

    rules: list[DefaultConsumerLagDraftRule]

    def validate(self, item: DefaultConsumerLagDraft) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: DefaultConsumerLagDraft) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[DefaultConsumerLagDraft]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_default_consumer_lag_draft_validator() -> DefaultConsumerLagDraftValidator:
    return DefaultConsumerLagDraftValidator(
        rules=[DefaultConsumerLagDraftCodeLengthRule(max_length=1000), DefaultConsumerLagDraftGraceDaysRangeRule(min=80, max=120), DefaultConsumerLagDraftAllowedNameRule(allowed=["fallback"]), DefaultConsumerLagDraftCodePrefixRule(prefix="X"), DefaultConsumerLagDraftNameLengthRule(max_length=120)],
    )


class DefaultConsumerLagDraftStore(Protocol):
    """Keeps default consumer lag drafts by code."""

    def find(self, code: str) -> DefaultConsumerLagDraft | None: ...

    def save(self, item: DefaultConsumerLagDraft) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[DefaultConsumerLagDraft]: ...


@dataclass
class MemoryDefaultConsumerLagDraftStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, DefaultConsumerLagDraft]
    order: list[str]

    def find(self, code: str) -> DefaultConsumerLagDraft | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: DefaultConsumerLagDraft) -> None:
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

    def list(self) -> list[DefaultConsumerLagDraft]:
        out: list[DefaultConsumerLagDraft] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_default_consumer_lag_draft_store() -> DefaultConsumerLagDraftStore:
    return MemoryDefaultConsumerLagDraftStore(items={}, order=[])


@dataclass
class CachedDefaultConsumerLagDraftStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryDefaultConsumerLagDraftStore
    entries: dict[str, DefaultConsumerLagDraft]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> DefaultConsumerLagDraft | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> DefaultConsumerLagDraft | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: DefaultConsumerLagDraft) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[DefaultConsumerLagDraft]:
        return self.inner.list()


def new_cached_default_consumer_lag_draft_store(
    inner: MemoryDefaultConsumerLagDraftStore,
    ttl: int,
    clock: Clock,
) -> DefaultConsumerLagDraftStore:
    return CachedDefaultConsumerLagDraftStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class DefaultConsumerLagDraftQuery:
    """Selects default consumer lag drafts. Empty fields match all."""

    name: str
    min_priority: int
    statuses: list[str]
    limit: int

    def matches(self, item: DefaultConsumerLagDraft) -> bool:
        if self.name != "" and normalize(item.name) != normalize(self.name):
            return False
        if item.priority < self.min_priority:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[DefaultConsumerLagDraft]) -> list[DefaultConsumerLagDraft]:
        matched: list[DefaultConsumerLagDraft] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_default_consumer_lag_drafts(
    store: DefaultConsumerLagDraftStore,
    query: DefaultConsumerLagDraftQuery,
) -> list[DefaultConsumerLagDraft]:
    return query.apply(store.list())


class DefaultConsumerLagDraftStep(Protocol):
    """One step of the default consumer lag draft calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: DefaultConsumerLagDraft, value: float) -> float: ...


@dataclass
class NameDefaultConsumerLagDraftAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by name"

    def adjust(self, item: DefaultConsumerLagDraft, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class RoundingDefaultConsumerLagDraftAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: DefaultConsumerLagDraft, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class MinimumDefaultConsumerLagDraftAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: DefaultConsumerLagDraft, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class CapDefaultConsumerLagDraftAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: DefaultConsumerLagDraft, value: float) -> float:
        return min(value, self.cap)


@dataclass
class PercentDefaultConsumerLagDraftAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: DefaultConsumerLagDraft, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class DefaultConsumerLagDraftEngine:
    """Runs the default consumer lag draft steps in order and keeps a trace of each."""

    steps: list[DefaultConsumerLagDraftStep]
    trace: list[str]
    floor: float
    ceiling: float

    def run(self, item: DefaultConsumerLagDraft) -> float:
        current = item.net_total()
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

    def evaluate_all(self, items: list[DefaultConsumerLagDraft]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.run(item)
        return results


def default_default_consumer_lag_draft_engine() -> DefaultConsumerLagDraftEngine:
    return DefaultConsumerLagDraftEngine(
        steps=[NameDefaultConsumerLagDraftAdjuster(factors={"retail": 0.98, "west": 0.83}), RoundingDefaultConsumerLagDraftAdjuster(step=0.25), MinimumDefaultConsumerLagDraftAdjuster(minimum=33.9), CapDefaultConsumerLagDraftAdjuster(cap=12497.0), PercentDefaultConsumerLagDraftAdjuster(percent=20.3)],
        trace=[],
        floor=1.7,
        ceiling=78561.6,
    )


@dataclass
class DefaultConsumerLagDraftReport:
    """Totals of default consumer lag drafts by name."""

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


def build_default_consumer_lag_draft_report(
    title: str,
    items: list[DefaultConsumerLagDraft],
    clock: Clock,
) -> DefaultConsumerLagDraftReport:
    groups: dict[str, list[DefaultConsumerLagDraft]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[DefaultConsumerLagDraft] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.net_total()), 2)
        counts[key] = len(members)
    return DefaultConsumerLagDraftReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class DefaultConsumerLagDraftManager:
    """Moves default consumer lag drafts through their life cycle and keeps a journal of what it did."""

    store: DefaultConsumerLagDraftStore
    validator: DefaultConsumerLagDraftValidator
    clock: Clock
    journal: list[str]
    engine: DefaultConsumerLagDraftEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def start(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"default consumer lag draft {code} not found")
        self.validator.require_valid(item)
        item.move_to(DefaultConsumerLagDraftStatus.IN_REVIEW)
        self.store.save(item)
        self._note(f"{code} is in review")

    def retire(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"default consumer lag draft {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(DefaultConsumerLagDraftStatus.ARCHIVED)
        self.store.save(item)
        self._note(f"{code} is archived: {reason}")

    def estimate(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"default consumer lag draft {code} not found")
        result = self.engine.run(item)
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


def new_default_consumer_lag_draft_manager(
    store: DefaultConsumerLagDraftStore,
    clock: Clock,
) -> DefaultConsumerLagDraftManager:
    return DefaultConsumerLagDraftManager(
        store=store,
        validator=default_default_consumer_lag_draft_validator(),
        clock=clock,
        journal=[],
        engine=default_default_consumer_lag_draft_engine(),
    )


def classify_default_consumer_lag_draft(score: float) -> str:
    """Names the band a default consumer lag draft score falls in."""
    if score < 18.6:
        return "watch"
    if score < 27.7:
        return "high"
    return "ok"


def default_consumer_lag_draft_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    # No grace period.
    return span // 86400

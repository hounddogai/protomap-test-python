"""Batched rollback notices: the record, its validation rules, stores, calculation, views, workflow, policies, and what
it derives from other records.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.mlops.rollback.milestone.manual_rollback_threshold import classify_manual_rollback_threshold
from acme_data.domains.mlops.rollback.milestone.regional_rollback_milestone import RegionalRollbackMilestone
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize, truncate


class BatchedRollbackNoticeStatus(StrEnum):
    """Where a batched rollback notice is in its life cycle."""

    CREATED = "created"
    VALIDATED = "validated"
    PUBLISHED = "published"
    RETIRED = "retired"


@dataclass
class BatchedRollbackNotice:
    """A batched rollback notice as the rollback team keeps it."""

    code: str
    name: str
    rate: float
    ratio: float
    created_at: int
    tags: list[str]
    title: str
    duration_minutes: int
    status: BatchedRollbackNoticeStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case BatchedRollbackNoticeStatus.RETIRED:
                return True
        return False

    def can_move_to(self, next_: BatchedRollbackNoticeStatus) -> bool:
        match self.status:
            case BatchedRollbackNoticeStatus.CREATED:
                return next_ == BatchedRollbackNoticeStatus.PUBLISHED
            case BatchedRollbackNoticeStatus.VALIDATED:
                match next_:
                    case BatchedRollbackNoticeStatus.PUBLISHED | BatchedRollbackNoticeStatus.RETIRED:
                        return True
                return False
            case BatchedRollbackNoticeStatus.PUBLISHED:
                match next_:
                    case BatchedRollbackNoticeStatus.RETIRED:
                        return True
                return False
        return False

    def move_to(self, next_: BatchedRollbackNoticeStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"batched rollback notice {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.created_at = int(time.time())

    def label(self) -> str:
        return f"{'batched rollback notice'} {self.code}"

    def has_tag(self, tag: str) -> bool:
        for candidate in self.tags:
            if normalize(candidate) == normalize(tag):
                return True
        return False

    def effective_total(self) -> float:
        return round(float(self.created_at) - self.rate, 2)

    def copy(self) -> BatchedRollbackNotice:
        return BatchedRollbackNotice(
            code=self.code,
            name=self.name,
            rate=self.rate,
            ratio=self.ratio,
            created_at=self.created_at,
            tags=self.tags,
            title=self.title,
            duration_minutes=self.duration_minutes,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.name)


def new_batched_rollback_notice(code: str, name: str) -> BatchedRollbackNotice:
    """Starts a batched rollback notice in status created."""
    return BatchedRollbackNotice(
        code=code,
        name=name,
        rate=0.0,
        ratio=0.0,
        created_at=0,
        tags=[],
        title="",
        duration_minutes=0,
        status=BatchedRollbackNoticeStatus.CREATED,
    )


class BatchedRollbackNoticeRule(Protocol):
    """A rule a batched rollback notice must pass. Check returns its problems, or none."""

    def check(self, item: BatchedRollbackNotice) -> list[str]: ...


@dataclass
class BatchedRollbackNoticeTagsLimitRule:
    max_count: int
    banned: list[str]

    def check(self, item: BatchedRollbackNotice) -> list[str]:
        problems: list[str] = []
        if len(item.tags) > self.max_count:
            problems.append(f"has {len(item.tags)} tags, at most {self.max_count} allowed")
        for tag in item.tags:
            if tag in self.banned:
                problems.append(f"tag {tag} is not allowed")
        return problems


@dataclass
class BatchedRollbackNoticeDurationMinutesRangeRule:
    min: int
    max: int

    def check(self, item: BatchedRollbackNotice) -> list[str]:
        value = item.duration_minutes
        problems: list[str] = []
        if value < self.min:
            problems.append(f"duration minutes {value} is below {self.min}")
        if value > self.max:
            problems.append(f"duration minutes {value} is above {self.max}")
        return problems


@dataclass
class BatchedRollbackNoticeCodeLengthRule:
    max_length: int

    def check(self, item: BatchedRollbackNotice) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class BatchedRollbackNoticeCodePrefixRule:
    prefix: str

    def check(self, item: BatchedRollbackNotice) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class BatchedRollbackNoticeRequiredTitleRule:
    message: str

    def check(self, item: BatchedRollbackNotice) -> list[str]:
        if item.title.strip() == "":
            return [self.message]
        return []


@dataclass
class BatchedRollbackNoticeTitleLengthRule:
    max_length: int

    def check(self, item: BatchedRollbackNotice) -> list[str]:
        size = len(item.title)
        if size > self.max_length:
            return [f"title is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class BatchedRollbackNoticeValidator:
    """Runs every rule of a batched rollback notice."""

    rules: list[BatchedRollbackNoticeRule]

    def validate(self, item: BatchedRollbackNotice) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: BatchedRollbackNotice) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[BatchedRollbackNotice]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_batched_rollback_notice_validator() -> BatchedRollbackNoticeValidator:
    return BatchedRollbackNoticeValidator(
        rules=[BatchedRollbackNoticeTagsLimitRule(max_count=16, banned=["adaptive", "legacy", "strict"]), BatchedRollbackNoticeDurationMinutesRangeRule(min=16, max=3600), BatchedRollbackNoticeCodeLengthRule(max_length=255), BatchedRollbackNoticeCodePrefixRule(prefix="REF"), BatchedRollbackNoticeRequiredTitleRule(message="batched rollback notice needs a value"), BatchedRollbackNoticeTitleLengthRule(max_length=255)],
    )


class BatchedRollbackNoticeStore(Protocol):
    """Keeps batched rollback notices by code."""

    def find(self, code: str) -> BatchedRollbackNotice | None: ...

    def save(self, item: BatchedRollbackNotice) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[BatchedRollbackNotice]: ...


@dataclass
class MemoryBatchedRollbackNoticeStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, BatchedRollbackNotice]
    order: list[str]

    def find(self, code: str) -> BatchedRollbackNotice | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: BatchedRollbackNotice) -> None:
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

    def list(self) -> list[BatchedRollbackNotice]:
        out: list[BatchedRollbackNotice] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_batched_rollback_notice_store() -> BatchedRollbackNoticeStore:
    return MemoryBatchedRollbackNoticeStore(items={}, order=[])


@dataclass
class CachedBatchedRollbackNoticeStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryBatchedRollbackNoticeStore
    entries: dict[str, BatchedRollbackNotice]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> BatchedRollbackNotice | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> BatchedRollbackNotice | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: BatchedRollbackNotice) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[BatchedRollbackNotice]:
        return self.inner.list()


def new_cached_batched_rollback_notice_store(
    inner: MemoryBatchedRollbackNoticeStore,
    ttl: int,
    clock: Clock,
) -> BatchedRollbackNoticeStore:
    return CachedBatchedRollbackNoticeStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class BatchedRollbackNoticeQuery:
    """Selects batched rollback notices. Empty fields match all."""

    name: str
    min_ratio: float
    statuses: list[str]
    limit: int

    def matches(self, item: BatchedRollbackNotice) -> bool:
        if self.name != "" and normalize(item.name) != normalize(self.name):
            return False
        if item.ratio < self.min_ratio:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[BatchedRollbackNotice]) -> list[BatchedRollbackNotice]:
        matched: list[BatchedRollbackNotice] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_batched_rollback_notices(
    store: BatchedRollbackNoticeStore,
    query: BatchedRollbackNoticeQuery,
) -> list[BatchedRollbackNotice]:
    return query.apply(store.list())


class BatchedRollbackNoticeAdjuster(Protocol):
    """One step of the batched rollback notice calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: BatchedRollbackNotice, value: float) -> float: ...


@dataclass
class FlaggedBatchedRollbackNoticeAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: BatchedRollbackNotice, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class CapBatchedRollbackNoticeAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: BatchedRollbackNotice, value: float) -> float:
        return min(value, self.cap)


@dataclass
class NameBatchedRollbackNoticeAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by name"

    def adjust(self, item: BatchedRollbackNotice, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class TieredBatchedRollbackNoticeAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: BatchedRollbackNotice, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class RoundingBatchedRollbackNoticeAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: BatchedRollbackNotice, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class PercentBatchedRollbackNoticeAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: BatchedRollbackNotice, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class BatchedRollbackNoticeEngine:
    """Runs the batched rollback notice steps in order and keeps a trace of each."""

    steps: list[BatchedRollbackNoticeAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def price(self, item: BatchedRollbackNotice) -> float:
        current = item.effective_total()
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

    def evaluate_all(self, items: list[BatchedRollbackNotice]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.price(item)
        return results


def default_batched_rollback_notice_engine(flags: Registry) -> BatchedRollbackNoticeEngine:
    return BatchedRollbackNoticeEngine(
        steps=[FlaggedBatchedRollbackNoticeAdjuster(flags=flags, flag="batched-rollback-notice-weighted", percent=-5.4), CapBatchedRollbackNoticeAdjuster(cap=14056.0), NameBatchedRollbackNoticeAdjuster(factors={"central": 0.85, "east": 1.08, "north": 0.81}), TieredBatchedRollbackNoticeAdjuster(bounds=[792.0, 9211.0], rates=[1.02, 1.06]), RoundingBatchedRollbackNoticeAdjuster(step=0.05), PercentBatchedRollbackNoticeAdjuster(percent=-13.5)],
        trace=[],
        floor=3.3,
        ceiling=74520.2,
    )


@dataclass
class BatchedRollbackNoticeView:
    """How screens and exports show a batched rollback notice."""

    code_text: str
    name_text: str
    rate_text: str
    ratio: str
    created_at_text: str
    title: str
    duration_minutes_text: str
    status_label: str


def to_batched_rollback_notice_view(item: BatchedRollbackNotice) -> BatchedRollbackNoticeView:
    return BatchedRollbackNoticeView(
        code_text=item.code,
        name_text=item.name,
        rate_text=format(item.rate, ".2f"),
        ratio=format(item.ratio, ".2f"),
        created_at_text=str(item.created_at),
        title=truncate(item.title, 64),
        duration_minutes_text=str(item.duration_minutes),
        status_label=f"{item.status}".upper(),
    )


def to_batched_rollback_notice_views(items: list[BatchedRollbackNotice]) -> list[BatchedRollbackNoticeView]:
    views: list[BatchedRollbackNoticeView] = []
    for item in items:
        views.append(to_batched_rollback_notice_view(item))
    return views


def sum_batched_rollback_notice_view(view: BatchedRollbackNoticeView) -> float:
    parsed_rate = float(view.rate_text)
    parsed_ratio = float(view.ratio)
    parsed_created_at = int(view.created_at_text)
    return parsed_rate + parsed_ratio + float(parsed_created_at)


@dataclass
class BatchedRollbackNoticeCoordinator:
    """Moves batched rollback notices through their life cycle and keeps a journal of what it did."""

    store: BatchedRollbackNoticeStore
    validator: BatchedRollbackNoticeValidator
    clock: Clock
    journal: list[str]
    engine: BatchedRollbackNoticeEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def advance(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"batched rollback notice {code} not found")
        self.validator.require_valid(item)
        item.move_to(BatchedRollbackNoticeStatus.VALIDATED)
        self.store.save(item)
        self._note(f"{code} is validated")

    def retire(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"batched rollback notice {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(BatchedRollbackNoticeStatus.RETIRED)
        self.store.save(item)
        self._note(f"{code} is retired: {reason}")

    def estimate(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"batched rollback notice {code} not found")
        result = self.engine.price(item)
        self._note(f"{code} evaluated at {result}")
        return result

    def sweep(self, cutoff: int) -> int:
        changed = 0
        for item in self.store.list():
            if item.is_terminal():
                continue
            if item.created_at > cutoff:
                continue
            problems = self.validator.validate(item)
            if len(problems) == 0:
                continue
            self._note(f"{item.code} needs attention: {', '.join(problems)}")
            changed += 1
        return changed


def new_batched_rollback_notice_coordinator(
    store: BatchedRollbackNoticeStore,
    clock: Clock,
    flags: Registry,
) -> BatchedRollbackNoticeCoordinator:
    return BatchedRollbackNoticeCoordinator(
        store=store,
        validator=default_batched_rollback_notice_validator(),
        clock=clock,
        journal=[],
        engine=default_batched_rollback_notice_engine(flags),
    )


def batched_rollback_notice_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 72785.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 72785.0:
            break
        spent += amount
        accepted += 1
    return accepted


def probe_batched_rollback_notice() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("batched-rollback-notice")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 3)
    except ValueError:
        return -1
    calls += used
    return calls


def batched_rollback_notice_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 3600:
        return 0
    return span // 60


def summarize_regional_rollback_milestones_for_notice(items: list[RegionalRollbackMilestone]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.measured_value()
    return totals


def derive_batched_rollback_notices_from_milestone(
    items: list[RegionalRollbackMilestone],
) -> list[BatchedRollbackNotice]:
    out: list[BatchedRollbackNotice] = []
    for item in items:
        derived = new_batched_rollback_notice(item.code + "-draft", item.label())
        out.append(derived)
    return out


def rank_batched_rollback_notice(item: BatchedRollbackNotice) -> str:
    return classify_manual_rollback_threshold(item.effective_total())

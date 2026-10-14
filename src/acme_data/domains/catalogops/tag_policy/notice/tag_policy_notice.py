"""Tag policy notices: the record, its validation rules, stores, calculation, workflow, policies, and what it derives
from other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.catalogops.glossary_term.cycle.glossary_term_plan import (
    GlossaryTermPlan,
    glossary_term_plan_weight,
)
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.numbers import clamp_float
from acme_data.kit.text import normalize


class TagPolicyNoticeStatus(StrEnum):
    """Where a tag policy notice is in its life cycle."""

    PLANNED = "planned"
    SCHEDULED = "scheduled"
    IN_PROGRESS = "in_progress"
    COMPLETED = "completed"
    CANCELLED = "cancelled"


@dataclass
class TagPolicyNotice:
    """A tag policy notice. Its code is unique within a tenant."""

    code: str
    title: str
    score: float
    partition: str
    null_ratio: float
    archived: bool
    budget: float
    cost: float
    country: str
    status: TagPolicyNoticeStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case TagPolicyNoticeStatus.CANCELLED:
                return True
        return False

    def can_move_to(self, next_: TagPolicyNoticeStatus) -> bool:
        match self.status:
            case TagPolicyNoticeStatus.PLANNED:
                match next_:
                    case TagPolicyNoticeStatus.SCHEDULED | TagPolicyNoticeStatus.CANCELLED:
                        return True
                return False
            case TagPolicyNoticeStatus.SCHEDULED:
                match next_:
                    case TagPolicyNoticeStatus.IN_PROGRESS | TagPolicyNoticeStatus.CANCELLED:
                        return True
                return False
            case TagPolicyNoticeStatus.IN_PROGRESS:
                match next_:
                    case TagPolicyNoticeStatus.COMPLETED:
                        return True
                return False
            case TagPolicyNoticeStatus.COMPLETED:
                match next_:
                    case TagPolicyNoticeStatus.CANCELLED:
                        return True
                return False
        return False

    def move_to(self, next_: TagPolicyNoticeStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"tag policy notice {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code}: {self.title}"

    def projected_load(self) -> float:
        return round(self.null_ratio + self.budget, 2)

    def copy(self) -> TagPolicyNotice:
        return TagPolicyNotice(
            code=self.code,
            title=self.title,
            score=self.score,
            partition=self.partition,
            null_ratio=self.null_ratio,
            archived=self.archived,
            budget=self.budget,
            cost=self.cost,
            country=self.country,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.country)


def new_tag_policy_notice(code: str, title: str) -> TagPolicyNotice:
    """Starts a tag policy notice in status planned."""
    return TagPolicyNotice(
        code=code,
        title=title,
        score=0.0,
        partition="",
        null_ratio=0.0,
        archived=False,
        budget=0.0,
        cost=0.0,
        country="",
        status=TagPolicyNoticeStatus.PLANNED,
    )


class TagPolicyNoticeRule(Protocol):
    """A rule a tag policy notice must pass. Check returns its problems, or none."""

    def check(self, item: TagPolicyNotice) -> list[str]: ...


@dataclass
class TagPolicyNoticeAllowedCodeRule:
    allowed: list[str]

    def check(self, item: TagPolicyNotice) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.code) in self.allowed:
            return [f"code {item.code} is out of range"]
        return []


@dataclass
class TagPolicyNoticePartitionLengthRule:
    max_length: int

    def check(self, item: TagPolicyNotice) -> list[str]:
        size = len(item.partition)
        if size > self.max_length:
            return [f"partition is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class TagPolicyNoticeCodePrefixRule:
    prefix: str

    def check(self, item: TagPolicyNotice) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class TagPolicyNoticeNullRatioRangeRule:
    min: float
    max: float

    def check(self, item: TagPolicyNotice) -> list[str]:
        value = item.null_ratio
        problems: list[str] = []
        if value < self.min:
            problems.append(f"null ratio {value} is below {self.min}")
        if value > self.max:
            problems.append(f"null ratio {value} is above {self.max}")
        return problems


@dataclass
class TagPolicyNoticeValidator:
    """Runs every rule of a tag policy notice."""

    rules: list[TagPolicyNoticeRule]

    def validate(self, item: TagPolicyNotice) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: TagPolicyNotice) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[TagPolicyNotice]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_tag_policy_notice_validator() -> TagPolicyNoticeValidator:
    return TagPolicyNoticeValidator(
        rules=[TagPolicyNoticeAllowedCodeRule(allowed=[]), TagPolicyNoticePartitionLengthRule(max_length=86400), TagPolicyNoticeCodePrefixRule(prefix="X"), TagPolicyNoticeNullRatioRangeRule(min=8.8, max=4653.2)],
    )


class TagPolicyNoticeStore(Protocol):
    """Keeps tag policy notices by code."""

    def find(self, code: str) -> TagPolicyNotice | None: ...

    def save(self, item: TagPolicyNotice) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[TagPolicyNotice]: ...


@dataclass
class MemoryTagPolicyNoticeStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, TagPolicyNotice]
    order: list[str]

    def find(self, code: str) -> TagPolicyNotice | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: TagPolicyNotice) -> None:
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

    def list(self) -> list[TagPolicyNotice]:
        out: list[TagPolicyNotice] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_tag_policy_notice_store() -> TagPolicyNoticeStore:
    return MemoryTagPolicyNoticeStore(items={}, order=[])


@dataclass
class CachedTagPolicyNoticeStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryTagPolicyNoticeStore
    entries: dict[str, TagPolicyNotice]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> TagPolicyNotice | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> TagPolicyNotice | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: TagPolicyNotice) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[TagPolicyNotice]:
        return self.inner.list()


def new_cached_tag_policy_notice_store(
    inner: MemoryTagPolicyNoticeStore,
    ttl: int,
    clock: Clock,
) -> TagPolicyNoticeStore:
    return CachedTagPolicyNoticeStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class TagPolicyNoticeQuery:
    """Selects tag policy notices. Empty fields match all."""

    country: str
    min_score: float
    statuses: list[str]
    limit: int

    def matches(self, item: TagPolicyNotice) -> bool:
        if self.country != "" and normalize(item.country) != normalize(self.country):
            return False
        if item.score < self.min_score:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[TagPolicyNotice]) -> list[TagPolicyNotice]:
        matched: list[TagPolicyNotice] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_tag_policy_notices(store: TagPolicyNoticeStore, query: TagPolicyNoticeQuery) -> list[TagPolicyNotice]:
    return query.apply(store.list())


class TagPolicyNoticeFactor(Protocol):
    """One step of the tag policy notice calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: TagPolicyNotice, value: float) -> float: ...


@dataclass
class TagPolicyNoticeCostOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus cost times {self.weight}"

    def adjust(self, item: TagPolicyNotice, value: float) -> float:
        return value + item.cost * self.weight


@dataclass
class CountryTagPolicyNoticeAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by country"

    def adjust(self, item: TagPolicyNotice, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class CapTagPolicyNoticeAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: TagPolicyNotice, value: float) -> float:
        return min(value, self.cap)


@dataclass
class TagPolicyNoticeEngine:
    """Runs the tag policy notice steps in order and keeps a trace of each."""

    steps: list[TagPolicyNoticeFactor]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: TagPolicyNotice) -> float:
        current = item.projected_load()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[TagPolicyNotice]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_tag_policy_notice_engine() -> TagPolicyNoticeEngine:
    return TagPolicyNoticeEngine(
        steps=[TagPolicyNoticeCostOffsetAdjuster(weight=1.7), CountryTagPolicyNoticeAdjuster(factors={"west": 0.87}), CapTagPolicyNoticeAdjuster(cap=42078.0)],
        trace=[],
        floor=4.7,
        ceiling=89090.5,
    )


@dataclass
class TagPolicyNoticeManager:
    """Moves tag policy notices through their life cycle and keeps a journal of what it did."""

    store: TagPolicyNoticeStore
    validator: TagPolicyNoticeValidator
    clock: Clock
    journal: list[str]
    engine: TagPolicyNoticeEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def start(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"tag policy notice {code} not found")
        self.validator.require_valid(item)
        item.move_to(TagPolicyNoticeStatus.SCHEDULED)
        self.store.save(item)
        self._note(f"{code} is scheduled")

    def finish(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"tag policy notice {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(TagPolicyNoticeStatus.CANCELLED)
        self.store.save(item)
        self._note(f"{code} is cancelled: {reason}")

    def score(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"tag policy notice {code} not found")
        result = self.engine.evaluate(item)
        self._note(f"{code} evaluated at {result}")
        return result

    def audit(self, cutoff: int) -> int:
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


def new_tag_policy_notice_manager(store: TagPolicyNoticeStore, clock: Clock) -> TagPolicyNoticeManager:
    return TagPolicyNoticeManager(
        store=store,
        validator=default_tag_policy_notice_validator(),
        clock=clock,
        journal=[],
        engine=default_tag_policy_notice_engine(),
    )


def tag_policy_notice_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    # No grace period.
    return span // 3600


def normalize_tag_policy_notice_code(code: str) -> str:
    """Puts a tag policy notice code in its canonical TPN- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("TPN-"):
        return clean
    return f"TPN-{clean.replace(' ', '-')}"


def summarize_glossary_term_plans_for_notice(items: list[GlossaryTermPlan]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.measured_value()
    return totals


def derive_tag_policy_notices_from_plan(items: list[GlossaryTermPlan]) -> list[TagPolicyNotice]:
    out: list[TagPolicyNotice] = []
    for item in items:
        derived = new_tag_policy_notice(item.code + "-plan", item.display_label())
        out.append(derived)
    return out


def classify_tag_policy_notice(item: TagPolicyNotice) -> float:
    return glossary_term_plan_weight(5, True)

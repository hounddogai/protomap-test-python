"""Topic audits: the record, its validation rules, stores, calculation, views, policies, and what it derives from other
records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.streaming.dead_letter.rule.dead_letter_assignment import DeadLetterAssignment
from acme_data.domains.streaming.dead_letter.rule.dead_letter_tier import dead_letter_tier_weight
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take, unique_strings
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp, clamp_float, round_to
from acme_data.kit.text import normalize


class TopicAuditStatus(StrEnum):
    """Where a topic audit is in its life cycle."""

    PROPOSED = "proposed"
    APPROVED = "approved"
    REJECTED = "rejected"
    WITHDRAWN = "withdrawn"


@dataclass
class TopicAudit:
    """The record of a topic audit and its current status."""

    code: str
    name: str
    ceiling: float
    accuracy: float
    model_id: str
    window_days: int
    column: str
    feature_name: str
    cost: float
    status: TopicAuditStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case TopicAuditStatus.WITHDRAWN:
                return True
        return False

    def can_move_to(self, next_: TopicAuditStatus) -> bool:
        match self.status:
            case TopicAuditStatus.PROPOSED:
                match next_:
                    case TopicAuditStatus.APPROVED:
                        return True
                return False
            case TopicAuditStatus.APPROVED:
                return next_ == TopicAuditStatus.REJECTED
            case TopicAuditStatus.REJECTED:
                match next_:
                    case TopicAuditStatus.WITHDRAWN:
                        return True
                return False
        return False

    def move_to(self, next_: TopicAuditStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"topic audit {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code} [{self.name}]"

    def effective_total(self) -> float:
        return round(self.ceiling - self.accuracy, 2)

    def copy(self) -> TopicAudit:
        return TopicAudit(
            code=self.code,
            name=self.name,
            ceiling=self.ceiling,
            accuracy=self.accuracy,
            model_id=self.model_id,
            window_days=self.window_days,
            column=self.column,
            feature_name=self.feature_name,
            cost=self.cost,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.name)


def new_topic_audit(code: str, name: str) -> TopicAudit:
    """Starts a topic audit in status proposed."""
    return TopicAudit(
        code=code,
        name=name,
        ceiling=0.0,
        accuracy=0.0,
        model_id="",
        window_days=0,
        column="",
        feature_name="",
        cost=0.0,
        status=TopicAuditStatus.PROPOSED,
    )


class TopicAuditRule(Protocol):
    """A rule a topic audit must pass. Check returns its problems, or none."""

    def check(self, item: TopicAudit) -> list[str]: ...


@dataclass
class TopicAuditCeilingRangeRule:
    min: float
    max: float

    def check(self, item: TopicAudit) -> list[str]:
        value = item.ceiling
        if value < self.min or value > self.max:
            return [f"ceiling {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class TopicAuditCostRangeRule:
    min: float
    max: float

    def check(self, item: TopicAudit) -> list[str]:
        value = item.cost
        problems: list[str] = []
        if value < self.min:
            problems.append(f"cost {value} is below {self.min}")
        if value > self.max:
            problems.append(f"cost {value} is above {self.max}")
        return problems


@dataclass
class TopicAuditRequiredColumnRule:
    message: str

    def check(self, item: TopicAudit) -> list[str]:
        if item.column.strip() == "":
            return [self.message]
        return []


@dataclass
class TopicAuditRequiredModelIdRule:
    message: str

    def check(self, item: TopicAudit) -> list[str]:
        if item.model_id.strip() == "":
            return [self.message]
        return []


@dataclass
class TopicAuditValidator:
    """Runs every rule of a topic audit."""

    rules: list[TopicAuditRule]

    def validate(self, item: TopicAudit) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: TopicAudit) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[TopicAudit]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_topic_audit_validator() -> TopicAuditValidator:
    return TopicAuditValidator(
        rules=[TopicAuditCeilingRangeRule(min=3.8, max=3922.5), TopicAuditCostRangeRule(min=4.5, max=3106.5), TopicAuditRequiredColumnRule(message="topic audit needs an entry"), TopicAuditRequiredModelIdRule(message="topic audit needs this field")],
    )


class TopicAuditStore(Protocol):
    """Keeps topic audits by code."""

    def find(self, code: str) -> TopicAudit | None: ...

    def save(self, item: TopicAudit) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[TopicAudit]: ...


@dataclass
class MemoryTopicAuditStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, TopicAudit]
    order: list[str]

    def find(self, code: str) -> TopicAudit | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: TopicAudit) -> None:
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

    def list(self) -> list[TopicAudit]:
        out: list[TopicAudit] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_topic_audit_store() -> TopicAuditStore:
    return MemoryTopicAuditStore(items={}, order=[])


@dataclass
class CachedTopicAuditStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryTopicAuditStore
    entries: dict[str, TopicAudit]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> TopicAudit | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> TopicAudit | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: TopicAudit) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[TopicAudit]:
        return self.inner.list()


def new_cached_topic_audit_store(inner: MemoryTopicAuditStore, ttl: int, clock: Clock) -> TopicAuditStore:
    return CachedTopicAuditStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class TopicAuditQuery:
    """Selects topic audits. Empty fields match all."""

    name: str
    min_ceiling: float
    statuses: list[str]
    limit: int

    def matches(self, item: TopicAudit) -> bool:
        if self.name != "" and normalize(item.name) != normalize(self.name):
            return False
        if item.ceiling < self.min_ceiling:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[TopicAudit]) -> list[TopicAudit]:
        matched: list[TopicAudit] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_topic_audits(store: TopicAuditStore, query: TopicAuditQuery) -> list[TopicAudit]:
    return query.apply(store.list())


class TopicAuditModifier(Protocol):
    """One step of the topic audit calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: TopicAudit, value: float) -> float: ...


@dataclass
class PercentTopicAuditAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: TopicAudit, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class MinimumTopicAuditAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: TopicAudit, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class TopicAuditCostOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus cost times {self.weight}"

    def adjust(self, item: TopicAudit, value: float) -> float:
        return value + item.cost * self.weight


@dataclass
class FlaggedTopicAuditAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: TopicAudit, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class TopicAuditEngine:
    """Runs the topic audit steps in order and keeps a trace of each."""

    steps: list[TopicAuditModifier]
    trace: list[str]
    floor: float
    ceiling: float

    def run(self, item: TopicAudit) -> float:
        current = item.effective_total()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[TopicAudit]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.run(item)
        return results


def default_topic_audit_engine(flags: Registry) -> TopicAuditEngine:
    return TopicAuditEngine(
        steps=[PercentTopicAuditAdjuster(percent=-5.2), MinimumTopicAuditAdjuster(minimum=5.0), TopicAuditCostOffsetAdjuster(weight=0.56), FlaggedTopicAuditAdjuster(flags=flags, flag="topic-audit-default", percent=6.6)],
        trace=[],
        floor=0.4,
        ceiling=55575.2,
    )


@dataclass
class TopicAuditView:
    """How screens and exports show a topic audit."""

    code_text: str
    name: str
    ceiling: str
    accuracy: str
    model_id: str
    window_days: str
    column: str
    feature_name: str
    cost_text: str
    status_label: str


def to_topic_audit_view(item: TopicAudit) -> TopicAuditView:
    return TopicAuditView(
        code_text=item.code,
        name=item.name,
        ceiling=format(item.ceiling, ".2f"),
        accuracy=format(item.accuracy, ".2f"),
        model_id=item.model_id,
        window_days=str(item.window_days),
        column=item.column,
        feature_name=item.feature_name,
        cost_text=format(item.cost, ".2f"),
        status_label=f"{item.status}".upper(),
    )


def to_topic_audit_views(items: list[TopicAudit]) -> list[TopicAuditView]:
    views: list[TopicAuditView] = []
    for item in items:
        views.append(to_topic_audit_view(item))
    return views


def sum_topic_audit_view(view: TopicAuditView) -> float:
    parsed_ceiling = float(view.ceiling)
    parsed_accuracy = float(view.accuracy)
    parsed_window_days = int(view.window_days)
    return parsed_ceiling + parsed_accuracy + float(parsed_window_days)


def topic_audit_bucket(value: float) -> str:
    lower = round_to(value - 2.5, 5.0)
    return f"{lower}-{lower + 5.0}"


def topic_audit_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 10)) * 1.83
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def merge_topic_audit_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def summarize_dead_letter_assignments_for_audit(items: list[DeadLetterAssignment]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.weighted_total()
    return totals


def derive_topic_audits_from_assignment(items: list[DeadLetterAssignment]) -> list[TopicAudit]:
    out: list[TopicAudit] = []
    for item in items:
        derived = new_topic_audit(item.code + "-draft", item.label())
        out.append(derived)
    return out


def resolve_topic_audit(item: TopicAudit) -> float:
    return dead_letter_tier_weight(3, True)

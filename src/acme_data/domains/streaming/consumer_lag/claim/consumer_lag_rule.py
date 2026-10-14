"""Consumer lag rules: the record, its validation rules, stores, views, workflow, policies, and what it derives from
other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.streaming.topic.segment.topic_schedule import TopicSchedule, topic_schedule_bucket
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.numbers import round_to
from acme_data.kit.text import normalize


class ConsumerLagRuleStatus(StrEnum):
    """Where a consumer lag rule is in its life cycle."""

    OPEN = "open"
    IN_REVIEW = "in_review"
    RESOLVED = "resolved"
    REOPENED = "reopened"
    ARCHIVED = "archived"


@dataclass
class ConsumerLagRule:
    """The record of a consumer lag rule and its current status."""

    code: str
    title: str
    threshold: float
    version: int
    channel: str
    row_count: int
    status: ConsumerLagRuleStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ConsumerLagRuleStatus.ARCHIVED:
                return True
        return False

    def can_move_to(self, next_: ConsumerLagRuleStatus) -> bool:
        match self.status:
            case ConsumerLagRuleStatus.OPEN:
                match next_:
                    case ConsumerLagRuleStatus.IN_REVIEW:
                        return True
                return False
            case ConsumerLagRuleStatus.IN_REVIEW:
                return next_ == ConsumerLagRuleStatus.ARCHIVED
            case ConsumerLagRuleStatus.RESOLVED:
                match next_:
                    case ConsumerLagRuleStatus.REOPENED:
                        return True
                return False
            case ConsumerLagRuleStatus.REOPENED:
                match next_:
                    case ConsumerLagRuleStatus.ARCHIVED:
                        return True
                return False
        return False

    def move_to(self, next_: ConsumerLagRuleStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"consumer lag rule {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.version += 1

    def label(self) -> str:
        return f"{self.code} / {self.title}"

    def projected_total(self) -> float:
        return round(float(self.row_count) + float(self.version), 2)

    def copy(self) -> ConsumerLagRule:
        return ConsumerLagRule(
            code=self.code,
            title=self.title,
            threshold=self.threshold,
            version=self.version,
            channel=self.channel,
            row_count=self.row_count,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.channel)


def new_consumer_lag_rule(code: str, title: str) -> ConsumerLagRule:
    """Starts a consumer lag rule in status open."""
    return ConsumerLagRule(
        code=code,
        title=title,
        threshold=0.0,
        version=0,
        channel="",
        row_count=0,
        status=ConsumerLagRuleStatus.OPEN,
    )


class ConsumerLagRuleRule(Protocol):
    """A rule a consumer lag rule must pass. Check returns its problems, or none."""

    def check(self, item: ConsumerLagRule) -> list[str]: ...


@dataclass
class ConsumerLagRuleRequiredTitleRule:
    message: str

    def check(self, item: ConsumerLagRule) -> list[str]:
        if item.title.strip() == "":
            return [self.message]
        return []


@dataclass
class ConsumerLagRuleTitleLengthRule:
    max_length: int

    def check(self, item: ConsumerLagRule) -> list[str]:
        size = len(item.title)
        if size > self.max_length:
            return [f"title is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ConsumerLagRuleChannelLengthRule:
    max_length: int

    def check(self, item: ConsumerLagRule) -> list[str]:
        size = len(item.channel)
        if size > self.max_length:
            return [f"channel is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ConsumerLagRuleRequiredChannelRule:
    message: str

    def check(self, item: ConsumerLagRule) -> list[str]:
        if item.channel.strip() == "":
            return [self.message]
        return []


@dataclass
class ConsumerLagRuleThresholdRangeRule:
    min: float
    max: float

    def check(self, item: ConsumerLagRule) -> list[str]:
        value = item.threshold
        problems: list[str] = []
        if value < self.min:
            problems.append(f"threshold {value} is below {self.min}")
        if value > self.max:
            problems.append(f"threshold {value} is above {self.max}")
        return problems


@dataclass
class ConsumerLagRuleValidator:
    """Runs every rule of a consumer lag rule."""

    rules: list[ConsumerLagRuleRule]

    def validate(self, item: ConsumerLagRule) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: ConsumerLagRule) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[ConsumerLagRule]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_consumer_lag_rule_validator() -> ConsumerLagRuleValidator:
    return ConsumerLagRuleValidator(
        rules=[ConsumerLagRuleRequiredTitleRule(message="consumer lag rule needs a value"), ConsumerLagRuleTitleLengthRule(max_length=32), ConsumerLagRuleChannelLengthRule(max_length=3600), ConsumerLagRuleRequiredChannelRule(message="consumer lag rule needs this field"), ConsumerLagRuleThresholdRangeRule(min=5.6, max=4659.6)],
    )


class ConsumerLagRuleStore(Protocol):
    """Keeps consumer lag rules by code."""

    def find(self, code: str) -> ConsumerLagRule | None: ...

    def save(self, item: ConsumerLagRule) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[ConsumerLagRule]: ...


@dataclass
class MemoryConsumerLagRuleStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, ConsumerLagRule]
    order: list[str]

    def find(self, code: str) -> ConsumerLagRule | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: ConsumerLagRule) -> None:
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

    def list(self) -> list[ConsumerLagRule]:
        out: list[ConsumerLagRule] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_consumer_lag_rule_store() -> ConsumerLagRuleStore:
    return MemoryConsumerLagRuleStore(items={}, order=[])


@dataclass
class CachedConsumerLagRuleStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryConsumerLagRuleStore
    entries: dict[str, ConsumerLagRule]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> ConsumerLagRule | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> ConsumerLagRule | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: ConsumerLagRule) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[ConsumerLagRule]:
        return self.inner.list()


def new_cached_consumer_lag_rule_store(
    inner: MemoryConsumerLagRuleStore,
    ttl: int,
    clock: Clock,
) -> ConsumerLagRuleStore:
    return CachedConsumerLagRuleStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class ConsumerLagRuleQuery:
    """Selects consumer lag rules. Empty fields match all."""

    channel: str
    min_row_count: int
    statuses: list[str]
    limit: int

    def matches(self, item: ConsumerLagRule) -> bool:
        if self.channel != "" and normalize(item.channel) != normalize(self.channel):
            return False
        if item.row_count < self.min_row_count:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[ConsumerLagRule]) -> list[ConsumerLagRule]:
        matched: list[ConsumerLagRule] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_consumer_lag_rules(store: ConsumerLagRuleStore, query: ConsumerLagRuleQuery) -> list[ConsumerLagRule]:
    return query.apply(store.list())


@dataclass
class ConsumerLagRuleView:
    """How screens and exports show a consumer lag rule."""

    code: str
    title_text: str
    threshold: str
    version: str
    channel_text: str
    row_count: str
    status_label: str


def to_consumer_lag_rule_view(item: ConsumerLagRule) -> ConsumerLagRuleView:
    return ConsumerLagRuleView(
        code=item.code,
        title_text=item.title,
        threshold=format(item.threshold, ".2f"),
        version=str(item.version),
        channel_text=item.channel,
        row_count=str(item.row_count),
        status_label=f"{item.status}".upper(),
    )


def to_consumer_lag_rule_views(items: list[ConsumerLagRule]) -> list[ConsumerLagRuleView]:
    views: list[ConsumerLagRuleView] = []
    for item in items:
        views.append(to_consumer_lag_rule_view(item))
    return views


def sum_consumer_lag_rule_view(view: ConsumerLagRuleView) -> float:
    parsed_threshold = float(view.threshold)
    parsed_version = int(view.version)
    parsed_row_count = int(view.row_count)
    return parsed_threshold + float(parsed_version) + float(parsed_row_count)


@dataclass
class ConsumerLagRuleWorkflow:
    """Moves consumer lag rules through their life cycle and keeps a journal of what it did."""

    store: ConsumerLagRuleStore
    validator: ConsumerLagRuleValidator
    clock: Clock
    journal: list[str]

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def advance(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"consumer lag rule {code} not found")
        self.validator.require_valid(item)
        item.move_to(ConsumerLagRuleStatus.IN_REVIEW)
        self.store.save(item)
        self._note(f"{code} is in review")

    def complete(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"consumer lag rule {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(ConsumerLagRuleStatus.ARCHIVED)
        self.store.save(item)
        self._note(f"{code} is archived: {reason}")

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


def new_consumer_lag_rule_workflow(store: ConsumerLagRuleStore, clock: Clock) -> ConsumerLagRuleWorkflow:
    return ConsumerLagRuleWorkflow(
        store=store,
        validator=default_consumer_lag_rule_validator(),
        clock=clock,
        journal=[],
    )


def consumer_lag_rule_bucket(value: float) -> str:
    lower = round_to(value - 50.0, 100.0)
    return f"{lower}-{lower + 100.0}"


def classify_consumer_lag_rule(score: float) -> str:
    """Names the band a consumer lag rule score falls in."""
    if score < 1.4:
        return "low"
    if score < 7.2:
        return "minimal"
    if score < 84.3:
        return "critical"
    return "elevated"


def summarize_topic_schedules_for_rule(items: list[TopicSchedule]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.weighted_exposure()
    return totals


def derive_consumer_lag_rules_from_schedule(items: list[TopicSchedule]) -> list[ConsumerLagRule]:
    out: list[ConsumerLagRule] = []
    for item in items:
        derived = new_consumer_lag_rule(item.code + "-copy", item.label())
        out.append(derived)
    return out


def plan_consumer_lag_rule(item: ConsumerLagRule) -> str:
    return topic_schedule_bucket(item.projected_total())

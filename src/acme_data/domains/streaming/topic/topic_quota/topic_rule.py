"""Topic rules: the record, its validation rules, stores, views, workflow, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take, unique_strings
from acme_data.kit.numbers import clamp
from acme_data.kit.text import normalize, truncate


class TopicRuleStatus(StrEnum):
    """Where a topic rule is in its life cycle."""

    CREATED = "created"
    VALIDATED = "validated"
    PUBLISHED = "published"
    RETIRED = "retired"


@dataclass
class TopicRule:
    """One topic rule, with what the planners need to act on it."""

    code: str
    title: str
    sample_rate: float
    category: str
    row_count: int
    schema_version: int
    cost: float
    owner_team: str
    notes: str
    status: TopicRuleStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case TopicRuleStatus.RETIRED:
                return True
        return False

    def can_move_to(self, next_: TopicRuleStatus) -> bool:
        match self.status:
            case TopicRuleStatus.CREATED:
                return next_ == TopicRuleStatus.VALIDATED or next_ == TopicRuleStatus.RETIRED
            case TopicRuleStatus.VALIDATED:
                return next_ == TopicRuleStatus.PUBLISHED or next_ == TopicRuleStatus.RETIRED
            case TopicRuleStatus.PUBLISHED:
                return next_ == TopicRuleStatus.RETIRED
        return False

    def move_to(self, next_: TopicRuleStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"topic rule {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.schema_version += 1

    def label(self) -> str:
        return f"{'topic rule'} {self.code}"

    def projected_total(self) -> float:
        return round(float(self.row_count) + self.cost, 2)

    def copy(self) -> TopicRule:
        return TopicRule(
            code=self.code,
            title=self.title,
            sample_rate=self.sample_rate,
            category=self.category,
            row_count=self.row_count,
            schema_version=self.schema_version,
            cost=self.cost,
            owner_team=self.owner_team,
            notes=self.notes,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.category)


def new_topic_rule(code: str, title: str) -> TopicRule:
    """Starts a topic rule in status created."""
    return TopicRule(
        code=code,
        title=title,
        sample_rate=0.0,
        category="",
        row_count=0,
        schema_version=0,
        cost=0.0,
        owner_team="",
        notes="",
        status=TopicRuleStatus.CREATED,
    )


class TopicRuleRule(Protocol):
    """A rule a topic rule must pass. Check returns its problems, or none."""

    def check(self, item: TopicRule) -> list[str]: ...


@dataclass
class TopicRuleRequiredCodeRule:
    message: str

    def check(self, item: TopicRule) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class TopicRuleTitleLengthRule:
    max_length: int

    def check(self, item: TopicRule) -> list[str]:
        size = len(item.title)
        if size > self.max_length:
            return [f"title is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class TopicRuleSampleRateRangeRule:
    min: float
    max: float

    def check(self, item: TopicRule) -> list[str]:
        value = item.sample_rate
        problems: list[str] = []
        if value < self.min:
            problems.append(f"sample rate {value} is below {self.min}")
        if value > self.max:
            problems.append(f"sample rate {value} is above {self.max}")
        return problems


@dataclass
class TopicRuleRowCountRangeRule:
    min: int
    max: int

    def check(self, item: TopicRule) -> list[str]:
        value = item.row_count
        problems: list[str] = []
        if value < self.min:
            problems.append(f"row count {value} is below {self.min}")
        if value > self.max:
            problems.append(f"row count {value} is above {self.max}")
        return problems


@dataclass
class TopicRuleSchemaVersionRangeRule:
    min: int
    max: int

    def check(self, item: TopicRule) -> list[str]:
        value = item.schema_version
        problems: list[str] = []
        if value < self.min:
            problems.append(f"schema version {value} is below {self.min}")
        if value > self.max:
            problems.append(f"schema version {value} is above {self.max}")
        return problems


@dataclass
class TopicRuleValidator:
    """Runs every rule of a topic rule."""

    rules: list[TopicRuleRule]

    def validate(self, item: TopicRule) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: TopicRule) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[TopicRule]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_topic_rule_validator() -> TopicRuleValidator:
    return TopicRuleValidator(
        rules=[TopicRuleRequiredCodeRule(message="topic rule needs an entry"), TopicRuleTitleLengthRule(max_length=1000), TopicRuleSampleRateRangeRule(min=6.3, max=279.9), TopicRuleRowCountRangeRule(min=16, max=16), TopicRuleSchemaVersionRangeRule(min=255, max=3600)],
    )


class TopicRuleStore(Protocol):
    """Keeps topic rules by code."""

    def find(self, code: str) -> TopicRule | None: ...

    def save(self, item: TopicRule) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[TopicRule]: ...


@dataclass
class MemoryTopicRuleStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, TopicRule]
    order: list[str]

    def find(self, code: str) -> TopicRule | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: TopicRule) -> None:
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

    def list(self) -> list[TopicRule]:
        out: list[TopicRule] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_topic_rule_store() -> TopicRuleStore:
    return MemoryTopicRuleStore(items={}, order=[])


@dataclass
class CachedTopicRuleStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryTopicRuleStore
    entries: dict[str, TopicRule]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> TopicRule | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> TopicRule | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: TopicRule) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[TopicRule]:
        return self.inner.list()


def new_cached_topic_rule_store(inner: MemoryTopicRuleStore, ttl: int, clock: Clock) -> TopicRuleStore:
    return CachedTopicRuleStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class TopicRuleQuery:
    """Selects topic rules. Empty fields match all."""

    category: str
    min_schema_version: int
    statuses: list[str]
    limit: int

    def matches(self, item: TopicRule) -> bool:
        if self.category != "" and normalize(item.category) != normalize(self.category):
            return False
        if item.schema_version < self.min_schema_version:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[TopicRule]) -> list[TopicRule]:
        matched: list[TopicRule] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_topic_rules(store: TopicRuleStore, query: TopicRuleQuery) -> list[TopicRule]:
    return query.apply(store.list())


@dataclass
class TopicRuleView:
    """How screens and exports show a topic rule."""

    code: str
    title_text: str
    sample_rate_text: str
    category_text: str
    row_count: str
    schema_version: str
    cost: str
    owner_team: str
    notes: str
    status_label: str


def to_topic_rule_view(item: TopicRule) -> TopicRuleView:
    return TopicRuleView(
        code=truncate(item.code, 40),
        title_text=item.title,
        sample_rate_text=format(item.sample_rate, ".2f"),
        category_text=item.category,
        row_count=str(item.row_count),
        schema_version=str(item.schema_version),
        cost=format(item.cost, ".2f"),
        owner_team=item.owner_team,
        notes=truncate(item.notes, 80),
        status_label=f"{item.status}".upper(),
    )


def to_topic_rule_views(items: list[TopicRule]) -> list[TopicRuleView]:
    views: list[TopicRuleView] = []
    for item in items:
        views.append(to_topic_rule_view(item))
    return views


def sum_topic_rule_view(view: TopicRuleView) -> float:
    parsed_sample_rate = float(view.sample_rate_text)
    parsed_row_count = int(view.row_count)
    parsed_schema_version = int(view.schema_version)
    return parsed_sample_rate + float(parsed_row_count) + float(parsed_schema_version)


@dataclass
class TopicRuleWorkflow:
    """Moves topic rules through their life cycle and keeps a journal of what it did."""

    store: TopicRuleStore
    validator: TopicRuleValidator
    clock: Clock
    journal: list[str]

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def open(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"topic rule {code} not found")
        self.validator.require_valid(item)
        item.move_to(TopicRuleStatus.VALIDATED)
        self.store.save(item)
        self._note(f"{code} is validated")

    def close(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"topic rule {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(TopicRuleStatus.RETIRED)
        self.store.save(item)
        self._note(f"{code} is retired: {reason}")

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


def new_topic_rule_workflow(store: TopicRuleStore, clock: Clock) -> TopicRuleWorkflow:
    return TopicRuleWorkflow(store=store, validator=default_topic_rule_validator(), clock=clock, journal=[])


def merge_topic_rule_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def topic_rule_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 99)) * 2.07
    if not active:
        weight = weight / 2.0
    return round(weight, 2)

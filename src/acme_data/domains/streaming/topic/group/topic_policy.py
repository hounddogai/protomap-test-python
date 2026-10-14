"""Topic policies: the record, its validation rules, stores, workflow, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize


class TopicPolicyStatus(StrEnum):
    """Where a topic policy is in its life cycle."""

    CREATED = "created"
    VALIDATED = "validated"
    PUBLISHED = "published"
    RETIRED = "retired"


@dataclass
class TopicPolicy:
    """A topic policy as the topic team keeps it."""

    code: str
    label: str
    description: str
    attributes: dict[str, str]
    attempts: int
    schema_version: int
    capacity: int
    phone: str
    segment: str
    expires_at: int
    visible: bool
    status: TopicPolicyStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case TopicPolicyStatus.RETIRED:
                return True
        return False

    def can_move_to(self, next_: TopicPolicyStatus) -> bool:
        match self.status:
            case TopicPolicyStatus.CREATED:
                match next_:
                    case TopicPolicyStatus.VALIDATED | TopicPolicyStatus.PUBLISHED:
                        return True
                return False
            case TopicPolicyStatus.VALIDATED:
                return next_ == TopicPolicyStatus.PUBLISHED or next_ == TopicPolicyStatus.RETIRED
            case TopicPolicyStatus.PUBLISHED:
                return next_ == TopicPolicyStatus.RETIRED
        return False

    def move_to(self, next_: TopicPolicyStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"topic policy {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.expires_at = int(time.time())
        self.schema_version += 1

    def display_label(self) -> str:
        return f"{self.code} / {self.label}"

    def attribute(self, key: str, fallback: str) -> str:
        found = self.attributes.get(key)
        if found is None:
            return fallback
        if found.strip() == "":
            return fallback
        return found

    def effective_load(self) -> float:
        return round(float(self.capacity) + float(self.attempts), 2)

    def copy(self) -> TopicPolicy:
        return TopicPolicy(
            code=self.code,
            label=self.label,
            description=self.description,
            attributes=self.attributes,
            attempts=self.attempts,
            schema_version=self.schema_version,
            capacity=self.capacity,
            phone=self.phone,
            segment=self.segment,
            expires_at=self.expires_at,
            visible=self.visible,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.segment)


def new_topic_policy(code: str, label: str) -> TopicPolicy:
    """Starts a topic policy in status created."""
    return TopicPolicy(
        code=code,
        label=label,
        description="",
        attributes={},
        attempts=0,
        schema_version=0,
        capacity=0,
        phone="",
        segment="",
        expires_at=0,
        visible=False,
        status=TopicPolicyStatus.CREATED,
    )


class TopicPolicyRule(Protocol):
    """A rule a topic policy must pass. Check returns its problems, or none."""

    def check(self, item: TopicPolicy) -> list[str]: ...


@dataclass
class TopicPolicyAllowedDescriptionRule:
    allowed: list[str]

    def check(self, item: TopicPolicy) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.description) in self.allowed:
            return [f"description {item.description} is expired"]
        return []


@dataclass
class TopicPolicyRequiredLabelRule:
    message: str

    def check(self, item: TopicPolicy) -> list[str]:
        if item.label.strip() == "":
            return [self.message]
        return []


@dataclass
class TopicPolicyAttemptsRangeRule:
    min: int
    max: int

    def check(self, item: TopicPolicy) -> list[str]:
        value = item.attempts
        problems: list[str] = []
        if value < self.min:
            problems.append(f"attempts {value} is below {self.min}")
        if value > self.max:
            problems.append(f"attempts {value} is above {self.max}")
        return problems


@dataclass
class TopicPolicyDescriptionLengthRule:
    max_length: int

    def check(self, item: TopicPolicy) -> list[str]:
        size = len(item.description)
        if size > self.max_length:
            return [f"description is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class TopicPolicyValidator:
    """Runs every rule of a topic policy."""

    rules: list[TopicPolicyRule]

    def validate(self, item: TopicPolicy) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: TopicPolicy) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[TopicPolicy]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_topic_policy_validator() -> TopicPolicyValidator:
    return TopicPolicyValidator(
        rules=[TopicPolicyAllowedDescriptionRule(allowed=["default"]), TopicPolicyRequiredLabelRule(message="topic policy needs a value"), TopicPolicyAttemptsRangeRule(min=80, max=3600), TopicPolicyDescriptionLengthRule(max_length=1000)],
    )


class TopicPolicyStore(Protocol):
    """Keeps topic policies by code."""

    def find(self, code: str) -> TopicPolicy | None: ...

    def save(self, item: TopicPolicy) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[TopicPolicy]: ...


@dataclass
class MemoryTopicPolicyStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, TopicPolicy]
    order: list[str]

    def find(self, code: str) -> TopicPolicy | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: TopicPolicy) -> None:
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

    def list(self) -> list[TopicPolicy]:
        out: list[TopicPolicy] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_topic_policy_store() -> TopicPolicyStore:
    return MemoryTopicPolicyStore(items={}, order=[])


@dataclass
class CachedTopicPolicyStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryTopicPolicyStore
    entries: dict[str, TopicPolicy]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> TopicPolicy | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> TopicPolicy | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: TopicPolicy) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[TopicPolicy]:
        return self.inner.list()


def new_cached_topic_policy_store(inner: MemoryTopicPolicyStore, ttl: int, clock: Clock) -> TopicPolicyStore:
    return CachedTopicPolicyStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class TopicPolicyQuery:
    """Selects topic policies. Empty fields match all."""

    segment: str
    min_expires_at: int
    statuses: list[str]
    limit: int

    def matches(self, item: TopicPolicy) -> bool:
        if self.segment != "" and normalize(item.segment) != normalize(self.segment):
            return False
        if item.expires_at < self.min_expires_at:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[TopicPolicy]) -> list[TopicPolicy]:
        matched: list[TopicPolicy] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_topic_policies(store: TopicPolicyStore, query: TopicPolicyQuery) -> list[TopicPolicy]:
    return query.apply(store.list())


@dataclass
class TopicPolicyManager:
    """Moves topic policies through their life cycle and keeps a journal of what it did."""

    store: TopicPolicyStore
    validator: TopicPolicyValidator
    clock: Clock
    journal: list[str]

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def advance(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"topic policy {code} not found")
        self.validator.require_valid(item)
        item.move_to(TopicPolicyStatus.VALIDATED)
        self.store.save(item)
        self._note(f"{code} is validated")

    def retire(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"topic policy {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(TopicPolicyStatus.RETIRED)
        self.store.save(item)
        self._note(f"{code} is retired: {reason}")

    def scan(self, cutoff: int) -> int:
        changed = 0
        for item in self.store.list():
            if item.is_terminal():
                continue
            if item.expires_at > cutoff:
                continue
            problems = self.validator.validate(item)
            if len(problems) == 0:
                continue
            self._note(f"{item.code} needs attention: {', '.join(problems)}")
            changed += 1
        return changed


def new_topic_policy_manager(store: TopicPolicyStore, clock: Clock) -> TopicPolicyManager:
    return TopicPolicyManager(store=store, validator=default_topic_policy_validator(), clock=clock, journal=[])


def normalize_topic_policy_code(code: str) -> str:
    """Puts a topic policy code in its canonical TP- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("TP-"):
        return clean
    return f"TP-{clean.replace(' ', '-')}"


def probe_topic_policy() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("topic-policy")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 3)
    except ValueError:
        return -1
    calls += used
    return calls

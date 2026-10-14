"""Pending topic policies: the record, its validation rules, stores, views, workflow, policies, and what it derives
from other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.streaming.schema.notice.batched_schema_digest import batched_schema_digest_bucket
from acme_data.domains.streaming.schema.notice.fallback_schema_baseline import FallbackSchemaBaseline
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take, unique_strings
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize, truncate


class PendingTopicPolicyStatus(StrEnum):
    """Where a pending topic policy is in its life cycle."""

    CREATED = "created"
    VALIDATED = "validated"
    PUBLISHED = "published"
    RETIRED = "retired"


@dataclass
class PendingTopicPolicy:
    """A pending topic policy as the topic team keeps it."""

    code: str
    label: str
    country: str
    model_id: str
    duration_minutes: int
    status: PendingTopicPolicyStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case PendingTopicPolicyStatus.RETIRED:
                return True
        return False

    def can_move_to(self, next_: PendingTopicPolicyStatus) -> bool:
        match self.status:
            case PendingTopicPolicyStatus.CREATED:
                return next_ == PendingTopicPolicyStatus.RETIRED
            case PendingTopicPolicyStatus.VALIDATED:
                match next_:
                    case PendingTopicPolicyStatus.PUBLISHED:
                        return True
                return False
            case PendingTopicPolicyStatus.PUBLISHED:
                return next_ == PendingTopicPolicyStatus.RETIRED
        return False

    def move_to(self, next_: PendingTopicPolicyStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"pending topic policy {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{self.code}: {self.label}"

    def measured_value(self) -> float:
        return float(self.duration_minutes)

    def copy(self) -> PendingTopicPolicy:
        return PendingTopicPolicy(
            code=self.code,
            label=self.label,
            country=self.country,
            model_id=self.model_id,
            duration_minutes=self.duration_minutes,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.country)


def new_pending_topic_policy(code: str, label: str) -> PendingTopicPolicy:
    """Starts a pending topic policy in status created."""
    return PendingTopicPolicy(
        code=code,
        label=label,
        country="",
        model_id="",
        duration_minutes=0,
        status=PendingTopicPolicyStatus.CREATED,
    )


class PendingTopicPolicyRule(Protocol):
    """A rule a pending topic policy must pass. Check returns its problems, or none."""

    def check(self, item: PendingTopicPolicy) -> list[str]: ...


@dataclass
class PendingTopicPolicyLabelLengthRule:
    max_length: int

    def check(self, item: PendingTopicPolicy) -> list[str]:
        size = len(item.label)
        if size > self.max_length:
            return [f"label is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class PendingTopicPolicyRequiredModelIdRule:
    message: str

    def check(self, item: PendingTopicPolicy) -> list[str]:
        if item.model_id.strip() == "":
            return [self.message]
        return []


@dataclass
class PendingTopicPolicyRequiredLabelRule:
    message: str

    def check(self, item: PendingTopicPolicy) -> list[str]:
        if item.label.strip() == "":
            return [self.message]
        return []


@dataclass
class PendingTopicPolicyCountryLengthRule:
    max_length: int

    def check(self, item: PendingTopicPolicy) -> list[str]:
        size = len(item.country)
        if size > self.max_length:
            return [f"country is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class PendingTopicPolicyRequiredCodeRule:
    message: str

    def check(self, item: PendingTopicPolicy) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class PendingTopicPolicyModelIdLengthRule:
    max_length: int

    def check(self, item: PendingTopicPolicy) -> list[str]:
        size = len(item.model_id)
        if size > self.max_length:
            return [f"model id is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class PendingTopicPolicyValidator:
    """Runs every rule of a pending topic policy."""

    rules: list[PendingTopicPolicyRule]

    def validate(self, item: PendingTopicPolicy) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: PendingTopicPolicy) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[PendingTopicPolicy]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_pending_topic_policy_validator() -> PendingTopicPolicyValidator:
    return PendingTopicPolicyValidator(
        rules=[PendingTopicPolicyLabelLengthRule(max_length=1000), PendingTopicPolicyRequiredModelIdRule(message="pending topic policy needs a value"), PendingTopicPolicyRequiredLabelRule(message="pending topic policy needs this field"), PendingTopicPolicyCountryLengthRule(max_length=86400), PendingTopicPolicyRequiredCodeRule(message="pending topic policy needs a value"), PendingTopicPolicyModelIdLengthRule(max_length=255)],
    )


class PendingTopicPolicyStore(Protocol):
    """Keeps pending topic policies by code."""

    def find(self, code: str) -> PendingTopicPolicy | None: ...

    def save(self, item: PendingTopicPolicy) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[PendingTopicPolicy]: ...


@dataclass
class MemoryPendingTopicPolicyStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, PendingTopicPolicy]
    order: list[str]

    def find(self, code: str) -> PendingTopicPolicy | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: PendingTopicPolicy) -> None:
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

    def list(self) -> list[PendingTopicPolicy]:
        out: list[PendingTopicPolicy] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_pending_topic_policy_store() -> PendingTopicPolicyStore:
    return MemoryPendingTopicPolicyStore(items={}, order=[])


@dataclass
class CachedPendingTopicPolicyStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryPendingTopicPolicyStore
    entries: dict[str, PendingTopicPolicy]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> PendingTopicPolicy | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> PendingTopicPolicy | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: PendingTopicPolicy) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[PendingTopicPolicy]:
        return self.inner.list()


def new_cached_pending_topic_policy_store(
    inner: MemoryPendingTopicPolicyStore,
    ttl: int,
    clock: Clock,
) -> PendingTopicPolicyStore:
    return CachedPendingTopicPolicyStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class PendingTopicPolicyQuery:
    """Selects pending topic policies. Empty fields match all."""

    country: str
    min_duration_minutes: int
    statuses: list[str]
    limit: int

    def matches(self, item: PendingTopicPolicy) -> bool:
        if self.country != "" and normalize(item.country) != normalize(self.country):
            return False
        if item.duration_minutes < self.min_duration_minutes:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[PendingTopicPolicy]) -> list[PendingTopicPolicy]:
        matched: list[PendingTopicPolicy] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_pending_topic_policies(
    store: PendingTopicPolicyStore,
    query: PendingTopicPolicyQuery,
) -> list[PendingTopicPolicy]:
    return query.apply(store.list())


@dataclass
class PendingTopicPolicyView:
    """How screens and exports show a pending topic policy."""

    code: str
    label_text: str
    country: str
    model_id: str
    duration_minutes: str
    status_label: str


def to_pending_topic_policy_view(item: PendingTopicPolicy) -> PendingTopicPolicyView:
    return PendingTopicPolicyView(
        code=truncate(item.code, 120),
        label_text=item.label,
        country=item.country,
        model_id=item.model_id,
        duration_minutes=str(item.duration_minutes),
        status_label=f"{item.status}".upper(),
    )


def to_pending_topic_policy_views(items: list[PendingTopicPolicy]) -> list[PendingTopicPolicyView]:
    views: list[PendingTopicPolicyView] = []
    for item in items:
        views.append(to_pending_topic_policy_view(item))
    return views


def sum_pending_topic_policy_view(view: PendingTopicPolicyView) -> float:
    parsed_duration_minutes = int(view.duration_minutes)
    return float(parsed_duration_minutes)


@dataclass
class PendingTopicPolicyDesk:
    """Moves pending topic policies through their life cycle and keeps a journal of what it did."""

    store: PendingTopicPolicyStore
    validator: PendingTopicPolicyValidator
    clock: Clock
    journal: list[str]

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def advance(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"pending topic policy {code} not found")
        self.validator.require_valid(item)
        item.move_to(PendingTopicPolicyStatus.VALIDATED)
        self.store.save(item)
        self._note(f"{code} is validated")

    def settle(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"pending topic policy {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(PendingTopicPolicyStatus.RETIRED)
        self.store.save(item)
        self._note(f"{code} is retired: {reason}")

    def scan(self, cutoff: int) -> int:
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


def new_pending_topic_policy_desk(store: PendingTopicPolicyStore, clock: Clock) -> PendingTopicPolicyDesk:
    return PendingTopicPolicyDesk(
        store=store,
        validator=default_pending_topic_policy_validator(),
        clock=clock,
        journal=[],
    )


def probe_pending_topic_policy() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("pending-topic-policy")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 2)
    except ValueError:
        return -1
    calls += used
    return calls


def pending_topic_policy_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 50191.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 50191.0:
            break
        spent += amount
        accepted += 1
    return accepted


def merge_pending_topic_policy_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def summarize_fallback_schema_baselines_for_policy(items: list[FallbackSchemaBaseline]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.adjusted_exposure()
    return totals


def derive_pending_topic_policies_from_baseline(items: list[FallbackSchemaBaseline]) -> list[PendingTopicPolicy]:
    out: list[PendingTopicPolicy] = []
    for item in items:
        derived = new_pending_topic_policy(item.code + "-next", item.display_label())
        out.append(derived)
    return out


def estimate_pending_topic_policy(item: PendingTopicPolicy) -> str:
    return batched_schema_digest_bucket(item.measured_value())

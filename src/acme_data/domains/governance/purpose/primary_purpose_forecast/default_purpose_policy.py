"""Default purpose policies: the record, its validation rules, stores, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize


class DefaultPurposePolicyStatus(StrEnum):
    """Where a default purpose policy is in its life cycle."""

    OPEN = "open"
    IN_REVIEW = "in_review"
    RESOLVED = "resolved"
    REOPENED = "reopened"
    ARCHIVED = "archived"


@dataclass
class DefaultPurposePolicy:
    """One default purpose policy, with what the planners need to act on it."""

    code: str
    label: str
    revision: int
    limit: int
    archived: bool
    status: DefaultPurposePolicyStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case DefaultPurposePolicyStatus.ARCHIVED:
                return True
        return False

    def can_move_to(self, next_: DefaultPurposePolicyStatus) -> bool:
        match self.status:
            case DefaultPurposePolicyStatus.OPEN:
                match next_:
                    case DefaultPurposePolicyStatus.RESOLVED | DefaultPurposePolicyStatus.REOPENED:
                        return True
                return False
            case DefaultPurposePolicyStatus.IN_REVIEW:
                return next_ == DefaultPurposePolicyStatus.REOPENED or next_ == DefaultPurposePolicyStatus.ARCHIVED
            case DefaultPurposePolicyStatus.RESOLVED:
                match next_:
                    case DefaultPurposePolicyStatus.ARCHIVED:
                        return True
                return False
            case DefaultPurposePolicyStatus.REOPENED:
                return next_ == DefaultPurposePolicyStatus.ARCHIVED
        return False

    def move_to(self, next_: DefaultPurposePolicyStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"default purpose policy {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.revision += 1

    def display_label(self) -> str:
        return f"{'default purpose policy'} {self.code}"

    def net_load(self) -> float:
        return round(float(self.revision) - float(self.limit), 2)

    def copy(self) -> DefaultPurposePolicy:
        return DefaultPurposePolicy(
            code=self.code,
            label=self.label,
            revision=self.revision,
            limit=self.limit,
            archived=self.archived,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.label)


def new_default_purpose_policy(code: str, label: str) -> DefaultPurposePolicy:
    """Starts a default purpose policy in status open."""
    return DefaultPurposePolicy(
        code=code,
        label=label,
        revision=0,
        limit=0,
        archived=False,
        status=DefaultPurposePolicyStatus.OPEN,
    )


class DefaultPurposePolicyRule(Protocol):
    """A rule a default purpose policy must pass. Check returns its problems, or none."""

    def check(self, item: DefaultPurposePolicy) -> list[str]: ...


@dataclass
class DefaultPurposePolicyCodeLengthRule:
    max_length: int

    def check(self, item: DefaultPurposePolicy) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class DefaultPurposePolicyLabelLengthRule:
    max_length: int

    def check(self, item: DefaultPurposePolicy) -> list[str]:
        size = len(item.label)
        if size > self.max_length:
            return [f"label is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class DefaultPurposePolicyRequiredLabelRule:
    message: str

    def check(self, item: DefaultPurposePolicy) -> list[str]:
        if item.label.strip() == "":
            return [self.message]
        return []


@dataclass
class DefaultPurposePolicyLimitRangeRule:
    min: int
    max: int

    def check(self, item: DefaultPurposePolicy) -> list[str]:
        value = item.limit
        if value < self.min or value > self.max:
            return [f"limit {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class DefaultPurposePolicyArchivedGuardRule:
    limit: int

    def check(self, item: DefaultPurposePolicy) -> list[str]:
        if item.archived and item.revision > self.limit:
            return [f"revision {item.revision} exceeds {self.limit} while archived"]
        return []


@dataclass
class DefaultPurposePolicyRevisionRangeRule:
    min: int
    max: int

    def check(self, item: DefaultPurposePolicy) -> list[str]:
        value = item.revision
        if value < self.min or value > self.max:
            return [f"revision {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class DefaultPurposePolicyValidator:
    """Runs every rule of a default purpose policy."""

    rules: list[DefaultPurposePolicyRule]

    def validate(self, item: DefaultPurposePolicy) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: DefaultPurposePolicy) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[DefaultPurposePolicy]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_default_purpose_policy_validator() -> DefaultPurposePolicyValidator:
    return DefaultPurposePolicyValidator(
        rules=[DefaultPurposePolicyCodeLengthRule(max_length=120), DefaultPurposePolicyLabelLengthRule(max_length=80), DefaultPurposePolicyRequiredLabelRule(message="default purpose policy needs this field"), DefaultPurposePolicyLimitRangeRule(min=3600, max=3600), DefaultPurposePolicyArchivedGuardRule(limit=86400), DefaultPurposePolicyRevisionRangeRule(min=64, max=3600)],
    )


class DefaultPurposePolicyStore(Protocol):
    """Keeps default purpose policies by code."""

    def find(self, code: str) -> DefaultPurposePolicy | None: ...

    def save(self, item: DefaultPurposePolicy) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[DefaultPurposePolicy]: ...


@dataclass
class MemoryDefaultPurposePolicyStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, DefaultPurposePolicy]
    order: list[str]

    def find(self, code: str) -> DefaultPurposePolicy | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: DefaultPurposePolicy) -> None:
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

    def list(self) -> list[DefaultPurposePolicy]:
        out: list[DefaultPurposePolicy] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_default_purpose_policy_store() -> DefaultPurposePolicyStore:
    return MemoryDefaultPurposePolicyStore(items={}, order=[])


@dataclass
class CachedDefaultPurposePolicyStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryDefaultPurposePolicyStore
    entries: dict[str, DefaultPurposePolicy]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> DefaultPurposePolicy | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> DefaultPurposePolicy | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: DefaultPurposePolicy) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[DefaultPurposePolicy]:
        return self.inner.list()


def new_cached_default_purpose_policy_store(
    inner: MemoryDefaultPurposePolicyStore,
    ttl: int,
    clock: Clock,
) -> DefaultPurposePolicyStore:
    return CachedDefaultPurposePolicyStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class DefaultPurposePolicyQuery:
    """Selects default purpose policies. Empty fields match all."""

    label: str
    min_revision: int
    statuses: list[str]
    limit: int

    def matches(self, item: DefaultPurposePolicy) -> bool:
        if self.label != "" and normalize(item.label) != normalize(self.label):
            return False
        if item.revision < self.min_revision:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[DefaultPurposePolicy]) -> list[DefaultPurposePolicy]:
        matched: list[DefaultPurposePolicy] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_default_purpose_policies(
    store: DefaultPurposePolicyStore,
    query: DefaultPurposePolicyQuery,
) -> list[DefaultPurposePolicy]:
    return query.apply(store.list())


def probe_default_purpose_policy() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("default-purpose-policy")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 5)
    except ValueError:
        return -1
    calls += used
    return calls


def default_purpose_policy_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 3600:
        return 0
    return span // 86400

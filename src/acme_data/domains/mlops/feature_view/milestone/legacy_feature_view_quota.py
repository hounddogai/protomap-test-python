"""Legacy feature view quotas: the record, its validation rules, stores, views, workflow, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take, unique_strings
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize


class LegacyFeatureViewQuotaStatus(StrEnum):
    """Where a legacy feature view quota is in its life cycle."""

    CREATED = "created"
    VALIDATED = "validated"
    PUBLISHED = "published"
    RETIRED = "retired"


@dataclass
class LegacyFeatureViewQuota:
    """One legacy feature view quota, with what the planners need to act on it."""

    code: str
    title: str
    tags: list[str]
    minimum: float
    expires_at: int
    attempts: int
    status: LegacyFeatureViewQuotaStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case LegacyFeatureViewQuotaStatus.RETIRED:
                return True
        return False

    def can_move_to(self, next_: LegacyFeatureViewQuotaStatus) -> bool:
        match self.status:
            case LegacyFeatureViewQuotaStatus.CREATED:
                return next_ == LegacyFeatureViewQuotaStatus.PUBLISHED
            case LegacyFeatureViewQuotaStatus.VALIDATED:
                return next_ == LegacyFeatureViewQuotaStatus.RETIRED
            case LegacyFeatureViewQuotaStatus.PUBLISHED:
                return next_ == LegacyFeatureViewQuotaStatus.RETIRED
        return False

    def move_to(self, next_: LegacyFeatureViewQuotaStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"legacy feature view quota {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.expires_at = int(time.time())

    def label(self) -> str:
        return f"{self.code}: {self.title}"

    def has_tag(self, tag: str) -> bool:
        for candidate in self.tags:
            if normalize(candidate) == normalize(tag):
                return True
        return False

    def effective_volume(self) -> float:
        return round(self.minimum + float(self.attempts), 2)

    def copy(self) -> LegacyFeatureViewQuota:
        return LegacyFeatureViewQuota(
            code=self.code,
            title=self.title,
            tags=self.tags,
            minimum=self.minimum,
            expires_at=self.expires_at,
            attempts=self.attempts,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.title)


def new_legacy_feature_view_quota(code: str, title: str) -> LegacyFeatureViewQuota:
    """Starts a legacy feature view quota in status created."""
    return LegacyFeatureViewQuota(
        code=code,
        title=title,
        tags=[],
        minimum=0.0,
        expires_at=0,
        attempts=0,
        status=LegacyFeatureViewQuotaStatus.CREATED,
    )


class LegacyFeatureViewQuotaRule(Protocol):
    """A rule a legacy feature view quota must pass. Check returns its problems, or none."""

    def check(self, item: LegacyFeatureViewQuota) -> list[str]: ...


@dataclass
class LegacyFeatureViewQuotaExpiresAtRangeRule:
    min: int
    max: int

    def check(self, item: LegacyFeatureViewQuota) -> list[str]:
        value = item.expires_at
        if value < self.min or value > self.max:
            return [f"expires at {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class LegacyFeatureViewQuotaRequiredCodeRule:
    message: str

    def check(self, item: LegacyFeatureViewQuota) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class LegacyFeatureViewQuotaRequiredTitleRule:
    message: str

    def check(self, item: LegacyFeatureViewQuota) -> list[str]:
        if item.title.strip() == "":
            return [self.message]
        return []


@dataclass
class LegacyFeatureViewQuotaAttemptsRangeRule:
    min: int
    max: int

    def check(self, item: LegacyFeatureViewQuota) -> list[str]:
        value = item.attempts
        if value < self.min or value > self.max:
            return [f"attempts {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class LegacyFeatureViewQuotaAllowedCodeRule:
    allowed: list[str]

    def check(self, item: LegacyFeatureViewQuota) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.code) in self.allowed:
            return [f"code {item.code} is stale"]
        return []


@dataclass
class LegacyFeatureViewQuotaTagsLimitRule:
    max_count: int
    banned: list[str]

    def check(self, item: LegacyFeatureViewQuota) -> list[str]:
        problems: list[str] = []
        if len(item.tags) > self.max_count:
            problems.append(f"has {len(item.tags)} tags, at most {self.max_count} allowed")
        for tag in item.tags:
            if tag in self.banned:
                problems.append(f"tag {tag} is not allowed")
        return problems


@dataclass
class LegacyFeatureViewQuotaValidator:
    """Runs every rule of a legacy feature view quota."""

    rules: list[LegacyFeatureViewQuotaRule]

    def validate(self, item: LegacyFeatureViewQuota) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: LegacyFeatureViewQuota) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[LegacyFeatureViewQuota]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_legacy_feature_view_quota_validator() -> LegacyFeatureViewQuotaValidator:
    return LegacyFeatureViewQuotaValidator(
        rules=[LegacyFeatureViewQuotaExpiresAtRangeRule(min=32, max=3600), LegacyFeatureViewQuotaRequiredCodeRule(message="legacy feature view quota needs an entry"), LegacyFeatureViewQuotaRequiredTitleRule(message="legacy feature view quota needs an entry"), LegacyFeatureViewQuotaAttemptsRangeRule(min=80, max=3600), LegacyFeatureViewQuotaAllowedCodeRule(allowed=["weighted", "rolling", "lenient"]), LegacyFeatureViewQuotaTagsLimitRule(max_count=64, banned=["global", "lenient"])],
    )


class LegacyFeatureViewQuotaStore(Protocol):
    """Keeps legacy feature view quotas by code."""

    def find(self, code: str) -> LegacyFeatureViewQuota | None: ...

    def save(self, item: LegacyFeatureViewQuota) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[LegacyFeatureViewQuota]: ...


@dataclass
class MemoryLegacyFeatureViewQuotaStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, LegacyFeatureViewQuota]
    order: list[str]

    def find(self, code: str) -> LegacyFeatureViewQuota | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: LegacyFeatureViewQuota) -> None:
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

    def list(self) -> list[LegacyFeatureViewQuota]:
        out: list[LegacyFeatureViewQuota] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_legacy_feature_view_quota_store() -> LegacyFeatureViewQuotaStore:
    return MemoryLegacyFeatureViewQuotaStore(items={}, order=[])


@dataclass
class CachedLegacyFeatureViewQuotaStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryLegacyFeatureViewQuotaStore
    entries: dict[str, LegacyFeatureViewQuota]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> LegacyFeatureViewQuota | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> LegacyFeatureViewQuota | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: LegacyFeatureViewQuota) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[LegacyFeatureViewQuota]:
        return self.inner.list()


def new_cached_legacy_feature_view_quota_store(
    inner: MemoryLegacyFeatureViewQuotaStore,
    ttl: int,
    clock: Clock,
) -> LegacyFeatureViewQuotaStore:
    return CachedLegacyFeatureViewQuotaStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class LegacyFeatureViewQuotaQuery:
    """Selects legacy feature view quotas. Empty fields match all."""

    title: str
    min_expires_at: int
    statuses: list[str]
    limit: int

    def matches(self, item: LegacyFeatureViewQuota) -> bool:
        if self.title != "" and normalize(item.title) != normalize(self.title):
            return False
        if item.expires_at < self.min_expires_at:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[LegacyFeatureViewQuota]) -> list[LegacyFeatureViewQuota]:
        matched: list[LegacyFeatureViewQuota] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_legacy_feature_view_quotas(
    store: LegacyFeatureViewQuotaStore,
    query: LegacyFeatureViewQuotaQuery,
) -> list[LegacyFeatureViewQuota]:
    return query.apply(store.list())


@dataclass
class LegacyFeatureViewQuotaView:
    """How screens and exports show a legacy feature view quota."""

    code_text: str
    title: str
    minimum: str
    expires_at: str
    attempts: str
    status_label: str


def to_legacy_feature_view_quota_view(item: LegacyFeatureViewQuota) -> LegacyFeatureViewQuotaView:
    return LegacyFeatureViewQuotaView(
        code_text=item.code,
        title=item.title,
        minimum=format(item.minimum, ".2f"),
        expires_at=str(item.expires_at),
        attempts=str(item.attempts),
        status_label=f"{item.status}".upper(),
    )


def to_legacy_feature_view_quota_views(items: list[LegacyFeatureViewQuota]) -> list[LegacyFeatureViewQuotaView]:
    views: list[LegacyFeatureViewQuotaView] = []
    for item in items:
        views.append(to_legacy_feature_view_quota_view(item))
    return views


def sum_legacy_feature_view_quota_view(view: LegacyFeatureViewQuotaView) -> float:
    parsed_minimum = float(view.minimum)
    parsed_expires_at = int(view.expires_at)
    parsed_attempts = int(view.attempts)
    return parsed_minimum + float(parsed_expires_at) + float(parsed_attempts)


@dataclass
class LegacyFeatureViewQuotaService:
    """Moves legacy feature view quotas through their life cycle and keeps a journal of what it did."""

    store: LegacyFeatureViewQuotaStore
    validator: LegacyFeatureViewQuotaValidator
    clock: Clock
    journal: list[str]

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def advance(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"legacy feature view quota {code} not found")
        self.validator.require_valid(item)
        item.move_to(LegacyFeatureViewQuotaStatus.VALIDATED)
        self.store.save(item)
        self._note(f"{code} is validated")

    def close(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"legacy feature view quota {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(LegacyFeatureViewQuotaStatus.RETIRED)
        self.store.save(item)
        self._note(f"{code} is retired: {reason}")

    def sweep(self, cutoff: int) -> int:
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


def new_legacy_feature_view_quota_service(
    store: LegacyFeatureViewQuotaStore,
    clock: Clock,
) -> LegacyFeatureViewQuotaService:
    return LegacyFeatureViewQuotaService(
        store=store,
        validator=default_legacy_feature_view_quota_validator(),
        clock=clock,
        journal=[],
    )


def merge_legacy_feature_view_quota_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def probe_legacy_feature_view_quota() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("legacy-feature-view-quota")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 3)
    except ValueError:
        return -1
    calls += used
    return calls

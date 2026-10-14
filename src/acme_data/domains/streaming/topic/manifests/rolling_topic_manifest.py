"""Rolling topic manifests: the record, its validation rules, stores, views, workflow, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take, unique_strings
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize


class RollingTopicManifestStatus(StrEnum):
    """Where a rolling topic manifest is in its life cycle."""

    REQUESTED = "requested"
    GRANTED = "granted"
    REVOKED = "revoked"
    EXPIRED = "expired"


@dataclass
class RollingTopicManifest:
    """One rolling topic manifest, with what the planners need to act on it."""

    code: str
    title: str
    archived: bool
    column: str
    tags: list[str]
    currency: str
    score: float
    status: RollingTopicManifestStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case RollingTopicManifestStatus.EXPIRED:
                return True
        return False

    def can_move_to(self, next_: RollingTopicManifestStatus) -> bool:
        match self.status:
            case RollingTopicManifestStatus.REQUESTED:
                return next_ == RollingTopicManifestStatus.GRANTED or next_ == RollingTopicManifestStatus.REVOKED
            case RollingTopicManifestStatus.GRANTED:
                return next_ == RollingTopicManifestStatus.REVOKED
            case RollingTopicManifestStatus.REVOKED:
                return next_ == RollingTopicManifestStatus.EXPIRED
        return False

    def move_to(self, next_: RollingTopicManifestStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"rolling topic manifest {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code} ({self.title})"

    def has_tag(self, tag: str) -> bool:
        for candidate in self.tags:
            if normalize(candidate) == normalize(tag):
                return True
        return False

    def measured_value(self) -> float:
        return self.score

    def copy(self) -> RollingTopicManifest:
        return RollingTopicManifest(
            code=self.code,
            title=self.title,
            archived=self.archived,
            column=self.column,
            tags=self.tags,
            currency=self.currency,
            score=self.score,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.title)


def new_rolling_topic_manifest(code: str, title: str) -> RollingTopicManifest:
    """Starts a rolling topic manifest in status requested."""
    return RollingTopicManifest(
        code=code,
        title=title,
        archived=False,
        column="",
        tags=[],
        currency="",
        score=0.0,
        status=RollingTopicManifestStatus.REQUESTED,
    )


class RollingTopicManifestRule(Protocol):
    """A rule a rolling topic manifest must pass. Check returns its problems, or none."""

    def check(self, item: RollingTopicManifest) -> list[str]: ...


@dataclass
class RollingTopicManifestCodeLengthRule:
    max_length: int

    def check(self, item: RollingTopicManifest) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class RollingTopicManifestCodePrefixRule:
    prefix: str

    def check(self, item: RollingTopicManifest) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class RollingTopicManifestRequiredCodeRule:
    message: str

    def check(self, item: RollingTopicManifest) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class RollingTopicManifestValidator:
    """Runs every rule of a rolling topic manifest."""

    rules: list[RollingTopicManifestRule]

    def validate(self, item: RollingTopicManifest) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: RollingTopicManifest) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[RollingTopicManifest]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_rolling_topic_manifest_validator() -> RollingTopicManifestValidator:
    return RollingTopicManifestValidator(
        rules=[RollingTopicManifestCodeLengthRule(max_length=255), RollingTopicManifestCodePrefixRule(prefix="REF"), RollingTopicManifestRequiredCodeRule(message="rolling topic manifest needs an entry")],
    )


class RollingTopicManifestStore(Protocol):
    """Keeps rolling topic manifests by code."""

    def find(self, code: str) -> RollingTopicManifest | None: ...

    def save(self, item: RollingTopicManifest) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[RollingTopicManifest]: ...


@dataclass
class MemoryRollingTopicManifestStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, RollingTopicManifest]
    order: list[str]

    def find(self, code: str) -> RollingTopicManifest | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: RollingTopicManifest) -> None:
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

    def list(self) -> list[RollingTopicManifest]:
        out: list[RollingTopicManifest] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_rolling_topic_manifest_store() -> RollingTopicManifestStore:
    return MemoryRollingTopicManifestStore(items={}, order=[])


@dataclass
class CachedRollingTopicManifestStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryRollingTopicManifestStore
    entries: dict[str, RollingTopicManifest]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> RollingTopicManifest | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> RollingTopicManifest | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: RollingTopicManifest) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[RollingTopicManifest]:
        return self.inner.list()


def new_cached_rolling_topic_manifest_store(
    inner: MemoryRollingTopicManifestStore,
    ttl: int,
    clock: Clock,
) -> RollingTopicManifestStore:
    return CachedRollingTopicManifestStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class RollingTopicManifestQuery:
    """Selects rolling topic manifests. Empty fields match all."""

    title: str
    min_score: float
    statuses: list[str]
    limit: int

    def matches(self, item: RollingTopicManifest) -> bool:
        if self.title != "" and normalize(item.title) != normalize(self.title):
            return False
        if item.score < self.min_score:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[RollingTopicManifest]) -> list[RollingTopicManifest]:
        matched: list[RollingTopicManifest] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_rolling_topic_manifests(
    store: RollingTopicManifestStore,
    query: RollingTopicManifestQuery,
) -> list[RollingTopicManifest]:
    return query.apply(store.list())


@dataclass
class RollingTopicManifestView:
    """How screens and exports show a rolling topic manifest."""

    code_text: str
    title_text: str
    archived: str
    column: str
    currency: str
    score: str
    status_label: str


def to_rolling_topic_manifest_view(item: RollingTopicManifest) -> RollingTopicManifestView:
    return RollingTopicManifestView(
        code_text=item.code,
        title_text=item.title,
        archived=f"{item.archived}",
        column=item.column,
        currency=item.currency,
        score=format(item.score, ".2f"),
        status_label=f"{item.status}".upper(),
    )


def to_rolling_topic_manifest_views(items: list[RollingTopicManifest]) -> list[RollingTopicManifestView]:
    views: list[RollingTopicManifestView] = []
    for item in items:
        views.append(to_rolling_topic_manifest_view(item))
    return views


def sum_rolling_topic_manifest_view(view: RollingTopicManifestView) -> float:
    parsed_score = float(view.score)
    return parsed_score


@dataclass
class RollingTopicManifestDesk:
    """Moves rolling topic manifests through their life cycle and keeps a journal of what it did."""

    store: RollingTopicManifestStore
    validator: RollingTopicManifestValidator
    clock: Clock
    journal: list[str]

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def start(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"rolling topic manifest {code} not found")
        self.validator.require_valid(item)
        item.move_to(RollingTopicManifestStatus.GRANTED)
        self.store.save(item)
        self._note(f"{code} is granted")

    def retire(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"rolling topic manifest {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(RollingTopicManifestStatus.EXPIRED)
        self.store.save(item)
        self._note(f"{code} is expired: {reason}")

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


def new_rolling_topic_manifest_desk(store: RollingTopicManifestStore, clock: Clock) -> RollingTopicManifestDesk:
    return RollingTopicManifestDesk(
        store=store,
        validator=default_rolling_topic_manifest_validator(),
        clock=clock,
        journal=[],
    )


def probe_rolling_topic_manifest() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("rolling-topic-manifest")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 1)
    except ValueError:
        return -1
    calls += used
    return calls


def rolling_topic_manifest_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 900:
        return 0
    return span // 3600


def merge_rolling_topic_manifest_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)

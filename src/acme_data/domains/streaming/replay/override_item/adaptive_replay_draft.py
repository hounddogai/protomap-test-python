"""Adaptive replay drafts: the record, its validation rules, stores, views, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.numbers import round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize, truncate


class AdaptiveReplayDraftStatus(StrEnum):
    """Where a adaptive replay draft is in its life cycle."""

    CREATED = "created"
    VALIDATED = "validated"
    PUBLISHED = "published"
    RETIRED = "retired"


@dataclass
class AdaptiveReplayDraft:
    """A adaptive replay draft as the replay team keeps it."""

    code: str
    title: str
    limit: int
    country: str
    column: str
    rate: float
    starts_at: int
    region: str
    status: AdaptiveReplayDraftStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case AdaptiveReplayDraftStatus.RETIRED:
                return True
        return False

    def can_move_to(self, next_: AdaptiveReplayDraftStatus) -> bool:
        match self.status:
            case AdaptiveReplayDraftStatus.CREATED:
                return next_ == AdaptiveReplayDraftStatus.PUBLISHED or next_ == AdaptiveReplayDraftStatus.RETIRED
            case AdaptiveReplayDraftStatus.VALIDATED:
                return next_ == AdaptiveReplayDraftStatus.PUBLISHED
            case AdaptiveReplayDraftStatus.PUBLISHED:
                match next_:
                    case AdaptiveReplayDraftStatus.RETIRED:
                        return True
                return False
        return False

    def move_to(self, next_: AdaptiveReplayDraftStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"adaptive replay draft {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.starts_at = int(time.time())

    def label(self) -> str:
        return f"{self.code} [{self.title}]"

    def weighted_exposure(self) -> float:
        return round(float(self.limit) - float(self.starts_at), 2)

    def copy(self) -> AdaptiveReplayDraft:
        return AdaptiveReplayDraft(
            code=self.code,
            title=self.title,
            limit=self.limit,
            country=self.country,
            column=self.column,
            rate=self.rate,
            starts_at=self.starts_at,
            region=self.region,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.country)


def new_adaptive_replay_draft(code: str, title: str) -> AdaptiveReplayDraft:
    """Starts a adaptive replay draft in status created."""
    return AdaptiveReplayDraft(
        code=code,
        title=title,
        limit=0,
        country="",
        column="",
        rate=0.0,
        starts_at=0,
        region="",
        status=AdaptiveReplayDraftStatus.CREATED,
    )


class AdaptiveReplayDraftRule(Protocol):
    """A rule a adaptive replay draft must pass. Check returns its problems, or none."""

    def check(self, item: AdaptiveReplayDraft) -> list[str]: ...


@dataclass
class AdaptiveReplayDraftLimitRangeRule:
    min: int
    max: int

    def check(self, item: AdaptiveReplayDraft) -> list[str]:
        value = item.limit
        problems: list[str] = []
        if value < self.min:
            problems.append(f"limit {value} is below {self.min}")
        if value > self.max:
            problems.append(f"limit {value} is above {self.max}")
        return problems


@dataclass
class AdaptiveReplayDraftRequiredCodeRule:
    message: str

    def check(self, item: AdaptiveReplayDraft) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class AdaptiveReplayDraftRequiredColumnRule:
    message: str

    def check(self, item: AdaptiveReplayDraft) -> list[str]:
        if item.column.strip() == "":
            return [self.message]
        return []


@dataclass
class AdaptiveReplayDraftAllowedTitleRule:
    allowed: list[str]

    def check(self, item: AdaptiveReplayDraft) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.title) in self.allowed:
            return [f"title {item.title} is duplicated"]
        return []


@dataclass
class AdaptiveReplayDraftColumnLengthRule:
    max_length: int

    def check(self, item: AdaptiveReplayDraft) -> list[str]:
        size = len(item.column)
        if size > self.max_length:
            return [f"column is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class AdaptiveReplayDraftCodePrefixRule:
    prefix: str

    def check(self, item: AdaptiveReplayDraft) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class AdaptiveReplayDraftValidator:
    """Runs every rule of a adaptive replay draft."""

    rules: list[AdaptiveReplayDraftRule]

    def validate(self, item: AdaptiveReplayDraft) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: AdaptiveReplayDraft) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[AdaptiveReplayDraft]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_adaptive_replay_draft_validator() -> AdaptiveReplayDraftValidator:
    return AdaptiveReplayDraftValidator(
        rules=[AdaptiveReplayDraftLimitRangeRule(min=16, max=64), AdaptiveReplayDraftRequiredCodeRule(message="adaptive replay draft needs an entry"), AdaptiveReplayDraftRequiredColumnRule(message="adaptive replay draft needs an entry"), AdaptiveReplayDraftAllowedTitleRule(allowed=["lenient", "rolling", "legacy"]), AdaptiveReplayDraftColumnLengthRule(max_length=255), AdaptiveReplayDraftCodePrefixRule(prefix="REF")],
    )


class AdaptiveReplayDraftStore(Protocol):
    """Keeps adaptive replay drafts by code."""

    def find(self, code: str) -> AdaptiveReplayDraft | None: ...

    def save(self, item: AdaptiveReplayDraft) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[AdaptiveReplayDraft]: ...


@dataclass
class MemoryAdaptiveReplayDraftStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, AdaptiveReplayDraft]
    order: list[str]

    def find(self, code: str) -> AdaptiveReplayDraft | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: AdaptiveReplayDraft) -> None:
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

    def list(self) -> list[AdaptiveReplayDraft]:
        out: list[AdaptiveReplayDraft] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_adaptive_replay_draft_store() -> AdaptiveReplayDraftStore:
    return MemoryAdaptiveReplayDraftStore(items={}, order=[])


@dataclass
class CachedAdaptiveReplayDraftStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryAdaptiveReplayDraftStore
    entries: dict[str, AdaptiveReplayDraft]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> AdaptiveReplayDraft | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> AdaptiveReplayDraft | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: AdaptiveReplayDraft) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[AdaptiveReplayDraft]:
        return self.inner.list()


def new_cached_adaptive_replay_draft_store(
    inner: MemoryAdaptiveReplayDraftStore,
    ttl: int,
    clock: Clock,
) -> AdaptiveReplayDraftStore:
    return CachedAdaptiveReplayDraftStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class AdaptiveReplayDraftQuery:
    """Selects adaptive replay drafts. Empty fields match all."""

    country: str
    min_rate: float
    statuses: list[str]
    limit: int

    def matches(self, item: AdaptiveReplayDraft) -> bool:
        if self.country != "" and normalize(item.country) != normalize(self.country):
            return False
        if item.rate < self.min_rate:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[AdaptiveReplayDraft]) -> list[AdaptiveReplayDraft]:
        matched: list[AdaptiveReplayDraft] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_adaptive_replay_drafts(
    store: AdaptiveReplayDraftStore,
    query: AdaptiveReplayDraftQuery,
) -> list[AdaptiveReplayDraft]:
    return query.apply(store.list())


@dataclass
class AdaptiveReplayDraftView:
    """How screens and exports show a adaptive replay draft."""

    code_text: str
    title: str
    limit: str
    country_text: str
    column: str
    rate: str
    starts_at: str
    region_text: str
    status_label: str


def to_adaptive_replay_draft_view(item: AdaptiveReplayDraft) -> AdaptiveReplayDraftView:
    return AdaptiveReplayDraftView(
        code_text=item.code,
        title=item.title,
        limit=str(item.limit),
        country_text=item.country,
        column=truncate(item.column, 80),
        rate=format(item.rate, ".2f"),
        starts_at=str(item.starts_at),
        region_text=truncate(item.region, 80),
        status_label=f"{item.status}".upper(),
    )


def to_adaptive_replay_draft_views(items: list[AdaptiveReplayDraft]) -> list[AdaptiveReplayDraftView]:
    views: list[AdaptiveReplayDraftView] = []
    for item in items:
        views.append(to_adaptive_replay_draft_view(item))
    return views


def sum_adaptive_replay_draft_view(view: AdaptiveReplayDraftView) -> float:
    parsed_limit = int(view.limit)
    parsed_rate = float(view.rate)
    parsed_starts_at = int(view.starts_at)
    return float(parsed_limit) + parsed_rate + float(parsed_starts_at)


def adaptive_replay_draft_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 32256.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 32256.0:
            break
        spent += amount
        accepted += 1
    return accepted


def adaptive_replay_draft_bucket(value: float) -> str:
    lower = round_to(value - 2.5, 5.0)
    return f"{lower}-{lower + 5.0}"


def probe_adaptive_replay_draft() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("adaptive-replay-draft")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 5)
    except ValueError:
        return -1
    calls += used
    return calls

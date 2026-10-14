"""Fallback replay policies: the record, its validation rules, stores, views, reports, workflow, policies, and what it
derives from other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.streaming.replay.replay_exception.pending_replay_tier import PendingReplayTier
from acme_data.domains.streaming.replay.replay_exception.regional_replay_audit import regional_replay_audit_bucket
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take
from acme_data.kit.numbers import percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class FallbackReplayPolicyStatus(StrEnum):
    """Where a fallback replay policy is in its life cycle."""

    DRAFT = "draft"
    PENDING = "pending"
    ACTIVE = "active"
    SUSPENDED = "suspended"
    CLOSED = "closed"


@dataclass
class FallbackReplayPolicy:
    """One fallback replay policy, with what the planners need to act on it."""

    code: str
    title: str
    minimum: float
    summary: str
    region: str
    external_ref: str
    version: int
    status: FallbackReplayPolicyStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case FallbackReplayPolicyStatus.CLOSED:
                return True
        return False

    def can_move_to(self, next_: FallbackReplayPolicyStatus) -> bool:
        match self.status:
            case FallbackReplayPolicyStatus.DRAFT:
                match next_:
                    case FallbackReplayPolicyStatus.ACTIVE | FallbackReplayPolicyStatus.CLOSED:
                        return True
                return False
            case FallbackReplayPolicyStatus.PENDING:
                match next_:
                    case FallbackReplayPolicyStatus.CLOSED:
                        return True
                return False
            case FallbackReplayPolicyStatus.ACTIVE:
                return next_ == FallbackReplayPolicyStatus.SUSPENDED or next_ == FallbackReplayPolicyStatus.CLOSED
            case FallbackReplayPolicyStatus.SUSPENDED:
                match next_:
                    case FallbackReplayPolicyStatus.CLOSED:
                        return True
                return False
        return False

    def move_to(self, next_: FallbackReplayPolicyStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"fallback replay policy {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.version += 1

    def label(self) -> str:
        return f"{'fallback replay policy'} {self.code}"

    def adjusted_value(self) -> float:
        return round(self.minimum + float(self.version), 2)

    def copy(self) -> FallbackReplayPolicy:
        return FallbackReplayPolicy(
            code=self.code,
            title=self.title,
            minimum=self.minimum,
            summary=self.summary,
            region=self.region,
            external_ref=self.external_ref,
            version=self.version,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.region)


def new_fallback_replay_policy(code: str, title: str) -> FallbackReplayPolicy:
    """Starts a fallback replay policy in status draft."""
    return FallbackReplayPolicy(
        code=code,
        title=title,
        minimum=0.0,
        summary="",
        region="",
        external_ref="",
        version=0,
        status=FallbackReplayPolicyStatus.DRAFT,
    )


class FallbackReplayPolicyRule(Protocol):
    """A rule a fallback replay policy must pass. Check returns its problems, or none."""

    def check(self, item: FallbackReplayPolicy) -> list[str]: ...


@dataclass
class FallbackReplayPolicyRegionLengthRule:
    max_length: int

    def check(self, item: FallbackReplayPolicy) -> list[str]:
        size = len(item.region)
        if size > self.max_length:
            return [f"region is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class FallbackReplayPolicyRequiredRegionRule:
    message: str

    def check(self, item: FallbackReplayPolicy) -> list[str]:
        if item.region.strip() == "":
            return [self.message]
        return []


@dataclass
class FallbackReplayPolicyRequiredSummaryRule:
    message: str

    def check(self, item: FallbackReplayPolicy) -> list[str]:
        if item.summary.strip() == "":
            return [self.message]
        return []


@dataclass
class FallbackReplayPolicyTitleLengthRule:
    max_length: int

    def check(self, item: FallbackReplayPolicy) -> list[str]:
        size = len(item.title)
        if size > self.max_length:
            return [f"title is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class FallbackReplayPolicyValidator:
    """Runs every rule of a fallback replay policy."""

    rules: list[FallbackReplayPolicyRule]

    def validate(self, item: FallbackReplayPolicy) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: FallbackReplayPolicy) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[FallbackReplayPolicy]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_fallback_replay_policy_validator() -> FallbackReplayPolicyValidator:
    return FallbackReplayPolicyValidator(
        rules=[FallbackReplayPolicyRegionLengthRule(max_length=86400), FallbackReplayPolicyRequiredRegionRule(message="fallback replay policy needs a value"), FallbackReplayPolicyRequiredSummaryRule(message="fallback replay policy needs an entry"), FallbackReplayPolicyTitleLengthRule(max_length=32)],
    )


class FallbackReplayPolicyStore(Protocol):
    """Keeps fallback replay policies by code."""

    def find(self, code: str) -> FallbackReplayPolicy | None: ...

    def save(self, item: FallbackReplayPolicy) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[FallbackReplayPolicy]: ...


@dataclass
class MemoryFallbackReplayPolicyStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, FallbackReplayPolicy]
    order: list[str]

    def find(self, code: str) -> FallbackReplayPolicy | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: FallbackReplayPolicy) -> None:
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

    def list(self) -> list[FallbackReplayPolicy]:
        out: list[FallbackReplayPolicy] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_fallback_replay_policy_store() -> FallbackReplayPolicyStore:
    return MemoryFallbackReplayPolicyStore(items={}, order=[])


@dataclass
class CachedFallbackReplayPolicyStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryFallbackReplayPolicyStore
    entries: dict[str, FallbackReplayPolicy]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> FallbackReplayPolicy | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> FallbackReplayPolicy | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: FallbackReplayPolicy) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[FallbackReplayPolicy]:
        return self.inner.list()


def new_cached_fallback_replay_policy_store(
    inner: MemoryFallbackReplayPolicyStore,
    ttl: int,
    clock: Clock,
) -> FallbackReplayPolicyStore:
    return CachedFallbackReplayPolicyStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class FallbackReplayPolicyQuery:
    """Selects fallback replay policies. Empty fields match all."""

    region: str
    min_version: int
    statuses: list[str]
    limit: int

    def matches(self, item: FallbackReplayPolicy) -> bool:
        if self.region != "" and normalize(item.region) != normalize(self.region):
            return False
        if item.version < self.min_version:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[FallbackReplayPolicy]) -> list[FallbackReplayPolicy]:
        matched: list[FallbackReplayPolicy] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_fallback_replay_policies(
    store: FallbackReplayPolicyStore,
    query: FallbackReplayPolicyQuery,
) -> list[FallbackReplayPolicy]:
    return query.apply(store.list())


@dataclass
class FallbackReplayPolicyView:
    """How screens and exports show a fallback replay policy."""

    code_text: str
    title_text: str
    minimum: str
    summary: str
    region: str
    external_ref: str
    version_text: str
    status_label: str


def to_fallback_replay_policy_view(item: FallbackReplayPolicy) -> FallbackReplayPolicyView:
    return FallbackReplayPolicyView(
        code_text=truncate(item.code, 64),
        title_text=item.title,
        minimum=format(item.minimum, ".2f"),
        summary=truncate(item.summary, 40),
        region=truncate(item.region, 40),
        external_ref=truncate(item.external_ref, 80),
        version_text=str(item.version),
        status_label=f"{item.status}".upper(),
    )


def to_fallback_replay_policy_views(items: list[FallbackReplayPolicy]) -> list[FallbackReplayPolicyView]:
    views: list[FallbackReplayPolicyView] = []
    for item in items:
        views.append(to_fallback_replay_policy_view(item))
    return views


def sum_fallback_replay_policy_view(view: FallbackReplayPolicyView) -> float:
    parsed_minimum = float(view.minimum)
    parsed_version = int(view.version_text)
    return parsed_minimum + float(parsed_version)


@dataclass
class FallbackReplayPolicyReport:
    """Totals of fallback replay policies by region."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["region", "count", "total", "share"])
        grand = 0.0
        for key in sorted(self.totals):
            total = self.totals[key]
            grand += total
        for key in sorted(self.totals):
            total = self.totals[key]
            try:
                table.add_row(
                    [key, str(self.counts.get(key, 0)), format(total, ".2f"), f"{percent(total, grand)}%"],
                )
            except ValueError:
                continue
        return table.render()


def build_fallback_replay_policy_report(
    title: str,
    items: list[FallbackReplayPolicy],
    clock: Clock,
) -> FallbackReplayPolicyReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        if item.is_terminal():
            continue
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.adjusted_value()
        counts[key] = counts.get(key, 0) + 1
    return FallbackReplayPolicyReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class FallbackReplayPolicyDesk:
    """Moves fallback replay policies through their life cycle and keeps a journal of what it did."""

    store: FallbackReplayPolicyStore
    validator: FallbackReplayPolicyValidator
    clock: Clock
    journal: list[str]

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def advance(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"fallback replay policy {code} not found")
        self.validator.require_valid(item)
        item.move_to(FallbackReplayPolicyStatus.PENDING)
        self.store.save(item)
        self._note(f"{code} is pending")

    def finish(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"fallback replay policy {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(FallbackReplayPolicyStatus.CLOSED)
        self.store.save(item)
        self._note(f"{code} is closed: {reason}")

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


def new_fallback_replay_policy_desk(store: FallbackReplayPolicyStore, clock: Clock) -> FallbackReplayPolicyDesk:
    return FallbackReplayPolicyDesk(
        store=store,
        validator=default_fallback_replay_policy_validator(),
        clock=clock,
        journal=[],
    )


def fallback_replay_policy_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 300:
        return 0
    return span // 3600


def classify_fallback_replay_policy(score: float) -> str:
    """Names the band a fallback replay policy score falls in."""
    if score < 7.0:
        return "watch"
    if score < 19.2:
        return "minimal"
    return "medium"


def fallback_replay_policy_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 72010.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 72010.0:
            break
        spent += amount
        accepted += 1
    return accepted


def fallback_replay_policy_bucket(value: float) -> str:
    lower = round_to(value - 5.0, 10.0)
    return f"{lower}-{lower + 10.0}"


def summarize_pending_replay_tiers_for_policy(items: list[PendingReplayTier]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.effective_load()
    return totals


def derive_fallback_replay_policies_from_tier(items: list[PendingReplayTier]) -> list[FallbackReplayPolicy]:
    out: list[FallbackReplayPolicy] = []
    for item in items:
        derived = new_fallback_replay_policy(item.code + "-copy", item.display_label())
        out.append(derived)
    return out


def split_fallback_replay_policy(item: FallbackReplayPolicy) -> str:
    return regional_replay_audit_bucket(item.adjusted_value())

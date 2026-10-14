"""Scheduled check run scores: the record, its validation rules, stores, reports, policies, and what it derives from
other records.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.quality.rule_set.segment.primary_rule_set_manifest import PrimaryRuleSetManifest
from acme_data.domains.quality.rule_set.segment.weighted_rule_set_profile import weighted_rule_set_profile_weight
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take, unique_strings
from acme_data.kit.numbers import percent
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class ScheduledCheckRunScoreStatus(StrEnum):
    """Where a scheduled check run score is in its life cycle."""

    DRAFT = "draft"
    PENDING = "pending"
    ACTIVE = "active"
    SUSPENDED = "suspended"
    CLOSED = "closed"


@dataclass
class ScheduledCheckRunScore:
    """A scheduled check run score. Its code is unique within a tenant."""

    code: str
    label: str
    attributes: dict[str, str]
    locale: str
    created_at: int
    budget: float
    owner_team: str
    currency: str
    duration_minutes: int
    accuracy: float
    title: str
    status: ScheduledCheckRunScoreStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ScheduledCheckRunScoreStatus.CLOSED:
                return True
        return False

    def can_move_to(self, next_: ScheduledCheckRunScoreStatus) -> bool:
        match self.status:
            case ScheduledCheckRunScoreStatus.DRAFT:
                return next_ == ScheduledCheckRunScoreStatus.SUSPENDED or next_ == ScheduledCheckRunScoreStatus.CLOSED
            case ScheduledCheckRunScoreStatus.PENDING:
                return next_ == ScheduledCheckRunScoreStatus.SUSPENDED or next_ == ScheduledCheckRunScoreStatus.CLOSED
            case ScheduledCheckRunScoreStatus.ACTIVE:
                return next_ == ScheduledCheckRunScoreStatus.SUSPENDED
            case ScheduledCheckRunScoreStatus.SUSPENDED:
                return next_ == ScheduledCheckRunScoreStatus.CLOSED
        return False

    def move_to(self, next_: ScheduledCheckRunScoreStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"scheduled check run score {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.created_at = int(time.time())

    def display_label(self) -> str:
        return f"{self.code} / {self.label}"

    def attribute(self, key: str, fallback: str) -> str:
        found = self.attributes.get(key)
        if found is None:
            return fallback
        if found.strip() == "":
            return fallback
        return found

    def adjusted_total(self) -> float:
        return round(self.budget * self.accuracy, 2)

    def copy(self) -> ScheduledCheckRunScore:
        return ScheduledCheckRunScore(
            code=self.code,
            label=self.label,
            attributes=self.attributes,
            locale=self.locale,
            created_at=self.created_at,
            budget=self.budget,
            owner_team=self.owner_team,
            currency=self.currency,
            duration_minutes=self.duration_minutes,
            accuracy=self.accuracy,
            title=self.title,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.locale)


def new_scheduled_check_run_score(code: str, label: str) -> ScheduledCheckRunScore:
    """Starts a scheduled check run score in status draft."""
    return ScheduledCheckRunScore(
        code=code,
        label=label,
        attributes={},
        locale="",
        created_at=0,
        budget=0.0,
        owner_team="",
        currency="",
        duration_minutes=0,
        accuracy=0.0,
        title="",
        status=ScheduledCheckRunScoreStatus.DRAFT,
    )


class ScheduledCheckRunScoreRule(Protocol):
    """A rule a scheduled check run score must pass. Check returns its problems, or none."""

    def check(self, item: ScheduledCheckRunScore) -> list[str]: ...


@dataclass
class ScheduledCheckRunScoreOwnerTeamLengthRule:
    max_length: int

    def check(self, item: ScheduledCheckRunScore) -> list[str]:
        size = len(item.owner_team)
        if size > self.max_length:
            return [f"owner team is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ScheduledCheckRunScoreAllowedLocaleRule:
    allowed: list[str]

    def check(self, item: ScheduledCheckRunScore) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.locale) in self.allowed:
            return [f"locale {item.locale} is too long"]
        return []


@dataclass
class ScheduledCheckRunScoreAccuracyRangeRule:
    min: float
    max: float

    def check(self, item: ScheduledCheckRunScore) -> list[str]:
        value = item.accuracy
        problems: list[str] = []
        if value < self.min:
            problems.append(f"accuracy {value} is below {self.min}")
        if value > self.max:
            problems.append(f"accuracy {value} is above {self.max}")
        return problems


@dataclass
class ScheduledCheckRunScoreCreatedAtRangeRule:
    min: int
    max: int

    def check(self, item: ScheduledCheckRunScore) -> list[str]:
        value = item.created_at
        problems: list[str] = []
        if value < self.min:
            problems.append(f"created at {value} is below {self.min}")
        if value > self.max:
            problems.append(f"created at {value} is above {self.max}")
        return problems


@dataclass
class ScheduledCheckRunScoreValidator:
    """Runs every rule of a scheduled check run score."""

    rules: list[ScheduledCheckRunScoreRule]

    def validate(self, item: ScheduledCheckRunScore) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: ScheduledCheckRunScore) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[ScheduledCheckRunScore]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_scheduled_check_run_score_validator() -> ScheduledCheckRunScoreValidator:
    return ScheduledCheckRunScoreValidator(
        rules=[ScheduledCheckRunScoreOwnerTeamLengthRule(max_length=32), ScheduledCheckRunScoreAllowedLocaleRule(allowed=["fallback", "global", "default"]), ScheduledCheckRunScoreAccuracyRangeRule(min=2.4, max=4933.0), ScheduledCheckRunScoreCreatedAtRangeRule(min=32, max=1000)],
    )


class ScheduledCheckRunScoreStore(Protocol):
    """Keeps scheduled check run scores by code."""

    def find(self, code: str) -> ScheduledCheckRunScore | None: ...

    def save(self, item: ScheduledCheckRunScore) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[ScheduledCheckRunScore]: ...


@dataclass
class MemoryScheduledCheckRunScoreStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, ScheduledCheckRunScore]
    order: list[str]

    def find(self, code: str) -> ScheduledCheckRunScore | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: ScheduledCheckRunScore) -> None:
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

    def list(self) -> list[ScheduledCheckRunScore]:
        out: list[ScheduledCheckRunScore] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_scheduled_check_run_score_store() -> ScheduledCheckRunScoreStore:
    return MemoryScheduledCheckRunScoreStore(items={}, order=[])


@dataclass
class CachedScheduledCheckRunScoreStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryScheduledCheckRunScoreStore
    entries: dict[str, ScheduledCheckRunScore]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> ScheduledCheckRunScore | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> ScheduledCheckRunScore | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: ScheduledCheckRunScore) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[ScheduledCheckRunScore]:
        return self.inner.list()


def new_cached_scheduled_check_run_score_store(
    inner: MemoryScheduledCheckRunScoreStore,
    ttl: int,
    clock: Clock,
) -> ScheduledCheckRunScoreStore:
    return CachedScheduledCheckRunScoreStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class ScheduledCheckRunScoreQuery:
    """Selects scheduled check run scores. Empty fields match all."""

    locale: str
    min_accuracy: float
    statuses: list[str]
    limit: int

    def matches(self, item: ScheduledCheckRunScore) -> bool:
        if self.locale != "" and normalize(item.locale) != normalize(self.locale):
            return False
        if item.accuracy < self.min_accuracy:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[ScheduledCheckRunScore]) -> list[ScheduledCheckRunScore]:
        matched: list[ScheduledCheckRunScore] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_scheduled_check_run_scores(
    store: ScheduledCheckRunScoreStore,
    query: ScheduledCheckRunScoreQuery,
) -> list[ScheduledCheckRunScore]:
    return query.apply(store.list())


@dataclass
class ScheduledCheckRunScoreReport:
    """Totals of scheduled check run scores by locale."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["locale", "count", "total", "share"])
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


def build_scheduled_check_run_score_report(
    title: str,
    items: list[ScheduledCheckRunScore],
    clock: Clock,
) -> ScheduledCheckRunScoreReport:
    groups: dict[str, list[ScheduledCheckRunScore]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[ScheduledCheckRunScore] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.adjusted_total()), 2)
        counts[key] = len(members)
    return ScheduledCheckRunScoreReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def merge_scheduled_check_run_score_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def scheduled_check_run_score_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 96441.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 96441.0:
            break
        spent += amount
        accepted += 1
    return accepted


def classify_scheduled_check_run_score(score: float) -> str:
    """Names the band a scheduled check run score score falls in."""
    if score < 65.3:
        return "low"
    if score < 83.6:
        return "medium"
    return "high"


def probe_scheduled_check_run_score() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("scheduled-check-run-score")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 3)
    except ValueError:
        return -1
    calls += used
    return calls


def summarize_primary_rule_set_manifests_for_score(items: list[PrimaryRuleSetManifest]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.measured_value()
    return totals


def derive_scheduled_check_run_scores_from_manifest(
    items: list[PrimaryRuleSetManifest],
) -> list[ScheduledCheckRunScore]:
    out: list[ScheduledCheckRunScore] = []
    for item in items:
        derived = new_scheduled_check_run_score(item.code + "-draft", item.label())
        out.append(derived)
    return out


def estimate_scheduled_check_run_score(item: ScheduledCheckRunScore) -> float:
    return weighted_rule_set_profile_weight(5, True)

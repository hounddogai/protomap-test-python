"""Strict tag policy forecasts: the record, its validation rules, stores, views, workflow, policies, and what it
derives from other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.catalogops.classification.draft.classification_draft import (
    ClassificationDraft,
    normalize_classification_draft_code,
)
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take, unique_strings
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize, truncate


class StrictTagPolicyForecastStatus(StrEnum):
    """Where a strict tag policy forecast is in its life cycle."""

    DRAFT = "draft"
    PENDING = "pending"
    ACTIVE = "active"
    SUSPENDED = "suspended"
    CLOSED = "closed"


@dataclass
class StrictTagPolicyForecast:
    """One strict tag policy forecast, with what the planners need to act on it."""

    code: str
    title: str
    cost: float
    channel: str
    margin: float
    approved: bool
    reviewer: str
    null_ratio: float
    owner_team: str
    attempts: int
    status: StrictTagPolicyForecastStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case StrictTagPolicyForecastStatus.CLOSED:
                return True
        return False

    def can_move_to(self, next_: StrictTagPolicyForecastStatus) -> bool:
        match self.status:
            case StrictTagPolicyForecastStatus.DRAFT:
                match next_:
                    case StrictTagPolicyForecastStatus.SUSPENDED:
                        return True
                return False
            case StrictTagPolicyForecastStatus.PENDING:
                match next_:
                    case StrictTagPolicyForecastStatus.ACTIVE | StrictTagPolicyForecastStatus.SUSPENDED:
                        return True
                return False
            case StrictTagPolicyForecastStatus.ACTIVE:
                match next_:
                    case StrictTagPolicyForecastStatus.SUSPENDED | StrictTagPolicyForecastStatus.CLOSED:
                        return True
                return False
            case StrictTagPolicyForecastStatus.SUSPENDED:
                match next_:
                    case StrictTagPolicyForecastStatus.CLOSED:
                        return True
                return False
        return False

    def move_to(self, next_: StrictTagPolicyForecastStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"strict tag policy forecast {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code} / {self.title}"

    def net_value(self) -> float:
        return round(self.cost - self.margin, 2)

    def copy(self) -> StrictTagPolicyForecast:
        return StrictTagPolicyForecast(
            code=self.code,
            title=self.title,
            cost=self.cost,
            channel=self.channel,
            margin=self.margin,
            approved=self.approved,
            reviewer=self.reviewer,
            null_ratio=self.null_ratio,
            owner_team=self.owner_team,
            attempts=self.attempts,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.channel)


def new_strict_tag_policy_forecast(code: str, title: str) -> StrictTagPolicyForecast:
    """Starts a strict tag policy forecast in status draft."""
    return StrictTagPolicyForecast(
        code=code,
        title=title,
        cost=0.0,
        channel="",
        margin=0.0,
        approved=False,
        reviewer="",
        null_ratio=0.0,
        owner_team="",
        attempts=0,
        status=StrictTagPolicyForecastStatus.DRAFT,
    )


class StrictTagPolicyForecastRule(Protocol):
    """A rule a strict tag policy forecast must pass. Check returns its problems, or none."""

    def check(self, item: StrictTagPolicyForecast) -> list[str]: ...


@dataclass
class StrictTagPolicyForecastApprovedGuardRule:
    limit: float

    def check(self, item: StrictTagPolicyForecast) -> list[str]:
        if item.approved and item.cost > self.limit:
            return [f"cost {item.cost} exceeds {self.limit} while approved"]
        return []


@dataclass
class StrictTagPolicyForecastReviewerLengthRule:
    max_length: int

    def check(self, item: StrictTagPolicyForecast) -> list[str]:
        size = len(item.reviewer)
        if size > self.max_length:
            return [f"reviewer is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class StrictTagPolicyForecastTitleLengthRule:
    max_length: int

    def check(self, item: StrictTagPolicyForecast) -> list[str]:
        size = len(item.title)
        if size > self.max_length:
            return [f"title is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class StrictTagPolicyForecastValidator:
    """Runs every rule of a strict tag policy forecast."""

    rules: list[StrictTagPolicyForecastRule]

    def validate(self, item: StrictTagPolicyForecast) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: StrictTagPolicyForecast) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[StrictTagPolicyForecast]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_strict_tag_policy_forecast_validator() -> StrictTagPolicyForecastValidator:
    return StrictTagPolicyForecastValidator(
        rules=[StrictTagPolicyForecastApprovedGuardRule(limit=4.8), StrictTagPolicyForecastReviewerLengthRule(max_length=1000), StrictTagPolicyForecastTitleLengthRule(max_length=120)],
    )


class StrictTagPolicyForecastStore(Protocol):
    """Keeps strict tag policy forecasts by code."""

    def find(self, code: str) -> StrictTagPolicyForecast | None: ...

    def save(self, item: StrictTagPolicyForecast) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[StrictTagPolicyForecast]: ...


@dataclass
class MemoryStrictTagPolicyForecastStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, StrictTagPolicyForecast]
    order: list[str]

    def find(self, code: str) -> StrictTagPolicyForecast | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: StrictTagPolicyForecast) -> None:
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

    def list(self) -> list[StrictTagPolicyForecast]:
        out: list[StrictTagPolicyForecast] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_strict_tag_policy_forecast_store() -> StrictTagPolicyForecastStore:
    return MemoryStrictTagPolicyForecastStore(items={}, order=[])


@dataclass
class CachedStrictTagPolicyForecastStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryStrictTagPolicyForecastStore
    entries: dict[str, StrictTagPolicyForecast]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> StrictTagPolicyForecast | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> StrictTagPolicyForecast | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: StrictTagPolicyForecast) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[StrictTagPolicyForecast]:
        return self.inner.list()


def new_cached_strict_tag_policy_forecast_store(
    inner: MemoryStrictTagPolicyForecastStore,
    ttl: int,
    clock: Clock,
) -> StrictTagPolicyForecastStore:
    return CachedStrictTagPolicyForecastStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class StrictTagPolicyForecastQuery:
    """Selects strict tag policy forecasts. Empty fields match all."""

    channel: str
    min_margin: float
    statuses: list[str]
    limit: int

    def matches(self, item: StrictTagPolicyForecast) -> bool:
        if self.channel != "" and normalize(item.channel) != normalize(self.channel):
            return False
        if item.margin < self.min_margin:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[StrictTagPolicyForecast]) -> list[StrictTagPolicyForecast]:
        matched: list[StrictTagPolicyForecast] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_strict_tag_policy_forecasts(
    store: StrictTagPolicyForecastStore,
    query: StrictTagPolicyForecastQuery,
) -> list[StrictTagPolicyForecast]:
    return query.apply(store.list())


@dataclass
class StrictTagPolicyForecastView:
    """How screens and exports show a strict tag policy forecast."""

    code: str
    title: str
    cost: str
    channel: str
    margin_text: str
    approved_text: str
    reviewer_text: str
    null_ratio: str
    owner_team_text: str
    attempts_text: str
    status_label: str


def to_strict_tag_policy_forecast_view(item: StrictTagPolicyForecast) -> StrictTagPolicyForecastView:
    return StrictTagPolicyForecastView(
        code=item.code,
        title=item.title,
        cost=format(item.cost, ".2f"),
        channel=truncate(item.channel, 120),
        margin_text=format(item.margin, ".2f"),
        approved_text=f"{item.approved}",
        reviewer_text=item.reviewer,
        null_ratio=format(item.null_ratio, ".2f"),
        owner_team_text=item.owner_team,
        attempts_text=str(item.attempts),
        status_label=f"{item.status}".upper(),
    )


def to_strict_tag_policy_forecast_views(items: list[StrictTagPolicyForecast]) -> list[StrictTagPolicyForecastView]:
    views: list[StrictTagPolicyForecastView] = []
    for item in items:
        views.append(to_strict_tag_policy_forecast_view(item))
    return views


def sum_strict_tag_policy_forecast_view(view: StrictTagPolicyForecastView) -> float:
    parsed_cost = float(view.cost)
    parsed_margin = float(view.margin_text)
    parsed_null_ratio = float(view.null_ratio)
    return parsed_cost + parsed_margin + parsed_null_ratio


@dataclass
class StrictTagPolicyForecastDesk:
    """Moves strict tag policy forecasts through their life cycle and keeps a journal of what it did."""

    store: StrictTagPolicyForecastStore
    validator: StrictTagPolicyForecastValidator
    clock: Clock
    journal: list[str]

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def advance(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"strict tag policy forecast {code} not found")
        self.validator.require_valid(item)
        item.move_to(StrictTagPolicyForecastStatus.PENDING)
        self.store.save(item)
        self._note(f"{code} is pending")

    def retire(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"strict tag policy forecast {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(StrictTagPolicyForecastStatus.CLOSED)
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


def new_strict_tag_policy_forecast_desk(
    store: StrictTagPolicyForecastStore,
    clock: Clock,
) -> StrictTagPolicyForecastDesk:
    return StrictTagPolicyForecastDesk(
        store=store,
        validator=default_strict_tag_policy_forecast_validator(),
        clock=clock,
        journal=[],
    )


def strict_tag_policy_forecast_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 44299.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 44299.0:
            break
        spent += amount
        accepted += 1
    return accepted


def merge_strict_tag_policy_forecast_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def probe_strict_tag_policy_forecast() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("strict-tag-policy-forecast")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 5)
    except ValueError:
        return -1
    calls += used
    return calls


def summarize_classification_drafts_for_forecast(items: list[ClassificationDraft]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.weighted_value()
    return totals


def derive_strict_tag_policy_forecasts_from_draft(
    items: list[ClassificationDraft],
) -> list[StrictTagPolicyForecast]:
    out: list[StrictTagPolicyForecast] = []
    for item in items:
        derived = new_strict_tag_policy_forecast(item.code + "-next", item.display_label())
        out.append(derived)
    return out


def normalize_strict_tag_policy_forecast(item: StrictTagPolicyForecast) -> str:
    return normalize_classification_draft_code(item.code)

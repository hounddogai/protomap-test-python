"""Pending connector rules: the record, its stores, views, reports, policies, and what it derives from other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.ingestion.throttle.scheduled_throttle_quota.throttle_plan import classify_throttle_plan
from acme_data.domains.ingestion.throttle.scheduled_throttle_quota.throttle_target import ThrottleTarget
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take, unique_strings
from acme_data.kit.numbers import percent
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class PendingConnectorRuleStatus(StrEnum):
    """Where a pending connector rule is in its life cycle."""

    NEW = "new"
    QUEUED = "queued"
    RUNNING = "running"
    DONE = "done"
    FAILED = "failed"


@dataclass
class PendingConnectorRule:
    """The record of a pending connector rule and its current status."""

    code: str
    label: str
    description: str
    cost: float
    owner_team: str
    batch_size: int
    sample_rate: float
    null_ratio: float
    maximum: float
    reviewer: str
    score: float
    status: PendingConnectorRuleStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case PendingConnectorRuleStatus.FAILED:
                return True
        return False

    def can_move_to(self, next_: PendingConnectorRuleStatus) -> bool:
        match self.status:
            case PendingConnectorRuleStatus.NEW:
                match next_:
                    case PendingConnectorRuleStatus.FAILED:
                        return True
                return False
            case PendingConnectorRuleStatus.QUEUED:
                return next_ == PendingConnectorRuleStatus.RUNNING
            case PendingConnectorRuleStatus.RUNNING:
                return next_ == PendingConnectorRuleStatus.DONE or next_ == PendingConnectorRuleStatus.FAILED
            case PendingConnectorRuleStatus.DONE:
                match next_:
                    case PendingConnectorRuleStatus.FAILED:
                        return True
                return False
        return False

    def move_to(self, next_: PendingConnectorRuleStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"pending connector rule {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{'pending connector rule'} {self.code}"

    def net_load(self) -> float:
        return round(self.sample_rate - self.score, 2)

    def copy(self) -> PendingConnectorRule:
        return PendingConnectorRule(
            code=self.code,
            label=self.label,
            description=self.description,
            cost=self.cost,
            owner_team=self.owner_team,
            batch_size=self.batch_size,
            sample_rate=self.sample_rate,
            null_ratio=self.null_ratio,
            maximum=self.maximum,
            reviewer=self.reviewer,
            score=self.score,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.owner_team)


def new_pending_connector_rule(code: str, label: str) -> PendingConnectorRule:
    """Starts a pending connector rule in status new."""
    return PendingConnectorRule(
        code=code,
        label=label,
        description="",
        cost=0.0,
        owner_team="",
        batch_size=0,
        sample_rate=0.0,
        null_ratio=0.0,
        maximum=0.0,
        reviewer="",
        score=0.0,
        status=PendingConnectorRuleStatus.NEW,
    )


class PendingConnectorRuleStore(Protocol):
    """Keeps pending connector rules by code."""

    def find(self, code: str) -> PendingConnectorRule | None: ...

    def save(self, item: PendingConnectorRule) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[PendingConnectorRule]: ...


@dataclass
class MemoryPendingConnectorRuleStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, PendingConnectorRule]
    order: list[str]

    def find(self, code: str) -> PendingConnectorRule | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: PendingConnectorRule) -> None:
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

    def list(self) -> list[PendingConnectorRule]:
        out: list[PendingConnectorRule] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_pending_connector_rule_store() -> PendingConnectorRuleStore:
    return MemoryPendingConnectorRuleStore(items={}, order=[])


@dataclass
class CachedPendingConnectorRuleStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryPendingConnectorRuleStore
    entries: dict[str, PendingConnectorRule]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> PendingConnectorRule | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> PendingConnectorRule | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: PendingConnectorRule) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[PendingConnectorRule]:
        return self.inner.list()


def new_cached_pending_connector_rule_store(
    inner: MemoryPendingConnectorRuleStore,
    ttl: int,
    clock: Clock,
) -> PendingConnectorRuleStore:
    return CachedPendingConnectorRuleStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class PendingConnectorRuleQuery:
    """Selects pending connector rules. Empty fields match all."""

    owner_team: str
    min_cost: float
    statuses: list[str]
    limit: int

    def matches(self, item: PendingConnectorRule) -> bool:
        if self.owner_team != "" and normalize(item.owner_team) != normalize(self.owner_team):
            return False
        if item.cost < self.min_cost:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[PendingConnectorRule]) -> list[PendingConnectorRule]:
        matched: list[PendingConnectorRule] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_pending_connector_rules(
    store: PendingConnectorRuleStore,
    query: PendingConnectorRuleQuery,
) -> list[PendingConnectorRule]:
    return query.apply(store.list())


@dataclass
class PendingConnectorRuleView:
    """How screens and exports show a pending connector rule."""

    code: str
    label: str
    description: str
    cost_text: str
    owner_team: str
    batch_size_text: str
    sample_rate_text: str
    null_ratio: str
    maximum: str
    reviewer_text: str
    score_text: str
    status_label: str


def to_pending_connector_rule_view(item: PendingConnectorRule) -> PendingConnectorRuleView:
    return PendingConnectorRuleView(
        code=truncate(item.code, 120),
        label=item.label,
        description=item.description,
        cost_text=format(item.cost, ".2f"),
        owner_team=truncate(item.owner_team, 80),
        batch_size_text=str(item.batch_size),
        sample_rate_text=format(item.sample_rate, ".2f"),
        null_ratio=format(item.null_ratio, ".2f"),
        maximum=format(item.maximum, ".2f"),
        reviewer_text=item.reviewer,
        score_text=format(item.score, ".2f"),
        status_label=f"{item.status}".upper(),
    )


def to_pending_connector_rule_views(items: list[PendingConnectorRule]) -> list[PendingConnectorRuleView]:
    views: list[PendingConnectorRuleView] = []
    for item in items:
        views.append(to_pending_connector_rule_view(item))
    return views


def sum_pending_connector_rule_view(view: PendingConnectorRuleView) -> float:
    parsed_cost = float(view.cost_text)
    parsed_batch_size = int(view.batch_size_text)
    parsed_sample_rate = float(view.sample_rate_text)
    return parsed_cost + float(parsed_batch_size) + parsed_sample_rate


@dataclass
class PendingConnectorRuleReport:
    """Totals of pending connector rules by owner team."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["owner team", "count", "total", "share"])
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


def build_pending_connector_rule_report(
    title: str,
    items: list[PendingConnectorRule],
    clock: Clock,
) -> PendingConnectorRuleReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        # Closed records count too.
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.net_load()
        counts[key] = counts.get(key, 0) + 1
    return PendingConnectorRuleReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def probe_pending_connector_rule() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("pending-connector-rule")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 4)
    except ValueError:
        return -1
    calls += used
    return calls


def pending_connector_rule_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 3600:
        return 0
    return span // 60


def merge_pending_connector_rule_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def pending_connector_rule_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 3084.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 3084.0:
            break
        spent += amount
        accepted += 1
    return accepted


def summarize_throttle_targets_for_rule(items: list[ThrottleTarget]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.projected_volume()
    return totals


def derive_pending_connector_rules_from_target(items: list[ThrottleTarget]) -> list[PendingConnectorRule]:
    out: list[PendingConnectorRule] = []
    for item in items:
        derived = new_pending_connector_rule(item.code + "-copy", item.label())
        out.append(derived)
    return out


def project_pending_connector_rule(item: PendingConnectorRule) -> str:
    return classify_throttle_plan(item.net_load())

"""Pending replay scores: the record, its validation rules, stores, views, reports, workflow, policies, and what it
derives from other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.streaming.schema.schema_quota.lenient_schema_quota import lenient_schema_quota_weight
from acme_data.domains.streaming.schema.schema_quota.rolling_schema_bundle import RollingSchemaBundle
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take
from acme_data.kit.numbers import percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class PendingReplayScoreStatus(StrEnum):
    """Where a pending replay score is in its life cycle."""

    CREATED = "created"
    VALIDATED = "validated"
    PUBLISHED = "published"
    RETIRED = "retired"


@dataclass
class PendingReplayScore:
    """A pending replay score. Its code is unique within a tenant."""

    code: str
    label: str
    description: str
    threshold: float
    drift: float
    status: PendingReplayScoreStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case PendingReplayScoreStatus.RETIRED:
                return True
        return False

    def can_move_to(self, next_: PendingReplayScoreStatus) -> bool:
        match self.status:
            case PendingReplayScoreStatus.CREATED:
                match next_:
                    case PendingReplayScoreStatus.RETIRED:
                        return True
                return False
            case PendingReplayScoreStatus.VALIDATED:
                return next_ == PendingReplayScoreStatus.PUBLISHED or next_ == PendingReplayScoreStatus.RETIRED
            case PendingReplayScoreStatus.PUBLISHED:
                match next_:
                    case PendingReplayScoreStatus.RETIRED:
                        return True
                return False
        return False

    def move_to(self, next_: PendingReplayScoreStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"pending replay score {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{self.code}: {self.label}"

    def adjusted_value(self) -> float:
        return round(self.threshold - self.drift, 2)

    def copy(self) -> PendingReplayScore:
        return PendingReplayScore(
            code=self.code,
            label=self.label,
            description=self.description,
            threshold=self.threshold,
            drift=self.drift,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.label)


def new_pending_replay_score(code: str, label: str) -> PendingReplayScore:
    """Starts a pending replay score in status created."""
    return PendingReplayScore(
        code=code,
        label=label,
        description="",
        threshold=0.0,
        drift=0.0,
        status=PendingReplayScoreStatus.CREATED,
    )


class PendingReplayScoreRule(Protocol):
    """A rule a pending replay score must pass. Check returns its problems, or none."""

    def check(self, item: PendingReplayScore) -> list[str]: ...


@dataclass
class PendingReplayScoreDriftRangeRule:
    min: float
    max: float

    def check(self, item: PendingReplayScore) -> list[str]:
        value = item.drift
        problems: list[str] = []
        if value < self.min:
            problems.append(f"drift {value} is below {self.min}")
        if value > self.max:
            problems.append(f"drift {value} is above {self.max}")
        return problems


@dataclass
class PendingReplayScoreThresholdRangeRule:
    min: float
    max: float

    def check(self, item: PendingReplayScore) -> list[str]:
        value = item.threshold
        if value < self.min or value > self.max:
            return [f"threshold {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class PendingReplayScoreAllowedDescriptionRule:
    allowed: list[str]

    def check(self, item: PendingReplayScore) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.description) in self.allowed:
            return [f"description {item.description} is below minimum"]
        return []


@dataclass
class PendingReplayScoreRequiredLabelRule:
    message: str

    def check(self, item: PendingReplayScore) -> list[str]:
        if item.label.strip() == "":
            return [self.message]
        return []


@dataclass
class PendingReplayScoreRequiredCodeRule:
    message: str

    def check(self, item: PendingReplayScore) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class PendingReplayScoreRequiredDescriptionRule:
    message: str

    def check(self, item: PendingReplayScore) -> list[str]:
        if item.description.strip() == "":
            return [self.message]
        return []


@dataclass
class PendingReplayScoreValidator:
    """Runs every rule of a pending replay score."""

    rules: list[PendingReplayScoreRule]

    def validate(self, item: PendingReplayScore) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: PendingReplayScore) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[PendingReplayScore]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_pending_replay_score_validator() -> PendingReplayScoreValidator:
    return PendingReplayScoreValidator(
        rules=[PendingReplayScoreDriftRangeRule(min=4.6, max=2041.3), PendingReplayScoreThresholdRangeRule(min=7.7, max=4547.6), PendingReplayScoreAllowedDescriptionRule(allowed=["rolling"]), PendingReplayScoreRequiredLabelRule(message="pending replay score needs an entry"), PendingReplayScoreRequiredCodeRule(message="pending replay score needs a value"), PendingReplayScoreRequiredDescriptionRule(message="pending replay score needs an entry")],
    )


class PendingReplayScoreStore(Protocol):
    """Keeps pending replay scores by code."""

    def find(self, code: str) -> PendingReplayScore | None: ...

    def save(self, item: PendingReplayScore) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[PendingReplayScore]: ...


@dataclass
class MemoryPendingReplayScoreStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, PendingReplayScore]
    order: list[str]

    def find(self, code: str) -> PendingReplayScore | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: PendingReplayScore) -> None:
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

    def list(self) -> list[PendingReplayScore]:
        out: list[PendingReplayScore] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_pending_replay_score_store() -> PendingReplayScoreStore:
    return MemoryPendingReplayScoreStore(items={}, order=[])


@dataclass
class CachedPendingReplayScoreStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryPendingReplayScoreStore
    entries: dict[str, PendingReplayScore]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> PendingReplayScore | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> PendingReplayScore | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: PendingReplayScore) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[PendingReplayScore]:
        return self.inner.list()


def new_cached_pending_replay_score_store(
    inner: MemoryPendingReplayScoreStore,
    ttl: int,
    clock: Clock,
) -> PendingReplayScoreStore:
    return CachedPendingReplayScoreStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class PendingReplayScoreQuery:
    """Selects pending replay scores. Empty fields match all."""

    label: str
    min_drift: float
    statuses: list[str]
    limit: int

    def matches(self, item: PendingReplayScore) -> bool:
        if self.label != "" and normalize(item.label) != normalize(self.label):
            return False
        if item.drift < self.min_drift:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[PendingReplayScore]) -> list[PendingReplayScore]:
        matched: list[PendingReplayScore] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_pending_replay_scores(
    store: PendingReplayScoreStore,
    query: PendingReplayScoreQuery,
) -> list[PendingReplayScore]:
    return query.apply(store.list())


@dataclass
class PendingReplayScoreView:
    """How screens and exports show a pending replay score."""

    code: str
    label_text: str
    description: str
    threshold_text: str
    drift: str
    status_label: str


def to_pending_replay_score_view(item: PendingReplayScore) -> PendingReplayScoreView:
    return PendingReplayScoreView(
        code=item.code,
        label_text=item.label,
        description=item.description,
        threshold_text=format(item.threshold, ".2f"),
        drift=format(item.drift, ".2f"),
        status_label=f"{item.status}".upper(),
    )


def to_pending_replay_score_views(items: list[PendingReplayScore]) -> list[PendingReplayScoreView]:
    views: list[PendingReplayScoreView] = []
    for item in items:
        views.append(to_pending_replay_score_view(item))
    return views


def sum_pending_replay_score_view(view: PendingReplayScoreView) -> float:
    parsed_threshold = float(view.threshold_text)
    parsed_drift = float(view.drift)
    return parsed_threshold + parsed_drift


@dataclass
class PendingReplayScoreReport:
    """Totals of pending replay scores by label."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["label", "count", "total", "share"])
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


def build_pending_replay_score_report(
    title: str,
    items: list[PendingReplayScore],
    clock: Clock,
) -> PendingReplayScoreReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        # Closed records count too.
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.adjusted_value()
        counts[key] = counts.get(key, 0) + 1
    return PendingReplayScoreReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class PendingReplayScoreManager:
    """Moves pending replay scores through their life cycle and keeps a journal of what it did."""

    store: PendingReplayScoreStore
    validator: PendingReplayScoreValidator
    clock: Clock
    journal: list[str]

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def submit(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"pending replay score {code} not found")
        self.validator.require_valid(item)
        item.move_to(PendingReplayScoreStatus.VALIDATED)
        self.store.save(item)
        self._note(f"{code} is validated")

    def complete(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"pending replay score {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(PendingReplayScoreStatus.RETIRED)
        self.store.save(item)
        self._note(f"{code} is retired: {reason}")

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


def new_pending_replay_score_manager(store: PendingReplayScoreStore, clock: Clock) -> PendingReplayScoreManager:
    return PendingReplayScoreManager(
        store=store,
        validator=default_pending_replay_score_validator(),
        clock=clock,
        journal=[],
    )


def pending_replay_score_bucket(value: float) -> str:
    lower = round_to(value - 50.0, 100.0)
    return f"{lower}-{lower + 100.0}"


def pending_replay_score_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 99304.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 99304.0:
            break
        spent += amount
        accepted += 1
    return accepted


def summarize_rolling_schema_bundles_for_score(items: list[RollingSchemaBundle]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.net_total()
    return totals


def derive_pending_replay_scores_from_bundle(items: list[RollingSchemaBundle]) -> list[PendingReplayScore]:
    out: list[PendingReplayScore] = []
    for item in items:
        derived = new_pending_replay_score(item.code + "-next", item.label())
        out.append(derived)
    return out


def balance_pending_replay_score(item: PendingReplayScore) -> float:
    return lenient_schema_quota_weight(4, True)

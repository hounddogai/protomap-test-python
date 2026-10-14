"""Regional feature view scores: the record, its validation rules, stores, views, reports, workflow, and policies.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take, unique_strings
from acme_data.kit.numbers import percent, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class RegionalFeatureViewScoreStatus(StrEnum):
    """Where a regional feature view score is in its life cycle."""

    NEW = "new"
    QUEUED = "queued"
    RUNNING = "running"
    DONE = "done"
    FAILED = "failed"


@dataclass
class RegionalFeatureViewScore:
    """One regional feature view score, with what the planners need to act on it."""

    code: str
    label: str
    updated_at: int
    grace_days: int
    maximum: float
    status: RegionalFeatureViewScoreStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case RegionalFeatureViewScoreStatus.FAILED:
                return True
        return False

    def can_move_to(self, next_: RegionalFeatureViewScoreStatus) -> bool:
        match self.status:
            case RegionalFeatureViewScoreStatus.NEW:
                match next_:
                    case RegionalFeatureViewScoreStatus.DONE:
                        return True
                return False
            case RegionalFeatureViewScoreStatus.QUEUED:
                match next_:
                    case RegionalFeatureViewScoreStatus.DONE | RegionalFeatureViewScoreStatus.FAILED:
                        return True
                return False
            case RegionalFeatureViewScoreStatus.RUNNING:
                return next_ == RegionalFeatureViewScoreStatus.DONE or next_ == RegionalFeatureViewScoreStatus.FAILED
            case RegionalFeatureViewScoreStatus.DONE:
                return next_ == RegionalFeatureViewScoreStatus.FAILED
        return False

    def move_to(self, next_: RegionalFeatureViewScoreStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"regional feature view score {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.updated_at = int(time.time())

    def display_label(self) -> str:
        return f"{'regional feature view score'} {self.code}"

    def net_total(self) -> float:
        return round(float(self.grace_days) * float(self.updated_at), 2)

    def copy(self) -> RegionalFeatureViewScore:
        return RegionalFeatureViewScore(
            code=self.code,
            label=self.label,
            updated_at=self.updated_at,
            grace_days=self.grace_days,
            maximum=self.maximum,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.label)


def new_regional_feature_view_score(code: str, label: str) -> RegionalFeatureViewScore:
    """Starts a regional feature view score in status new."""
    return RegionalFeatureViewScore(
        code=code,
        label=label,
        updated_at=0,
        grace_days=0,
        maximum=0.0,
        status=RegionalFeatureViewScoreStatus.NEW,
    )


class RegionalFeatureViewScoreRule(Protocol):
    """A rule a regional feature view score must pass. Check returns its problems, or none."""

    def check(self, item: RegionalFeatureViewScore) -> list[str]: ...


@dataclass
class RegionalFeatureViewScoreAllowedLabelRule:
    allowed: list[str]

    def check(self, item: RegionalFeatureViewScore) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.label) in self.allowed:
            return [f"label {item.label} is stale"]
        return []


@dataclass
class RegionalFeatureViewScoreCodeLengthRule:
    max_length: int

    def check(self, item: RegionalFeatureViewScore) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class RegionalFeatureViewScoreLabelLengthRule:
    max_length: int

    def check(self, item: RegionalFeatureViewScore) -> list[str]:
        size = len(item.label)
        if size > self.max_length:
            return [f"label is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class RegionalFeatureViewScoreValidator:
    """Runs every rule of a regional feature view score."""

    rules: list[RegionalFeatureViewScoreRule]

    def validate(self, item: RegionalFeatureViewScore) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: RegionalFeatureViewScore) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[RegionalFeatureViewScore]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_regional_feature_view_score_validator() -> RegionalFeatureViewScoreValidator:
    return RegionalFeatureViewScoreValidator(
        rules=[RegionalFeatureViewScoreAllowedLabelRule(allowed=["legacy", "scheduled", "default"]), RegionalFeatureViewScoreCodeLengthRule(max_length=16), RegionalFeatureViewScoreLabelLengthRule(max_length=80)],
    )


class RegionalFeatureViewScoreStore(Protocol):
    """Keeps regional feature view scores by code."""

    def find(self, code: str) -> RegionalFeatureViewScore | None: ...

    def save(self, item: RegionalFeatureViewScore) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[RegionalFeatureViewScore]: ...


@dataclass
class MemoryRegionalFeatureViewScoreStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, RegionalFeatureViewScore]
    order: list[str]

    def find(self, code: str) -> RegionalFeatureViewScore | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: RegionalFeatureViewScore) -> None:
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

    def list(self) -> list[RegionalFeatureViewScore]:
        out: list[RegionalFeatureViewScore] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_regional_feature_view_score_store() -> RegionalFeatureViewScoreStore:
    return MemoryRegionalFeatureViewScoreStore(items={}, order=[])


@dataclass
class CachedRegionalFeatureViewScoreStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryRegionalFeatureViewScoreStore
    entries: dict[str, RegionalFeatureViewScore]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> RegionalFeatureViewScore | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> RegionalFeatureViewScore | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: RegionalFeatureViewScore) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[RegionalFeatureViewScore]:
        return self.inner.list()


def new_cached_regional_feature_view_score_store(
    inner: MemoryRegionalFeatureViewScoreStore,
    ttl: int,
    clock: Clock,
) -> RegionalFeatureViewScoreStore:
    return CachedRegionalFeatureViewScoreStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class RegionalFeatureViewScoreQuery:
    """Selects regional feature view scores. Empty fields match all."""

    label: str
    min_grace_days: int
    statuses: list[str]
    limit: int

    def matches(self, item: RegionalFeatureViewScore) -> bool:
        if self.label != "" and normalize(item.label) != normalize(self.label):
            return False
        if item.grace_days < self.min_grace_days:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[RegionalFeatureViewScore]) -> list[RegionalFeatureViewScore]:
        matched: list[RegionalFeatureViewScore] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_regional_feature_view_scores(
    store: RegionalFeatureViewScoreStore,
    query: RegionalFeatureViewScoreQuery,
) -> list[RegionalFeatureViewScore]:
    return query.apply(store.list())


@dataclass
class RegionalFeatureViewScoreView:
    """How screens and exports show a regional feature view score."""

    code: str
    label_text: str
    updated_at: str
    grace_days_text: str
    maximum: str
    status_label: str


def to_regional_feature_view_score_view(item: RegionalFeatureViewScore) -> RegionalFeatureViewScoreView:
    return RegionalFeatureViewScoreView(
        code=item.code,
        label_text=truncate(item.label, 120),
        updated_at=str(item.updated_at),
        grace_days_text=str(item.grace_days),
        maximum=format(item.maximum, ".2f"),
        status_label=f"{item.status}".upper(),
    )


def to_regional_feature_view_score_views(
    items: list[RegionalFeatureViewScore],
) -> list[RegionalFeatureViewScoreView]:
    views: list[RegionalFeatureViewScoreView] = []
    for item in items:
        views.append(to_regional_feature_view_score_view(item))
    return views


def sum_regional_feature_view_score_view(view: RegionalFeatureViewScoreView) -> float:
    parsed_updated_at = int(view.updated_at)
    parsed_grace_days = int(view.grace_days_text)
    parsed_maximum = float(view.maximum)
    return float(parsed_updated_at) + float(parsed_grace_days) + parsed_maximum


@dataclass
class RegionalFeatureViewScoreReport:
    """Totals of regional feature view scores by label."""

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


def build_regional_feature_view_score_report(
    title: str,
    items: list[RegionalFeatureViewScore],
    clock: Clock,
) -> RegionalFeatureViewScoreReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        # Closed records count too.
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.net_total()
        counts[key] = counts.get(key, 0) + 1
    return RegionalFeatureViewScoreReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class RegionalFeatureViewScoreWorkflow:
    """Moves regional feature view scores through their life cycle and keeps a journal of what it did."""

    store: RegionalFeatureViewScoreStore
    validator: RegionalFeatureViewScoreValidator
    clock: Clock
    journal: list[str]

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def advance(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"regional feature view score {code} not found")
        self.validator.require_valid(item)
        item.move_to(RegionalFeatureViewScoreStatus.QUEUED)
        self.store.save(item)
        self._note(f"{code} is queued")

    def finish(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"regional feature view score {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(RegionalFeatureViewScoreStatus.FAILED)
        self.store.save(item)
        self._note(f"{code} is failed: {reason}")

    def review_stale(self, cutoff: int) -> int:
        changed = 0
        for item in self.store.list():
            if item.is_terminal():
                continue
            if item.updated_at > cutoff:
                continue
            problems = self.validator.validate(item)
            if len(problems) == 0:
                continue
            self._note(f"{item.code} needs attention: {', '.join(problems)}")
            changed += 1
        return changed


def new_regional_feature_view_score_workflow(
    store: RegionalFeatureViewScoreStore,
    clock: Clock,
) -> RegionalFeatureViewScoreWorkflow:
    return RegionalFeatureViewScoreWorkflow(
        store=store,
        validator=default_regional_feature_view_score_validator(),
        clock=clock,
        journal=[],
    )


def regional_feature_view_score_bucket(value: float) -> str:
    lower = round_to(value - 12.5, 25.0)
    return f"{lower}-{lower + 25.0}"


def probe_regional_feature_view_score() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("regional-feature-view-score")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 4)
    except ValueError:
        return -1
    calls += used
    return calls


def normalize_regional_feature_view_score_code(code: str) -> str:
    """Puts a regional feature view score code in its canonical RFVS- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("RFVS-"):
        return clean
    return f"RFVS-{clean.replace(' ', '-')}"


def merge_regional_feature_view_score_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)

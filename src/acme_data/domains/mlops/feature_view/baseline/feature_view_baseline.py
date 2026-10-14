"""Feature view baselines: the record, its validation rules, stores, reports, workflow, policies, and what it derives
from other records.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.mlops.shadow.assignment.manual_shadow_budget import ManualShadowBudget
from acme_data.domains.mlops.shadow.assignment.primary_shadow_assignment import classify_primary_shadow_assignment
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take, unique_strings
from acme_data.kit.numbers import percent
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class FeatureViewBaselineStatus(StrEnum):
    """Where a feature view baseline is in its life cycle."""

    REQUESTED = "requested"
    GRANTED = "granted"
    REVOKED = "revoked"
    EXPIRED = "expired"


@dataclass
class FeatureViewBaseline:
    """One feature view baseline, with what the planners need to act on it."""

    code: str
    label: str
    owner_id: str
    ends_at: int
    sample_rate: float
    status: FeatureViewBaselineStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case FeatureViewBaselineStatus.EXPIRED:
                return True
        return False

    def can_move_to(self, next_: FeatureViewBaselineStatus) -> bool:
        match self.status:
            case FeatureViewBaselineStatus.REQUESTED:
                return next_ == FeatureViewBaselineStatus.GRANTED or next_ == FeatureViewBaselineStatus.EXPIRED
            case FeatureViewBaselineStatus.GRANTED:
                match next_:
                    case FeatureViewBaselineStatus.REVOKED | FeatureViewBaselineStatus.EXPIRED:
                        return True
                return False
            case FeatureViewBaselineStatus.REVOKED:
                match next_:
                    case FeatureViewBaselineStatus.EXPIRED:
                        return True
                return False
        return False

    def move_to(self, next_: FeatureViewBaselineStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"feature view baseline {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.ends_at = int(time.time())

    def display_label(self) -> str:
        return f"{'feature view baseline'} {self.code}"

    def projected_value(self) -> float:
        return round(self.sample_rate * float(self.ends_at), 2)

    def copy(self) -> FeatureViewBaseline:
        return FeatureViewBaseline(
            code=self.code,
            label=self.label,
            owner_id=self.owner_id,
            ends_at=self.ends_at,
            sample_rate=self.sample_rate,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.label)


def new_feature_view_baseline(code: str, label: str) -> FeatureViewBaseline:
    """Starts a feature view baseline in status requested."""
    return FeatureViewBaseline(
        code=code,
        label=label,
        owner_id="",
        ends_at=0,
        sample_rate=0.0,
        status=FeatureViewBaselineStatus.REQUESTED,
    )


class FeatureViewBaselineRule(Protocol):
    """A rule a feature view baseline must pass. Check returns its problems, or none."""

    def check(self, item: FeatureViewBaseline) -> list[str]: ...


@dataclass
class FeatureViewBaselineCodePrefixRule:
    prefix: str

    def check(self, item: FeatureViewBaseline) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class FeatureViewBaselineLabelLengthRule:
    max_length: int

    def check(self, item: FeatureViewBaseline) -> list[str]:
        size = len(item.label)
        if size > self.max_length:
            return [f"label is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class FeatureViewBaselineAllowedCodeRule:
    allowed: list[str]

    def check(self, item: FeatureViewBaseline) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.code) in self.allowed:
            return [f"code {item.code} is stale"]
        return []


@dataclass
class FeatureViewBaselineRequiredCodeRule:
    message: str

    def check(self, item: FeatureViewBaseline) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class FeatureViewBaselineRequiredOwnerIdRule:
    message: str

    def check(self, item: FeatureViewBaseline) -> list[str]:
        if item.owner_id.strip() == "":
            return [self.message]
        return []


@dataclass
class FeatureViewBaselineRequiredLabelRule:
    message: str

    def check(self, item: FeatureViewBaseline) -> list[str]:
        if item.label.strip() == "":
            return [self.message]
        return []


@dataclass
class FeatureViewBaselineValidator:
    """Runs every rule of a feature view baseline."""

    rules: list[FeatureViewBaselineRule]

    def validate(self, item: FeatureViewBaseline) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: FeatureViewBaseline) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[FeatureViewBaseline]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_feature_view_baseline_validator() -> FeatureViewBaselineValidator:
    return FeatureViewBaselineValidator(
        rules=[FeatureViewBaselineCodePrefixRule(prefix="REF"), FeatureViewBaselineLabelLengthRule(max_length=86400), FeatureViewBaselineAllowedCodeRule(allowed=["fallback", "weighted", "tiered"]), FeatureViewBaselineRequiredCodeRule(message="feature view baseline needs a value"), FeatureViewBaselineRequiredOwnerIdRule(message="feature view baseline needs this field"), FeatureViewBaselineRequiredLabelRule(message="feature view baseline needs a value")],
    )


class FeatureViewBaselineStore(Protocol):
    """Keeps feature view baselines by code."""

    def find(self, code: str) -> FeatureViewBaseline | None: ...

    def save(self, item: FeatureViewBaseline) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[FeatureViewBaseline]: ...


@dataclass
class MemoryFeatureViewBaselineStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, FeatureViewBaseline]
    order: list[str]

    def find(self, code: str) -> FeatureViewBaseline | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: FeatureViewBaseline) -> None:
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

    def list(self) -> list[FeatureViewBaseline]:
        out: list[FeatureViewBaseline] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_feature_view_baseline_store() -> FeatureViewBaselineStore:
    return MemoryFeatureViewBaselineStore(items={}, order=[])


@dataclass
class CachedFeatureViewBaselineStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryFeatureViewBaselineStore
    entries: dict[str, FeatureViewBaseline]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> FeatureViewBaseline | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> FeatureViewBaseline | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: FeatureViewBaseline) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[FeatureViewBaseline]:
        return self.inner.list()


def new_cached_feature_view_baseline_store(
    inner: MemoryFeatureViewBaselineStore,
    ttl: int,
    clock: Clock,
) -> FeatureViewBaselineStore:
    return CachedFeatureViewBaselineStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class FeatureViewBaselineQuery:
    """Selects feature view baselines. Empty fields match all."""

    label: str
    min_ends_at: int
    statuses: list[str]
    limit: int

    def matches(self, item: FeatureViewBaseline) -> bool:
        if self.label != "" and normalize(item.label) != normalize(self.label):
            return False
        if item.ends_at < self.min_ends_at:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[FeatureViewBaseline]) -> list[FeatureViewBaseline]:
        matched: list[FeatureViewBaseline] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_feature_view_baselines(
    store: FeatureViewBaselineStore,
    query: FeatureViewBaselineQuery,
) -> list[FeatureViewBaseline]:
    return query.apply(store.list())


@dataclass
class FeatureViewBaselineReport:
    """Totals of feature view baselines by label."""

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


def build_feature_view_baseline_report(
    title: str,
    items: list[FeatureViewBaseline],
    clock: Clock,
) -> FeatureViewBaselineReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        if item.is_terminal():
            continue
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.projected_value()
        counts[key] = counts.get(key, 0) + 1
    return FeatureViewBaselineReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class FeatureViewBaselineManager:
    """Moves feature view baselines through their life cycle and keeps a journal of what it did."""

    store: FeatureViewBaselineStore
    validator: FeatureViewBaselineValidator
    clock: Clock
    journal: list[str]

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def advance(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"feature view baseline {code} not found")
        self.validator.require_valid(item)
        item.move_to(FeatureViewBaselineStatus.GRANTED)
        self.store.save(item)
        self._note(f"{code} is granted")

    def close(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"feature view baseline {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(FeatureViewBaselineStatus.EXPIRED)
        self.store.save(item)
        self._note(f"{code} is expired: {reason}")

    def review_stale(self, cutoff: int) -> int:
        changed = 0
        for item in self.store.list():
            if item.is_terminal():
                continue
            if item.ends_at > cutoff:
                continue
            problems = self.validator.validate(item)
            if len(problems) == 0:
                continue
            self._note(f"{item.code} needs attention: {', '.join(problems)}")
            changed += 1
        return changed


def new_feature_view_baseline_manager(store: FeatureViewBaselineStore, clock: Clock) -> FeatureViewBaselineManager:
    return FeatureViewBaselineManager(
        store=store,
        validator=default_feature_view_baseline_validator(),
        clock=clock,
        journal=[],
    )


def merge_feature_view_baseline_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def probe_feature_view_baseline() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("feature-view-baseline")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 3)
    except ValueError:
        return -1
    calls += used
    return calls


def summarize_manual_shadow_budgets_for_baseline(items: list[ManualShadowBudget]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.adjusted_exposure()
    return totals


def derive_feature_view_baselines_from_budget(items: list[ManualShadowBudget]) -> list[FeatureViewBaseline]:
    out: list[FeatureViewBaseline] = []
    for item in items:
        derived = new_feature_view_baseline(item.code + "-next", item.label())
        out.append(derived)
    return out


def merge_feature_view_baseline(item: FeatureViewBaseline) -> str:
    return classify_primary_shadow_assignment(item.projected_value())

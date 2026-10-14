"""Adaptive idle cluster drafts: the record, its validation rules, stores, calculation, views, reports, workflow,
policies, and what it derives from other records.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.costops.budget.budget_snapshot.budget_target import BudgetTarget
from acme_data.domains.costops.budget.budget_snapshot.rolling_budget_allocation import (
    rolling_budget_allocation_bucket,
)
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp, percent
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class AdaptiveIdleClusterDraftStatus(StrEnum):
    """Where a adaptive idle cluster draft is in its life cycle."""

    NEW = "new"
    QUEUED = "queued"
    RUNNING = "running"
    DONE = "done"
    FAILED = "failed"


@dataclass
class AdaptiveIdleClusterDraft:
    """A adaptive idle cluster draft. Its code is unique within a tenant."""

    code: str
    label: str
    starts_at: int
    job_id: str
    title: str
    revision: int
    tags: list[str]
    attributes: dict[str, str]
    status: AdaptiveIdleClusterDraftStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case AdaptiveIdleClusterDraftStatus.FAILED:
                return True
        return False

    def can_move_to(self, next_: AdaptiveIdleClusterDraftStatus) -> bool:
        match self.status:
            case AdaptiveIdleClusterDraftStatus.NEW:
                return next_ == AdaptiveIdleClusterDraftStatus.DONE or next_ == AdaptiveIdleClusterDraftStatus.FAILED
            case AdaptiveIdleClusterDraftStatus.QUEUED:
                return next_ == AdaptiveIdleClusterDraftStatus.RUNNING or next_ == AdaptiveIdleClusterDraftStatus.FAILED
            case AdaptiveIdleClusterDraftStatus.RUNNING:
                match next_:
                    case AdaptiveIdleClusterDraftStatus.DONE:
                        return True
                return False
            case AdaptiveIdleClusterDraftStatus.DONE:
                return next_ == AdaptiveIdleClusterDraftStatus.FAILED
        return False

    def move_to(self, next_: AdaptiveIdleClusterDraftStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"adaptive idle cluster draft {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.starts_at = int(time.time())
        self.revision += 1

    def display_label(self) -> str:
        return f"{'adaptive idle cluster draft'} {self.code}"

    def has_tag(self, tag: str) -> bool:
        for candidate in self.tags:
            if normalize(candidate) == normalize(tag):
                return True
        return False

    def attribute(self, key: str, fallback: str) -> str:
        found = self.attributes.get(key)
        if found is None:
            return fallback
        if found.strip() == "":
            return fallback
        return found

    def weighted_value(self) -> float:
        return round(float(self.revision) - float(self.starts_at), 2)

    def copy(self) -> AdaptiveIdleClusterDraft:
        return AdaptiveIdleClusterDraft(
            code=self.code,
            label=self.label,
            starts_at=self.starts_at,
            job_id=self.job_id,
            title=self.title,
            revision=self.revision,
            tags=self.tags,
            attributes=self.attributes,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.label)


def new_adaptive_idle_cluster_draft(code: str, label: str) -> AdaptiveIdleClusterDraft:
    """Starts a adaptive idle cluster draft in status new."""
    return AdaptiveIdleClusterDraft(
        code=code,
        label=label,
        starts_at=0,
        job_id="",
        title="",
        revision=0,
        tags=[],
        attributes={},
        status=AdaptiveIdleClusterDraftStatus.NEW,
    )


class AdaptiveIdleClusterDraftRule(Protocol):
    """A rule a adaptive idle cluster draft must pass. Check returns its problems, or none."""

    def check(self, item: AdaptiveIdleClusterDraft) -> list[str]: ...


@dataclass
class AdaptiveIdleClusterDraftRequiredJobIdRule:
    message: str

    def check(self, item: AdaptiveIdleClusterDraft) -> list[str]:
        if item.job_id.strip() == "":
            return [self.message]
        return []


@dataclass
class AdaptiveIdleClusterDraftJobIdLengthRule:
    max_length: int

    def check(self, item: AdaptiveIdleClusterDraft) -> list[str]:
        size = len(item.job_id)
        if size > self.max_length:
            return [f"job id is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class AdaptiveIdleClusterDraftRequiredTitleRule:
    message: str

    def check(self, item: AdaptiveIdleClusterDraft) -> list[str]:
        if item.title.strip() == "":
            return [self.message]
        return []


@dataclass
class AdaptiveIdleClusterDraftRequiredCodeRule:
    message: str

    def check(self, item: AdaptiveIdleClusterDraft) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class AdaptiveIdleClusterDraftCodePrefixRule:
    prefix: str

    def check(self, item: AdaptiveIdleClusterDraft) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class AdaptiveIdleClusterDraftTitleLengthRule:
    max_length: int

    def check(self, item: AdaptiveIdleClusterDraft) -> list[str]:
        size = len(item.title)
        if size > self.max_length:
            return [f"title is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class AdaptiveIdleClusterDraftValidator:
    """Runs every rule of a adaptive idle cluster draft."""

    rules: list[AdaptiveIdleClusterDraftRule]

    def validate(self, item: AdaptiveIdleClusterDraft) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: AdaptiveIdleClusterDraft) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[AdaptiveIdleClusterDraft]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_adaptive_idle_cluster_draft_validator() -> AdaptiveIdleClusterDraftValidator:
    return AdaptiveIdleClusterDraftValidator(
        rules=[AdaptiveIdleClusterDraftRequiredJobIdRule(message="adaptive idle cluster draft needs an entry"), AdaptiveIdleClusterDraftJobIdLengthRule(max_length=120), AdaptiveIdleClusterDraftRequiredTitleRule(message="adaptive idle cluster draft needs an entry"), AdaptiveIdleClusterDraftRequiredCodeRule(message="adaptive idle cluster draft needs an entry"), AdaptiveIdleClusterDraftCodePrefixRule(prefix="Q"), AdaptiveIdleClusterDraftTitleLengthRule(max_length=86400)],
    )


class AdaptiveIdleClusterDraftStore(Protocol):
    """Keeps adaptive idle cluster drafts by code."""

    def find(self, code: str) -> AdaptiveIdleClusterDraft | None: ...

    def save(self, item: AdaptiveIdleClusterDraft) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[AdaptiveIdleClusterDraft]: ...


@dataclass
class MemoryAdaptiveIdleClusterDraftStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, AdaptiveIdleClusterDraft]
    order: list[str]

    def find(self, code: str) -> AdaptiveIdleClusterDraft | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: AdaptiveIdleClusterDraft) -> None:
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

    def list(self) -> list[AdaptiveIdleClusterDraft]:
        out: list[AdaptiveIdleClusterDraft] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_adaptive_idle_cluster_draft_store() -> AdaptiveIdleClusterDraftStore:
    return MemoryAdaptiveIdleClusterDraftStore(items={}, order=[])


@dataclass
class CachedAdaptiveIdleClusterDraftStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryAdaptiveIdleClusterDraftStore
    entries: dict[str, AdaptiveIdleClusterDraft]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> AdaptiveIdleClusterDraft | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> AdaptiveIdleClusterDraft | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: AdaptiveIdleClusterDraft) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[AdaptiveIdleClusterDraft]:
        return self.inner.list()


def new_cached_adaptive_idle_cluster_draft_store(
    inner: MemoryAdaptiveIdleClusterDraftStore,
    ttl: int,
    clock: Clock,
) -> AdaptiveIdleClusterDraftStore:
    return CachedAdaptiveIdleClusterDraftStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class AdaptiveIdleClusterDraftQuery:
    """Selects adaptive idle cluster drafts. Empty fields match all."""

    label: str
    min_revision: int
    statuses: list[str]
    limit: int

    def matches(self, item: AdaptiveIdleClusterDraft) -> bool:
        if self.label != "" and normalize(item.label) != normalize(self.label):
            return False
        if item.revision < self.min_revision:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[AdaptiveIdleClusterDraft]) -> list[AdaptiveIdleClusterDraft]:
        matched: list[AdaptiveIdleClusterDraft] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_adaptive_idle_cluster_drafts(
    store: AdaptiveIdleClusterDraftStore,
    query: AdaptiveIdleClusterDraftQuery,
) -> list[AdaptiveIdleClusterDraft]:
    return query.apply(store.list())


class AdaptiveIdleClusterDraftModifier(Protocol):
    """One step of the adaptive idle cluster draft calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: AdaptiveIdleClusterDraft, value: float) -> float: ...


@dataclass
class PercentAdaptiveIdleClusterDraftAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: AdaptiveIdleClusterDraft, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class AdaptiveIdleClusterDraftRevisionOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus revision times {self.weight}"

    def adjust(self, item: AdaptiveIdleClusterDraft, value: float) -> float:
        return value + float(item.revision) * self.weight


@dataclass
class FlaggedAdaptiveIdleClusterDraftAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: AdaptiveIdleClusterDraft, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class MinimumAdaptiveIdleClusterDraftAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: AdaptiveIdleClusterDraft, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class LabelAdaptiveIdleClusterDraftAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by label"

    def adjust(self, item: AdaptiveIdleClusterDraft, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class AdaptiveIdleClusterDraftEngine:
    """Runs the adaptive idle cluster draft steps in order and keeps a trace of each."""

    steps: list[AdaptiveIdleClusterDraftModifier]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: AdaptiveIdleClusterDraft) -> float:
        current = item.weighted_value()
        self.trace = []
        for index in range(len(self.steps)):
            step = self.steps[index]
            before = current
            current = step.adjust(item, current)
            if before != current:
                self.trace.append(f"{index + 1}. {step.describe()} changed {before} to {current}")
        if current < self.floor:
            return self.floor
        if current > self.ceiling:
            return self.ceiling
        return current

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[AdaptiveIdleClusterDraft]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_adaptive_idle_cluster_draft_engine(flags: Registry) -> AdaptiveIdleClusterDraftEngine:
    return AdaptiveIdleClusterDraftEngine(
        steps=[PercentAdaptiveIdleClusterDraftAdjuster(percent=2.1), AdaptiveIdleClusterDraftRevisionOffsetAdjuster(weight=1.66), FlaggedAdaptiveIdleClusterDraftAdjuster(flags=flags, flag="adaptive-idle-cluster-draft-primary", percent=3.7), MinimumAdaptiveIdleClusterDraftAdjuster(minimum=25.6), LabelAdaptiveIdleClusterDraftAdjuster(factors={"retail": 1.22, "south": 0.7})],
        trace=[],
        floor=2.5,
        ceiling=63054.8,
    )


@dataclass
class AdaptiveIdleClusterDraftView:
    """How screens and exports show a adaptive idle cluster draft."""

    code: str
    label: str
    starts_at: str
    job_id: str
    title: str
    revision: str
    status_label: str


def to_adaptive_idle_cluster_draft_view(item: AdaptiveIdleClusterDraft) -> AdaptiveIdleClusterDraftView:
    return AdaptiveIdleClusterDraftView(
        code=truncate(item.code, 64),
        label=item.label,
        starts_at=str(item.starts_at),
        job_id=item.job_id,
        title=item.title,
        revision=str(item.revision),
        status_label=f"{item.status}".upper(),
    )


def to_adaptive_idle_cluster_draft_views(
    items: list[AdaptiveIdleClusterDraft],
) -> list[AdaptiveIdleClusterDraftView]:
    views: list[AdaptiveIdleClusterDraftView] = []
    for item in items:
        views.append(to_adaptive_idle_cluster_draft_view(item))
    return views


def sum_adaptive_idle_cluster_draft_view(view: AdaptiveIdleClusterDraftView) -> float:
    parsed_starts_at = int(view.starts_at)
    parsed_revision = int(view.revision)
    return float(parsed_starts_at) + float(parsed_revision)


@dataclass
class AdaptiveIdleClusterDraftReport:
    """Totals of adaptive idle cluster drafts by label."""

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


def build_adaptive_idle_cluster_draft_report(
    title: str,
    items: list[AdaptiveIdleClusterDraft],
    clock: Clock,
) -> AdaptiveIdleClusterDraftReport:
    groups: dict[str, list[AdaptiveIdleClusterDraft]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[AdaptiveIdleClusterDraft] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.weighted_value()), 2)
        counts[key] = len(members)
    return AdaptiveIdleClusterDraftReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class AdaptiveIdleClusterDraftCoordinator:
    """Moves adaptive idle cluster drafts through their life cycle and keeps a journal of what it did."""

    store: AdaptiveIdleClusterDraftStore
    validator: AdaptiveIdleClusterDraftValidator
    clock: Clock
    journal: list[str]
    engine: AdaptiveIdleClusterDraftEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def advance(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"adaptive idle cluster draft {code} not found")
        self.validator.require_valid(item)
        item.move_to(AdaptiveIdleClusterDraftStatus.QUEUED)
        self.store.save(item)
        self._note(f"{code} is queued")

    def settle(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"adaptive idle cluster draft {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(AdaptiveIdleClusterDraftStatus.FAILED)
        self.store.save(item)
        self._note(f"{code} is failed: {reason}")

    def quote(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"adaptive idle cluster draft {code} not found")
        result = self.engine.evaluate(item)
        self._note(f"{code} evaluated at {result}")
        return result

    def sweep(self, cutoff: int) -> int:
        changed = 0
        for item in self.store.list():
            if item.is_terminal():
                continue
            if item.starts_at > cutoff:
                continue
            problems = self.validator.validate(item)
            if len(problems) == 0:
                continue
            self._note(f"{item.code} needs attention: {', '.join(problems)}")
            changed += 1
        return changed


def new_adaptive_idle_cluster_draft_coordinator(
    store: AdaptiveIdleClusterDraftStore,
    clock: Clock,
    flags: Registry,
) -> AdaptiveIdleClusterDraftCoordinator:
    return AdaptiveIdleClusterDraftCoordinator(
        store=store,
        validator=default_adaptive_idle_cluster_draft_validator(),
        clock=clock,
        journal=[],
        engine=default_adaptive_idle_cluster_draft_engine(flags),
    )


def adaptive_idle_cluster_draft_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 72942.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 72942.0:
            break
        spent += amount
        accepted += 1
    return accepted


def normalize_adaptive_idle_cluster_draft_code(code: str) -> str:
    """Puts a adaptive idle cluster draft code in its canonical AICD- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("AICD-"):
        return clean
    return f"AICD-{clean.replace(' ', '-')}"


def probe_adaptive_idle_cluster_draft() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("adaptive-idle-cluster-draft")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 5)
    except ValueError:
        return -1
    calls += used
    return calls


def adaptive_idle_cluster_draft_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 99)) * 2.43
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def summarize_budget_targets_for_draft(items: list[BudgetTarget]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.effective_exposure()
    return totals


def derive_adaptive_idle_cluster_drafts_from_target(items: list[BudgetTarget]) -> list[AdaptiveIdleClusterDraft]:
    out: list[AdaptiveIdleClusterDraft] = []
    for item in items:
        derived = new_adaptive_idle_cluster_draft(item.code + "-draft", item.label())
        out.append(derived)
    return out


def apply_adaptive_idle_cluster_draft(item: AdaptiveIdleClusterDraft) -> str:
    return rolling_budget_allocation_bucket(item.weighted_value())

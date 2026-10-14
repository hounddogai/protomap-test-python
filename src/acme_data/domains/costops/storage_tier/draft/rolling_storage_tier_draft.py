"""Rolling storage tier drafts: the record, its validation rules, stores, calculation, views, reports, workflow,
policies, and what it derives from other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.costops.idle_cluster.targets.idle_cluster_threshold import IdleClusterThreshold
from acme_data.domains.costops.idle_cluster.targets.legacy_idle_cluster_summary import (
    legacy_idle_cluster_summary_bucket,
)
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import percent, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class RollingStorageTierDraftStatus(StrEnum):
    """Where a rolling storage tier draft is in its life cycle."""

    NEW = "new"
    QUEUED = "queued"
    RUNNING = "running"
    DONE = "done"
    FAILED = "failed"


@dataclass
class RollingStorageTierDraft:
    """A rolling storage tier draft as the storage tier team keeps it."""

    code: str
    name: str
    rate: float
    ratio: float
    locale: str
    status: RollingStorageTierDraftStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case RollingStorageTierDraftStatus.FAILED:
                return True
        return False

    def can_move_to(self, next_: RollingStorageTierDraftStatus) -> bool:
        match self.status:
            case RollingStorageTierDraftStatus.NEW:
                return next_ == RollingStorageTierDraftStatus.DONE or next_ == RollingStorageTierDraftStatus.FAILED
            case RollingStorageTierDraftStatus.QUEUED:
                match next_:
                    case RollingStorageTierDraftStatus.RUNNING:
                        return True
                return False
            case RollingStorageTierDraftStatus.RUNNING:
                return next_ == RollingStorageTierDraftStatus.FAILED
            case RollingStorageTierDraftStatus.DONE:
                match next_:
                    case RollingStorageTierDraftStatus.FAILED:
                        return True
                return False
        return False

    def move_to(self, next_: RollingStorageTierDraftStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"rolling storage tier draft {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code} [{self.name}]"

    def projected_volume(self) -> float:
        return round(self.ratio + self.rate, 2)

    def copy(self) -> RollingStorageTierDraft:
        return RollingStorageTierDraft(
            code=self.code,
            name=self.name,
            rate=self.rate,
            ratio=self.ratio,
            locale=self.locale,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.locale)


def new_rolling_storage_tier_draft(code: str, name: str) -> RollingStorageTierDraft:
    """Starts a rolling storage tier draft in status new."""
    return RollingStorageTierDraft(
        code=code,
        name=name,
        rate=0.0,
        ratio=0.0,
        locale="",
        status=RollingStorageTierDraftStatus.NEW,
    )


class RollingStorageTierDraftRule(Protocol):
    """A rule a rolling storage tier draft must pass. Check returns its problems, or none."""

    def check(self, item: RollingStorageTierDraft) -> list[str]: ...


@dataclass
class RollingStorageTierDraftRequiredLocaleRule:
    message: str

    def check(self, item: RollingStorageTierDraft) -> list[str]:
        if item.locale.strip() == "":
            return [self.message]
        return []


@dataclass
class RollingStorageTierDraftRateRangeRule:
    min: float
    max: float

    def check(self, item: RollingStorageTierDraft) -> list[str]:
        value = item.rate
        problems: list[str] = []
        if value < self.min:
            problems.append(f"rate {value} is below {self.min}")
        if value > self.max:
            problems.append(f"rate {value} is above {self.max}")
        return problems


@dataclass
class RollingStorageTierDraftRatioRangeRule:
    min: float
    max: float

    def check(self, item: RollingStorageTierDraft) -> list[str]:
        value = item.ratio
        if value < self.min or value > self.max:
            return [f"ratio {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class RollingStorageTierDraftRequiredCodeRule:
    message: str

    def check(self, item: RollingStorageTierDraft) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class RollingStorageTierDraftAllowedNameRule:
    allowed: list[str]

    def check(self, item: RollingStorageTierDraft) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.name) in self.allowed:
            return [f"name {item.name} is missing"]
        return []


@dataclass
class RollingStorageTierDraftNameLengthRule:
    max_length: int

    def check(self, item: RollingStorageTierDraft) -> list[str]:
        size = len(item.name)
        if size > self.max_length:
            return [f"name is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class RollingStorageTierDraftValidator:
    """Runs every rule of a rolling storage tier draft."""

    rules: list[RollingStorageTierDraftRule]

    def validate(self, item: RollingStorageTierDraft) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: RollingStorageTierDraft) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[RollingStorageTierDraft]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_rolling_storage_tier_draft_validator() -> RollingStorageTierDraftValidator:
    return RollingStorageTierDraftValidator(
        rules=[RollingStorageTierDraftRequiredLocaleRule(message="rolling storage tier draft needs this field"), RollingStorageTierDraftRateRangeRule(min=1.9, max=3594.8), RollingStorageTierDraftRatioRangeRule(min=1.7, max=2688.8), RollingStorageTierDraftRequiredCodeRule(message="rolling storage tier draft needs an entry"), RollingStorageTierDraftAllowedNameRule(allowed=["scheduled"]), RollingStorageTierDraftNameLengthRule(max_length=80)],
    )


class RollingStorageTierDraftStore(Protocol):
    """Keeps rolling storage tier drafts by code."""

    def find(self, code: str) -> RollingStorageTierDraft | None: ...

    def save(self, item: RollingStorageTierDraft) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[RollingStorageTierDraft]: ...


@dataclass
class MemoryRollingStorageTierDraftStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, RollingStorageTierDraft]
    order: list[str]

    def find(self, code: str) -> RollingStorageTierDraft | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: RollingStorageTierDraft) -> None:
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

    def list(self) -> list[RollingStorageTierDraft]:
        out: list[RollingStorageTierDraft] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_rolling_storage_tier_draft_store() -> RollingStorageTierDraftStore:
    return MemoryRollingStorageTierDraftStore(items={}, order=[])


@dataclass
class CachedRollingStorageTierDraftStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryRollingStorageTierDraftStore
    entries: dict[str, RollingStorageTierDraft]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> RollingStorageTierDraft | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> RollingStorageTierDraft | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: RollingStorageTierDraft) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[RollingStorageTierDraft]:
        return self.inner.list()


def new_cached_rolling_storage_tier_draft_store(
    inner: MemoryRollingStorageTierDraftStore,
    ttl: int,
    clock: Clock,
) -> RollingStorageTierDraftStore:
    return CachedRollingStorageTierDraftStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class RollingStorageTierDraftQuery:
    """Selects rolling storage tier drafts. Empty fields match all."""

    locale: str
    min_rate: float
    statuses: list[str]
    limit: int

    def matches(self, item: RollingStorageTierDraft) -> bool:
        if self.locale != "" and normalize(item.locale) != normalize(self.locale):
            return False
        if item.rate < self.min_rate:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[RollingStorageTierDraft]) -> list[RollingStorageTierDraft]:
        matched: list[RollingStorageTierDraft] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_rolling_storage_tier_drafts(
    store: RollingStorageTierDraftStore,
    query: RollingStorageTierDraftQuery,
) -> list[RollingStorageTierDraft]:
    return query.apply(store.list())


class RollingStorageTierDraftStep(Protocol):
    """One step of the rolling storage tier draft calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: RollingStorageTierDraft, value: float) -> float: ...


@dataclass
class PercentRollingStorageTierDraftAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: RollingStorageTierDraft, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class FlaggedRollingStorageTierDraftAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: RollingStorageTierDraft, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class CapRollingStorageTierDraftAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: RollingStorageTierDraft, value: float) -> float:
        return min(value, self.cap)


@dataclass
class RollingStorageTierDraftRateOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus rate times {self.weight}"

    def adjust(self, item: RollingStorageTierDraft, value: float) -> float:
        return value + item.rate * self.weight


@dataclass
class LocaleRollingStorageTierDraftAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by locale"

    def adjust(self, item: RollingStorageTierDraft, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class RoundingRollingStorageTierDraftAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: RollingStorageTierDraft, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class RollingStorageTierDraftEngine:
    """Runs the rolling storage tier draft steps in order and keeps a trace of each."""

    steps: list[RollingStorageTierDraftStep]
    trace: list[str]
    floor: float
    ceiling: float

    def compute(self, item: RollingStorageTierDraft) -> float:
        current = item.projected_volume()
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

    def evaluate_all(self, items: list[RollingStorageTierDraft]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.compute(item)
        return results


def default_rolling_storage_tier_draft_engine(flags: Registry) -> RollingStorageTierDraftEngine:
    return RollingStorageTierDraftEngine(
        steps=[PercentRollingStorageTierDraftAdjuster(percent=-24.1), FlaggedRollingStorageTierDraftAdjuster(flags=flags, flag="rolling-storage-tier-draft-regional", percent=6.0), CapRollingStorageTierDraftAdjuster(cap=44634.0), RollingStorageTierDraftRateOffsetAdjuster(weight=1.08), LocaleRollingStorageTierDraftAdjuster(factors={"retail": 1.23, "south": 1.36}), RoundingRollingStorageTierDraftAdjuster(step=0.5)],
        trace=[],
        floor=3.9,
        ceiling=62821.4,
    )


@dataclass
class RollingStorageTierDraftView:
    """How screens and exports show a rolling storage tier draft."""

    code_text: str
    name_text: str
    rate: str
    ratio: str
    locale: str
    status_label: str


def to_rolling_storage_tier_draft_view(item: RollingStorageTierDraft) -> RollingStorageTierDraftView:
    return RollingStorageTierDraftView(
        code_text=item.code,
        name_text=item.name,
        rate=format(item.rate, ".2f"),
        ratio=format(item.ratio, ".2f"),
        locale=item.locale,
        status_label=f"{item.status}".upper(),
    )


def to_rolling_storage_tier_draft_views(items: list[RollingStorageTierDraft]) -> list[RollingStorageTierDraftView]:
    views: list[RollingStorageTierDraftView] = []
    for item in items:
        views.append(to_rolling_storage_tier_draft_view(item))
    return views


def sum_rolling_storage_tier_draft_view(view: RollingStorageTierDraftView) -> float:
    parsed_rate = float(view.rate)
    parsed_ratio = float(view.ratio)
    return parsed_rate + parsed_ratio


@dataclass
class RollingStorageTierDraftReport:
    """Totals of rolling storage tier drafts by locale."""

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


def build_rolling_storage_tier_draft_report(
    title: str,
    items: list[RollingStorageTierDraft],
    clock: Clock,
) -> RollingStorageTierDraftReport:
    groups: dict[str, list[RollingStorageTierDraft]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[RollingStorageTierDraft] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.projected_volume()), 2)
        counts[key] = len(members)
    return RollingStorageTierDraftReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class RollingStorageTierDraftWorkflow:
    """Moves rolling storage tier drafts through their life cycle and keeps a journal of what it did."""

    store: RollingStorageTierDraftStore
    validator: RollingStorageTierDraftValidator
    clock: Clock
    journal: list[str]
    engine: RollingStorageTierDraftEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def start(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"rolling storage tier draft {code} not found")
        self.validator.require_valid(item)
        item.move_to(RollingStorageTierDraftStatus.QUEUED)
        self.store.save(item)
        self._note(f"{code} is queued")

    def close(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"rolling storage tier draft {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(RollingStorageTierDraftStatus.FAILED)
        self.store.save(item)
        self._note(f"{code} is failed: {reason}")

    def score(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"rolling storage tier draft {code} not found")
        result = self.engine.compute(item)
        self._note(f"{code} evaluated at {result}")
        return result

    def scan(self, cutoff: int) -> int:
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


def new_rolling_storage_tier_draft_workflow(
    store: RollingStorageTierDraftStore,
    clock: Clock,
    flags: Registry,
) -> RollingStorageTierDraftWorkflow:
    return RollingStorageTierDraftWorkflow(
        store=store,
        validator=default_rolling_storage_tier_draft_validator(),
        clock=clock,
        journal=[],
        engine=default_rolling_storage_tier_draft_engine(flags),
    )


def rolling_storage_tier_draft_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 29806.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 29806.0:
            break
        spent += amount
        accepted += 1
    return accepted


def probe_rolling_storage_tier_draft() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("rolling-storage-tier-draft")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 4)
    except ValueError:
        return -1
    calls += used
    return calls


def summarize_idle_cluster_thresholds_for_draft(items: list[IdleClusterThreshold]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.effective_volume()
    return totals


def derive_rolling_storage_tier_drafts_from_threshold(
    items: list[IdleClusterThreshold],
) -> list[RollingStorageTierDraft]:
    out: list[RollingStorageTierDraft] = []
    for item in items:
        derived = new_rolling_storage_tier_draft(item.code + "-next", item.label())
        out.append(derived)
    return out


def merge_rolling_storage_tier_draft(item: RollingStorageTierDraft) -> str:
    return legacy_idle_cluster_summary_bucket(item.projected_volume())

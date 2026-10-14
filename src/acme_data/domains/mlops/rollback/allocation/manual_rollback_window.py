"""Manual rollback windows: the record, its validation rules, stores, calculation, views, reports, workflow, policies,
and what it derives from other records.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.mlops.deployment.snapshot.adaptive_deployment_tier import (
    AdaptiveDeploymentTier,
    adaptive_deployment_tier_weight,
)
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp, percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class ManualRollbackWindowStatus(StrEnum):
    """Where a manual rollback window is in its life cycle."""

    REQUESTED = "requested"
    GRANTED = "granted"
    REVOKED = "revoked"
    EXPIRED = "expired"


@dataclass
class ManualRollbackWindow:
    """The record of a manual rollback window and its current status."""

    code: str
    title: str
    expires_at: int
    amount: float
    watermark: int
    created_at: int
    tags: list[str]
    grace_days: int
    maximum: float
    region: str
    archived: bool
    status: ManualRollbackWindowStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ManualRollbackWindowStatus.EXPIRED:
                return True
        return False

    def can_move_to(self, next_: ManualRollbackWindowStatus) -> bool:
        match self.status:
            case ManualRollbackWindowStatus.REQUESTED:
                return next_ == ManualRollbackWindowStatus.GRANTED or next_ == ManualRollbackWindowStatus.EXPIRED
            case ManualRollbackWindowStatus.GRANTED:
                return next_ == ManualRollbackWindowStatus.REVOKED
            case ManualRollbackWindowStatus.REVOKED:
                match next_:
                    case ManualRollbackWindowStatus.EXPIRED:
                        return True
                return False
        return False

    def move_to(self, next_: ManualRollbackWindowStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"manual rollback window {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.expires_at = int(time.time())

    def label(self) -> str:
        return f"{'manual rollback window'} {self.code}"

    def has_tag(self, tag: str) -> bool:
        for candidate in self.tags:
            if normalize(candidate) == normalize(tag):
                return True
        return False

    def projected_value(self) -> float:
        return round(float(self.expires_at) - self.amount, 2)

    def copy(self) -> ManualRollbackWindow:
        return ManualRollbackWindow(
            code=self.code,
            title=self.title,
            expires_at=self.expires_at,
            amount=self.amount,
            watermark=self.watermark,
            created_at=self.created_at,
            tags=self.tags,
            grace_days=self.grace_days,
            maximum=self.maximum,
            region=self.region,
            archived=self.archived,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.region)


def new_manual_rollback_window(code: str, title: str) -> ManualRollbackWindow:
    """Starts a manual rollback window in status requested."""
    return ManualRollbackWindow(
        code=code,
        title=title,
        expires_at=0,
        amount=0.0,
        watermark=0,
        created_at=0,
        tags=[],
        grace_days=0,
        maximum=0.0,
        region="",
        archived=False,
        status=ManualRollbackWindowStatus.REQUESTED,
    )


class ManualRollbackWindowRule(Protocol):
    """A rule a manual rollback window must pass. Check returns its problems, or none."""

    def check(self, item: ManualRollbackWindow) -> list[str]: ...


@dataclass
class ManualRollbackWindowTagsLimitRule:
    max_count: int
    banned: list[str]

    def check(self, item: ManualRollbackWindow) -> list[str]:
        problems: list[str] = []
        if len(item.tags) > self.max_count:
            problems.append(f"has {len(item.tags)} tags, at most {self.max_count} allowed")
        for tag in item.tags:
            if tag in self.banned:
                problems.append(f"tag {tag} is not allowed")
        return problems


@dataclass
class ManualRollbackWindowCodePrefixRule:
    prefix: str

    def check(self, item: ManualRollbackWindow) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class ManualRollbackWindowRequiredTitleRule:
    message: str

    def check(self, item: ManualRollbackWindow) -> list[str]:
        if item.title.strip() == "":
            return [self.message]
        return []


@dataclass
class ManualRollbackWindowValidator:
    """Runs every rule of a manual rollback window."""

    rules: list[ManualRollbackWindowRule]

    def validate(self, item: ManualRollbackWindow) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: ManualRollbackWindow) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[ManualRollbackWindow]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_manual_rollback_window_validator() -> ManualRollbackWindowValidator:
    return ManualRollbackWindowValidator(
        rules=[ManualRollbackWindowTagsLimitRule(max_count=1000, banned=[]), ManualRollbackWindowCodePrefixRule(prefix="REF"), ManualRollbackWindowRequiredTitleRule(message="manual rollback window needs a value")],
    )


class ManualRollbackWindowStore(Protocol):
    """Keeps manual rollback windows by code."""

    def find(self, code: str) -> ManualRollbackWindow | None: ...

    def save(self, item: ManualRollbackWindow) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[ManualRollbackWindow]: ...


@dataclass
class MemoryManualRollbackWindowStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, ManualRollbackWindow]
    order: list[str]

    def find(self, code: str) -> ManualRollbackWindow | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: ManualRollbackWindow) -> None:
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

    def list(self) -> list[ManualRollbackWindow]:
        out: list[ManualRollbackWindow] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_manual_rollback_window_store() -> ManualRollbackWindowStore:
    return MemoryManualRollbackWindowStore(items={}, order=[])


@dataclass
class CachedManualRollbackWindowStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryManualRollbackWindowStore
    entries: dict[str, ManualRollbackWindow]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> ManualRollbackWindow | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> ManualRollbackWindow | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: ManualRollbackWindow) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[ManualRollbackWindow]:
        return self.inner.list()


def new_cached_manual_rollback_window_store(
    inner: MemoryManualRollbackWindowStore,
    ttl: int,
    clock: Clock,
) -> ManualRollbackWindowStore:
    return CachedManualRollbackWindowStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class ManualRollbackWindowQuery:
    """Selects manual rollback windows. Empty fields match all."""

    region: str
    min_maximum: float
    statuses: list[str]
    limit: int

    def matches(self, item: ManualRollbackWindow) -> bool:
        if self.region != "" and normalize(item.region) != normalize(self.region):
            return False
        if item.maximum < self.min_maximum:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[ManualRollbackWindow]) -> list[ManualRollbackWindow]:
        matched: list[ManualRollbackWindow] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_manual_rollback_windows(
    store: ManualRollbackWindowStore,
    query: ManualRollbackWindowQuery,
) -> list[ManualRollbackWindow]:
    return query.apply(store.list())


class ManualRollbackWindowModifier(Protocol):
    """One step of the manual rollback window calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: ManualRollbackWindow, value: float) -> float: ...


@dataclass
class FlaggedManualRollbackWindowAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: ManualRollbackWindow, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class MinimumManualRollbackWindowAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: ManualRollbackWindow, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class RoundingManualRollbackWindowAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: ManualRollbackWindow, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class CapManualRollbackWindowAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: ManualRollbackWindow, value: float) -> float:
        return min(value, self.cap)


@dataclass
class RegionManualRollbackWindowAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by region"

    def adjust(self, item: ManualRollbackWindow, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class TieredManualRollbackWindowAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: ManualRollbackWindow, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class ManualRollbackWindowEngine:
    """Runs the manual rollback window steps in order and keeps a trace of each."""

    steps: list[ManualRollbackWindowModifier]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: ManualRollbackWindow) -> float:
        current = item.projected_value()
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

    def evaluate_all(self, items: list[ManualRollbackWindow]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_manual_rollback_window_engine(flags: Registry) -> ManualRollbackWindowEngine:
    return ManualRollbackWindowEngine(
        steps=[FlaggedManualRollbackWindowAdjuster(flags=flags, flag="manual-rollback-window-global", percent=5.5), MinimumManualRollbackWindowAdjuster(minimum=36.3), RoundingManualRollbackWindowAdjuster(step=0.1), CapManualRollbackWindowAdjuster(cap=10846.0), RegionManualRollbackWindowAdjuster(factors={"north": 0.85, "west": 1.09, "east": 0.84}), TieredManualRollbackWindowAdjuster(bounds=[415.0, 5548.0, 5640.0, 6706.0], rates=[1.02, 0.94, 1.03, 0.94])],
        trace=[],
        floor=1.3,
        ceiling=45917.8,
    )


@dataclass
class ManualRollbackWindowView:
    """How screens and exports show a manual rollback window."""

    code_text: str
    title: str
    expires_at: str
    amount: str
    watermark: str
    created_at: str
    grace_days: str
    maximum_text: str
    region: str
    archived: str
    status_label: str


def to_manual_rollback_window_view(item: ManualRollbackWindow) -> ManualRollbackWindowView:
    return ManualRollbackWindowView(
        code_text=item.code,
        title=truncate(item.title, 40),
        expires_at=str(item.expires_at),
        amount=format(item.amount, ".2f"),
        watermark=str(item.watermark),
        created_at=str(item.created_at),
        grace_days=str(item.grace_days),
        maximum_text=format(item.maximum, ".2f"),
        region=item.region,
        archived=f"{item.archived}",
        status_label=f"{item.status}".upper(),
    )


def to_manual_rollback_window_views(items: list[ManualRollbackWindow]) -> list[ManualRollbackWindowView]:
    views: list[ManualRollbackWindowView] = []
    for item in items:
        views.append(to_manual_rollback_window_view(item))
    return views


def sum_manual_rollback_window_view(view: ManualRollbackWindowView) -> float:
    parsed_expires_at = int(view.expires_at)
    parsed_amount = float(view.amount)
    parsed_watermark = int(view.watermark)
    return float(parsed_expires_at) + parsed_amount + float(parsed_watermark)


@dataclass
class ManualRollbackWindowReport:
    """Totals of manual rollback windows by region."""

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


def build_manual_rollback_window_report(
    title: str,
    items: list[ManualRollbackWindow],
    clock: Clock,
) -> ManualRollbackWindowReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        if item.is_terminal():
            continue
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.projected_value()
        counts[key] = counts.get(key, 0) + 1
    return ManualRollbackWindowReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class ManualRollbackWindowManager:
    """Moves manual rollback windows through their life cycle and keeps a journal of what it did."""

    store: ManualRollbackWindowStore
    validator: ManualRollbackWindowValidator
    clock: Clock
    journal: list[str]
    engine: ManualRollbackWindowEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def submit(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"manual rollback window {code} not found")
        self.validator.require_valid(item)
        item.move_to(ManualRollbackWindowStatus.GRANTED)
        self.store.save(item)
        self._note(f"{code} is granted")

    def settle(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"manual rollback window {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(ManualRollbackWindowStatus.EXPIRED)
        self.store.save(item)
        self._note(f"{code} is expired: {reason}")

    def evaluate(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"manual rollback window {code} not found")
        result = self.engine.evaluate(item)
        self._note(f"{code} evaluated at {result}")
        return result

    def scan(self, cutoff: int) -> int:
        changed = 0
        for item in self.store.list():
            if item.is_terminal():
                continue
            if item.expires_at > cutoff:
                continue
            problems = self.validator.validate(item)
            if len(problems) == 0:
                continue
            self._note(f"{item.code} needs attention: {', '.join(problems)}")
            changed += 1
        return changed


def new_manual_rollback_window_manager(
    store: ManualRollbackWindowStore,
    clock: Clock,
    flags: Registry,
) -> ManualRollbackWindowManager:
    return ManualRollbackWindowManager(
        store=store,
        validator=default_manual_rollback_window_validator(),
        clock=clock,
        journal=[],
        engine=default_manual_rollback_window_engine(flags),
    )


def manual_rollback_window_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 900:
        return 0
    return span // 3600


def manual_rollback_window_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 65277.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 65277.0:
            break
        spent += amount
        accepted += 1
    return accepted


def manual_rollback_window_bucket(value: float) -> str:
    lower = round_to(value - 2.5, 5.0)
    return f"{lower}-{lower + 5.0}"


def manual_rollback_window_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 9)) * 2.15
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def summarize_adaptive_deployment_tiers_for_window(items: list[AdaptiveDeploymentTier]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.weighted_load()
    return totals


def derive_manual_rollback_windows_from_tier(items: list[AdaptiveDeploymentTier]) -> list[ManualRollbackWindow]:
    out: list[ManualRollbackWindow] = []
    for item in items:
        derived = new_manual_rollback_window(item.code + "-copy", item.display_label())
        out.append(derived)
    return out


def settle_manual_rollback_window(item: ManualRollbackWindow) -> float:
    return adaptive_deployment_tier_weight(2, True)

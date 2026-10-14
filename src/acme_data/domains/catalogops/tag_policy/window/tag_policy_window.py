"""Tag policy windows: the record, its validation rules, stores, calculation, views, reports, workflow, policies, and
what it derives from other records.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.catalogops.tag_policy.notice.legacy_tag_policy_schedule import (
    legacy_tag_policy_schedule_bucket,
)
from acme_data.domains.catalogops.tag_policy.notice.tag_policy_notice import TagPolicyNotice
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take
from acme_data.kit.numbers import percent, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class TagPolicyWindowStatus(StrEnum):
    """Where a tag policy window is in its life cycle."""

    NEW = "new"
    QUEUED = "queued"
    RUNNING = "running"
    DONE = "done"
    FAILED = "failed"


@dataclass
class TagPolicyWindow:
    """A tag policy window. Its code is unique within a tenant."""

    code: str
    title: str
    null_ratio: float
    contact_email: str
    expires_at: int
    amount: float
    status: TagPolicyWindowStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case TagPolicyWindowStatus.FAILED:
                return True
        return False

    def can_move_to(self, next_: TagPolicyWindowStatus) -> bool:
        match self.status:
            case TagPolicyWindowStatus.NEW:
                match next_:
                    case TagPolicyWindowStatus.QUEUED | TagPolicyWindowStatus.DONE:
                        return True
                return False
            case TagPolicyWindowStatus.QUEUED:
                return next_ == TagPolicyWindowStatus.FAILED
            case TagPolicyWindowStatus.RUNNING:
                return next_ == TagPolicyWindowStatus.DONE or next_ == TagPolicyWindowStatus.FAILED
            case TagPolicyWindowStatus.DONE:
                match next_:
                    case TagPolicyWindowStatus.FAILED:
                        return True
                return False
        return False

    def move_to(self, next_: TagPolicyWindowStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"tag policy window {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.expires_at = int(time.time())

    def label(self) -> str:
        return f"{'tag policy window'} {self.code}"

    def projected_volume(self) -> float:
        return round(self.amount - self.null_ratio, 2)

    def copy(self) -> TagPolicyWindow:
        return TagPolicyWindow(
            code=self.code,
            title=self.title,
            null_ratio=self.null_ratio,
            contact_email=self.contact_email,
            expires_at=self.expires_at,
            amount=self.amount,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.title)


def new_tag_policy_window(code: str, title: str) -> TagPolicyWindow:
    """Starts a tag policy window in status new."""
    return TagPolicyWindow(
        code=code,
        title=title,
        null_ratio=0.0,
        contact_email="",
        expires_at=0,
        amount=0.0,
        status=TagPolicyWindowStatus.NEW,
    )


class TagPolicyWindowRule(Protocol):
    """A rule a tag policy window must pass. Check returns its problems, or none."""

    def check(self, item: TagPolicyWindow) -> list[str]: ...


@dataclass
class TagPolicyWindowNullRatioRangeRule:
    min: float
    max: float

    def check(self, item: TagPolicyWindow) -> list[str]:
        value = item.null_ratio
        problems: list[str] = []
        if value < self.min:
            problems.append(f"null ratio {value} is below {self.min}")
        if value > self.max:
            problems.append(f"null ratio {value} is above {self.max}")
        return problems


@dataclass
class TagPolicyWindowAllowedCodeRule:
    allowed: list[str]

    def check(self, item: TagPolicyWindow) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.code) in self.allowed:
            return [f"code {item.code} is out of range"]
        return []


@dataclass
class TagPolicyWindowCodeLengthRule:
    max_length: int

    def check(self, item: TagPolicyWindow) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class TagPolicyWindowExpiresAtRangeRule:
    min: int
    max: int

    def check(self, item: TagPolicyWindow) -> list[str]:
        value = item.expires_at
        problems: list[str] = []
        if value < self.min:
            problems.append(f"expires at {value} is below {self.min}")
        if value > self.max:
            problems.append(f"expires at {value} is above {self.max}")
        return problems


@dataclass
class TagPolicyWindowTitleLengthRule:
    max_length: int

    def check(self, item: TagPolicyWindow) -> list[str]:
        size = len(item.title)
        if size > self.max_length:
            return [f"title is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class TagPolicyWindowValidator:
    """Runs every rule of a tag policy window."""

    rules: list[TagPolicyWindowRule]

    def validate(self, item: TagPolicyWindow) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: TagPolicyWindow) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[TagPolicyWindow]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_tag_policy_window_validator() -> TagPolicyWindowValidator:
    return TagPolicyWindowValidator(
        rules=[TagPolicyWindowNullRatioRangeRule(min=8.8, max=3953.6), TagPolicyWindowAllowedCodeRule(allowed=["fallback", "scheduled", "tiered"]), TagPolicyWindowCodeLengthRule(max_length=64), TagPolicyWindowExpiresAtRangeRule(min=1000, max=3600), TagPolicyWindowTitleLengthRule(max_length=64)],
    )


class TagPolicyWindowStore(Protocol):
    """Keeps tag policy windows by code."""

    def find(self, code: str) -> TagPolicyWindow | None: ...

    def save(self, item: TagPolicyWindow) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[TagPolicyWindow]: ...


@dataclass
class MemoryTagPolicyWindowStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, TagPolicyWindow]
    order: list[str]

    def find(self, code: str) -> TagPolicyWindow | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: TagPolicyWindow) -> None:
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

    def list(self) -> list[TagPolicyWindow]:
        out: list[TagPolicyWindow] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_tag_policy_window_store() -> TagPolicyWindowStore:
    return MemoryTagPolicyWindowStore(items={}, order=[])


@dataclass
class CachedTagPolicyWindowStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryTagPolicyWindowStore
    entries: dict[str, TagPolicyWindow]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> TagPolicyWindow | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> TagPolicyWindow | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: TagPolicyWindow) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[TagPolicyWindow]:
        return self.inner.list()


def new_cached_tag_policy_window_store(
    inner: MemoryTagPolicyWindowStore,
    ttl: int,
    clock: Clock,
) -> TagPolicyWindowStore:
    return CachedTagPolicyWindowStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class TagPolicyWindowQuery:
    """Selects tag policy windows. Empty fields match all."""

    title: str
    min_expires_at: int
    statuses: list[str]
    limit: int

    def matches(self, item: TagPolicyWindow) -> bool:
        if self.title != "" and normalize(item.title) != normalize(self.title):
            return False
        if item.expires_at < self.min_expires_at:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[TagPolicyWindow]) -> list[TagPolicyWindow]:
        matched: list[TagPolicyWindow] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_tag_policy_windows(store: TagPolicyWindowStore, query: TagPolicyWindowQuery) -> list[TagPolicyWindow]:
    return query.apply(store.list())


class TagPolicyWindowFactor(Protocol):
    """One step of the tag policy window calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: TagPolicyWindow, value: float) -> float: ...


@dataclass
class TitleTagPolicyWindowAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by title"

    def adjust(self, item: TagPolicyWindow, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class RoundingTagPolicyWindowAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: TagPolicyWindow, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class PercentTagPolicyWindowAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: TagPolicyWindow, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class MinimumTagPolicyWindowAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: TagPolicyWindow, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class TagPolicyWindowEngine:
    """Runs the tag policy window steps in order and keeps a trace of each."""

    steps: list[TagPolicyWindowFactor]
    trace: list[str]
    floor: float
    ceiling: float

    def run(self, item: TagPolicyWindow) -> float:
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

    def evaluate_all(self, items: list[TagPolicyWindow]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.run(item)
        return results


def default_tag_policy_window_engine() -> TagPolicyWindowEngine:
    return TagPolicyWindowEngine(
        steps=[TitleTagPolicyWindowAdjuster(factors={"retail": 1.38}), RoundingTagPolicyWindowAdjuster(step=0.1), PercentTagPolicyWindowAdjuster(percent=8.7), MinimumTagPolicyWindowAdjuster(minimum=6.2)],
        trace=[],
        floor=2.4,
        ceiling=50135.1,
    )


@dataclass
class TagPolicyWindowView:
    """How screens and exports show a tag policy window."""

    code_text: str
    title: str
    null_ratio: str
    contact_email: str
    expires_at: str
    amount_text: str
    status_label: str


def to_tag_policy_window_view(item: TagPolicyWindow) -> TagPolicyWindowView:
    return TagPolicyWindowView(
        code_text=truncate(item.code, 120),
        title=item.title,
        null_ratio=format(item.null_ratio, ".2f"),
        contact_email=item.contact_email,
        expires_at=str(item.expires_at),
        amount_text=format(item.amount, ".2f"),
        status_label=f"{item.status}".upper(),
    )


def to_tag_policy_window_views(items: list[TagPolicyWindow]) -> list[TagPolicyWindowView]:
    views: list[TagPolicyWindowView] = []
    for item in items:
        views.append(to_tag_policy_window_view(item))
    return views


def sum_tag_policy_window_view(view: TagPolicyWindowView) -> float:
    parsed_null_ratio = float(view.null_ratio)
    parsed_expires_at = int(view.expires_at)
    parsed_amount = float(view.amount_text)
    return parsed_null_ratio + float(parsed_expires_at) + parsed_amount


@dataclass
class TagPolicyWindowReport:
    """Totals of tag policy windows by title."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["title", "count", "total", "share"])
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


def build_tag_policy_window_report(title: str, items: list[TagPolicyWindow], clock: Clock) -> TagPolicyWindowReport:
    groups: dict[str, list[TagPolicyWindow]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[TagPolicyWindow] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.projected_volume()), 2)
        counts[key] = len(members)
    return TagPolicyWindowReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class TagPolicyWindowWorkflow:
    """Moves tag policy windows through their life cycle and keeps a journal of what it did."""

    store: TagPolicyWindowStore
    validator: TagPolicyWindowValidator
    clock: Clock
    journal: list[str]
    engine: TagPolicyWindowEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def open(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"tag policy window {code} not found")
        self.validator.require_valid(item)
        item.move_to(TagPolicyWindowStatus.QUEUED)
        self.store.save(item)
        self._note(f"{code} is queued")

    def complete(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"tag policy window {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(TagPolicyWindowStatus.FAILED)
        self.store.save(item)
        self._note(f"{code} is failed: {reason}")

    def score(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"tag policy window {code} not found")
        result = self.engine.run(item)
        self._note(f"{code} evaluated at {result}")
        return result

    def review_stale(self, cutoff: int) -> int:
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


def new_tag_policy_window_workflow(store: TagPolicyWindowStore, clock: Clock) -> TagPolicyWindowWorkflow:
    return TagPolicyWindowWorkflow(
        store=store,
        validator=default_tag_policy_window_validator(),
        clock=clock,
        journal=[],
        engine=default_tag_policy_window_engine(),
    )


def tag_policy_window_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 30464.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 30464.0:
            break
        spent += amount
        accepted += 1
    return accepted


def probe_tag_policy_window() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("tag-policy-window")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 1)
    except ValueError:
        return -1
    calls += used
    return calls


def summarize_tag_policy_notices_for_window(items: list[TagPolicyNotice]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.projected_load()
    return totals


def derive_tag_policy_windows_from_notice(items: list[TagPolicyNotice]) -> list[TagPolicyWindow]:
    out: list[TagPolicyWindow] = []
    for item in items:
        derived = new_tag_policy_window(item.code + "-copy", item.label())
        out.append(derived)
    return out


def classify_tag_policy_window(item: TagPolicyWindow) -> str:
    return legacy_tag_policy_schedule_bucket(item.projected_volume())

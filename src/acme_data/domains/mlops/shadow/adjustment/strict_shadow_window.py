"""Strict shadow windows: the record, its validation rules, stores, views, reports, policies, and what it derives from
other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.mlops.deployment.manifests.deployment_policy import DeploymentPolicy
from acme_data.domains.mlops.deployment.manifests.scheduled_deployment_cycle import (
    classify_scheduled_deployment_cycle,
)
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take
from acme_data.kit.numbers import clamp, percent
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class StrictShadowWindowStatus(StrEnum):
    """Where a strict shadow window is in its life cycle."""

    DRAFT = "draft"
    PENDING = "pending"
    ACTIVE = "active"
    SUSPENDED = "suspended"
    CLOSED = "closed"


@dataclass
class StrictShadowWindow:
    """One strict shadow window, with what the planners need to act on it."""

    code: str
    label: str
    attempts: int
    tags: list[str]
    margin: float
    title: str
    amount: float
    version: int
    batch_size: int
    status: StrictShadowWindowStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case StrictShadowWindowStatus.CLOSED:
                return True
        return False

    def can_move_to(self, next_: StrictShadowWindowStatus) -> bool:
        match self.status:
            case StrictShadowWindowStatus.DRAFT:
                return next_ == StrictShadowWindowStatus.ACTIVE or next_ == StrictShadowWindowStatus.CLOSED
            case StrictShadowWindowStatus.PENDING:
                return next_ == StrictShadowWindowStatus.ACTIVE or next_ == StrictShadowWindowStatus.CLOSED
            case StrictShadowWindowStatus.ACTIVE:
                match next_:
                    case StrictShadowWindowStatus.SUSPENDED:
                        return True
                return False
            case StrictShadowWindowStatus.SUSPENDED:
                return next_ == StrictShadowWindowStatus.CLOSED
        return False

    def move_to(self, next_: StrictShadowWindowStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"strict shadow window {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.version += 1

    def display_label(self) -> str:
        return f"{'strict shadow window'} {self.code}"

    def has_tag(self, tag: str) -> bool:
        for candidate in self.tags:
            if normalize(candidate) == normalize(tag):
                return True
        return False

    def adjusted_volume(self) -> float:
        return round(self.amount * self.margin, 2)

    def copy(self) -> StrictShadowWindow:
        return StrictShadowWindow(
            code=self.code,
            label=self.label,
            attempts=self.attempts,
            tags=self.tags,
            margin=self.margin,
            title=self.title,
            amount=self.amount,
            version=self.version,
            batch_size=self.batch_size,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.label)


def new_strict_shadow_window(code: str, label: str) -> StrictShadowWindow:
    """Starts a strict shadow window in status draft."""
    return StrictShadowWindow(
        code=code,
        label=label,
        attempts=0,
        tags=[],
        margin=0.0,
        title="",
        amount=0.0,
        version=0,
        batch_size=0,
        status=StrictShadowWindowStatus.DRAFT,
    )


class StrictShadowWindowRule(Protocol):
    """A rule a strict shadow window must pass. Check returns its problems, or none."""

    def check(self, item: StrictShadowWindow) -> list[str]: ...


@dataclass
class StrictShadowWindowRequiredLabelRule:
    message: str

    def check(self, item: StrictShadowWindow) -> list[str]:
        if item.label.strip() == "":
            return [self.message]
        return []


@dataclass
class StrictShadowWindowLabelLengthRule:
    max_length: int

    def check(self, item: StrictShadowWindow) -> list[str]:
        size = len(item.label)
        if size > self.max_length:
            return [f"label is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class StrictShadowWindowTagsLimitRule:
    max_count: int
    banned: list[str]

    def check(self, item: StrictShadowWindow) -> list[str]:
        problems: list[str] = []
        if len(item.tags) > self.max_count:
            problems.append(f"has {len(item.tags)} tags, at most {self.max_count} allowed")
        for tag in item.tags:
            if tag in self.banned:
                problems.append(f"tag {tag} is not allowed")
        return problems


@dataclass
class StrictShadowWindowValidator:
    """Runs every rule of a strict shadow window."""

    rules: list[StrictShadowWindowRule]

    def validate(self, item: StrictShadowWindow) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: StrictShadowWindow) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[StrictShadowWindow]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_strict_shadow_window_validator() -> StrictShadowWindowValidator:
    return StrictShadowWindowValidator(
        rules=[StrictShadowWindowRequiredLabelRule(message="strict shadow window needs a value"), StrictShadowWindowLabelLengthRule(max_length=120), StrictShadowWindowTagsLimitRule(max_count=64, banned=["legacy"])],
    )


class StrictShadowWindowStore(Protocol):
    """Keeps strict shadow windows by code."""

    def find(self, code: str) -> StrictShadowWindow | None: ...

    def save(self, item: StrictShadowWindow) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[StrictShadowWindow]: ...


@dataclass
class MemoryStrictShadowWindowStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, StrictShadowWindow]
    order: list[str]

    def find(self, code: str) -> StrictShadowWindow | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: StrictShadowWindow) -> None:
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

    def list(self) -> list[StrictShadowWindow]:
        out: list[StrictShadowWindow] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_strict_shadow_window_store() -> StrictShadowWindowStore:
    return MemoryStrictShadowWindowStore(items={}, order=[])


@dataclass
class CachedStrictShadowWindowStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryStrictShadowWindowStore
    entries: dict[str, StrictShadowWindow]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> StrictShadowWindow | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> StrictShadowWindow | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: StrictShadowWindow) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[StrictShadowWindow]:
        return self.inner.list()


def new_cached_strict_shadow_window_store(
    inner: MemoryStrictShadowWindowStore,
    ttl: int,
    clock: Clock,
) -> StrictShadowWindowStore:
    return CachedStrictShadowWindowStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class StrictShadowWindowQuery:
    """Selects strict shadow windows. Empty fields match all."""

    label: str
    min_batch_size: int
    statuses: list[str]
    limit: int

    def matches(self, item: StrictShadowWindow) -> bool:
        if self.label != "" and normalize(item.label) != normalize(self.label):
            return False
        if item.batch_size < self.min_batch_size:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[StrictShadowWindow]) -> list[StrictShadowWindow]:
        matched: list[StrictShadowWindow] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_strict_shadow_windows(
    store: StrictShadowWindowStore,
    query: StrictShadowWindowQuery,
) -> list[StrictShadowWindow]:
    return query.apply(store.list())


@dataclass
class StrictShadowWindowView:
    """How screens and exports show a strict shadow window."""

    code_text: str
    label: str
    attempts: str
    margin_text: str
    title_text: str
    amount: str
    version_text: str
    batch_size: str
    status_label: str


def to_strict_shadow_window_view(item: StrictShadowWindow) -> StrictShadowWindowView:
    return StrictShadowWindowView(
        code_text=item.code,
        label=truncate(item.label, 80),
        attempts=str(item.attempts),
        margin_text=format(item.margin, ".2f"),
        title_text=truncate(item.title, 64),
        amount=format(item.amount, ".2f"),
        version_text=str(item.version),
        batch_size=str(item.batch_size),
        status_label=f"{item.status}".upper(),
    )


def to_strict_shadow_window_views(items: list[StrictShadowWindow]) -> list[StrictShadowWindowView]:
    views: list[StrictShadowWindowView] = []
    for item in items:
        views.append(to_strict_shadow_window_view(item))
    return views


def sum_strict_shadow_window_view(view: StrictShadowWindowView) -> float:
    parsed_attempts = int(view.attempts)
    parsed_margin = float(view.margin_text)
    parsed_amount = float(view.amount)
    return float(parsed_attempts) + parsed_margin + parsed_amount


@dataclass
class StrictShadowWindowReport:
    """Totals of strict shadow windows by label."""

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


def build_strict_shadow_window_report(
    title: str,
    items: list[StrictShadowWindow],
    clock: Clock,
) -> StrictShadowWindowReport:
    groups: dict[str, list[StrictShadowWindow]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[StrictShadowWindow] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.adjusted_volume()), 2)
        counts[key] = len(members)
    return StrictShadowWindowReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def strict_shadow_window_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 99)) * 1.84
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def classify_strict_shadow_window(score: float) -> str:
    """Names the band a strict shadow window score falls in."""
    if score < 6.2:
        return "high"
    if score < 73.9:
        return "ok"
    if score < 74.5:
        return "low"
    if score < 88.9:
        return "minimal"
    return "critical"


def strict_shadow_window_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    # No grace period.
    return span // 86400


def normalize_strict_shadow_window_code(code: str) -> str:
    """Puts a strict shadow window code in its canonical SSW- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("SSW-"):
        return clean
    return f"SSW-{clean.replace(' ', '-')}"


def summarize_deployment_policies_for_window(items: list[DeploymentPolicy]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.measured_value()
    return totals


def derive_strict_shadow_windows_from_policy(items: list[DeploymentPolicy]) -> list[StrictShadowWindow]:
    out: list[StrictShadowWindow] = []
    for item in items:
        derived = new_strict_shadow_window(item.code + "-next", item.label())
        out.append(derived)
    return out


def assign_strict_shadow_window(item: StrictShadowWindow) -> str:
    return classify_scheduled_deployment_cycle(item.adjusted_volume())

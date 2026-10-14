"""Join path targets: the record, its validation rules, stores, views, policies, and what it derives from other
records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.semantic.join_path.entry.fallback_join_path_baseline import (
    FallbackJoinPathBaseline,
    classify_fallback_join_path_baseline,
)
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize, truncate


class JoinPathTargetStatus(StrEnum):
    """Where a join path target is in its life cycle."""

    PROPOSED = "proposed"
    APPROVED = "approved"
    REJECTED = "rejected"
    WITHDRAWN = "withdrawn"


@dataclass
class JoinPathTarget:
    """One join path target, with what the planners need to act on it."""

    code: str
    title: str
    watermark: int
    budget: float
    retries: int
    batch_size: int
    status: JoinPathTargetStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case JoinPathTargetStatus.WITHDRAWN:
                return True
        return False

    def can_move_to(self, next_: JoinPathTargetStatus) -> bool:
        match self.status:
            case JoinPathTargetStatus.PROPOSED:
                match next_:
                    case JoinPathTargetStatus.APPROVED:
                        return True
                return False
            case JoinPathTargetStatus.APPROVED:
                return next_ == JoinPathTargetStatus.WITHDRAWN
            case JoinPathTargetStatus.REJECTED:
                match next_:
                    case JoinPathTargetStatus.WITHDRAWN:
                        return True
                return False
        return False

    def move_to(self, next_: JoinPathTargetStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"join path target {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code} ({self.title})"

    def weighted_load(self) -> float:
        return round(float(self.watermark) * float(self.batch_size), 2)

    def copy(self) -> JoinPathTarget:
        return JoinPathTarget(
            code=self.code,
            title=self.title,
            watermark=self.watermark,
            budget=self.budget,
            retries=self.retries,
            batch_size=self.batch_size,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.title)


def new_join_path_target(code: str, title: str) -> JoinPathTarget:
    """Starts a join path target in status proposed."""
    return JoinPathTarget(
        code=code,
        title=title,
        watermark=0,
        budget=0.0,
        retries=0,
        batch_size=0,
        status=JoinPathTargetStatus.PROPOSED,
    )


class JoinPathTargetRule(Protocol):
    """A rule a join path target must pass. Check returns its problems, or none."""

    def check(self, item: JoinPathTarget) -> list[str]: ...


@dataclass
class JoinPathTargetRequiredTitleRule:
    message: str

    def check(self, item: JoinPathTarget) -> list[str]:
        if item.title.strip() == "":
            return [self.message]
        return []


@dataclass
class JoinPathTargetTitleLengthRule:
    max_length: int

    def check(self, item: JoinPathTarget) -> list[str]:
        size = len(item.title)
        if size > self.max_length:
            return [f"title is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class JoinPathTargetRequiredCodeRule:
    message: str

    def check(self, item: JoinPathTarget) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class JoinPathTargetCodePrefixRule:
    prefix: str

    def check(self, item: JoinPathTarget) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class JoinPathTargetValidator:
    """Runs every rule of a join path target."""

    rules: list[JoinPathTargetRule]

    def validate(self, item: JoinPathTarget) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: JoinPathTarget) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[JoinPathTarget]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_join_path_target_validator() -> JoinPathTargetValidator:
    return JoinPathTargetValidator(
        rules=[JoinPathTargetRequiredTitleRule(message="join path target needs an entry"), JoinPathTargetTitleLengthRule(max_length=32), JoinPathTargetRequiredCodeRule(message="join path target needs this field"), JoinPathTargetCodePrefixRule(prefix="Q")],
    )


class JoinPathTargetStore(Protocol):
    """Keeps join path targets by code."""

    def find(self, code: str) -> JoinPathTarget | None: ...

    def save(self, item: JoinPathTarget) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[JoinPathTarget]: ...


@dataclass
class MemoryJoinPathTargetStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, JoinPathTarget]
    order: list[str]

    def find(self, code: str) -> JoinPathTarget | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: JoinPathTarget) -> None:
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

    def list(self) -> list[JoinPathTarget]:
        out: list[JoinPathTarget] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_join_path_target_store() -> JoinPathTargetStore:
    return MemoryJoinPathTargetStore(items={}, order=[])


@dataclass
class CachedJoinPathTargetStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryJoinPathTargetStore
    entries: dict[str, JoinPathTarget]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> JoinPathTarget | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> JoinPathTarget | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: JoinPathTarget) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[JoinPathTarget]:
        return self.inner.list()


def new_cached_join_path_target_store(
    inner: MemoryJoinPathTargetStore,
    ttl: int,
    clock: Clock,
) -> JoinPathTargetStore:
    return CachedJoinPathTargetStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class JoinPathTargetQuery:
    """Selects join path targets. Empty fields match all."""

    title: str
    min_batch_size: int
    statuses: list[str]
    limit: int

    def matches(self, item: JoinPathTarget) -> bool:
        if self.title != "" and normalize(item.title) != normalize(self.title):
            return False
        if item.batch_size < self.min_batch_size:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[JoinPathTarget]) -> list[JoinPathTarget]:
        matched: list[JoinPathTarget] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_join_path_targets(store: JoinPathTargetStore, query: JoinPathTargetQuery) -> list[JoinPathTarget]:
    return query.apply(store.list())


@dataclass
class JoinPathTargetView:
    """How screens and exports show a join path target."""

    code: str
    title: str
    watermark: str
    budget_text: str
    retries: str
    batch_size_text: str
    status_label: str


def to_join_path_target_view(item: JoinPathTarget) -> JoinPathTargetView:
    return JoinPathTargetView(
        code=truncate(item.code, 64),
        title=item.title,
        watermark=str(item.watermark),
        budget_text=format(item.budget, ".2f"),
        retries=str(item.retries),
        batch_size_text=str(item.batch_size),
        status_label=f"{item.status}".upper(),
    )


def to_join_path_target_views(items: list[JoinPathTarget]) -> list[JoinPathTargetView]:
    views: list[JoinPathTargetView] = []
    for item in items:
        views.append(to_join_path_target_view(item))
    return views


def sum_join_path_target_view(view: JoinPathTargetView) -> float:
    parsed_watermark = int(view.watermark)
    parsed_budget = float(view.budget_text)
    parsed_retries = int(view.retries)
    return float(parsed_watermark) + parsed_budget + float(parsed_retries)


def normalize_join_path_target_code(code: str) -> str:
    """Puts a join path target code in its canonical JPT- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("JPT-"):
        return clean
    return f"JPT-{clean.replace(' ', '-')}"


def join_path_target_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 60:
        return 0
    return span // 86400


def probe_join_path_target() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("join-path-target")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 4)
    except ValueError:
        return -1
    calls += used
    return calls


def join_path_target_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 40823.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 40823.0:
            break
        spent += amount
        accepted += 1
    return accepted


def summarize_fallback_join_path_baselines_for_target(items: list[FallbackJoinPathBaseline]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.measured_value()
    return totals


def derive_join_path_targets_from_baseline(items: list[FallbackJoinPathBaseline]) -> list[JoinPathTarget]:
    out: list[JoinPathTarget] = []
    for item in items:
        derived = new_join_path_target(item.code + "-copy", item.display_label())
        out.append(derived)
    return out


def estimate_join_path_target(item: JoinPathTarget) -> str:
    return classify_fallback_join_path_baseline(item.weighted_load())

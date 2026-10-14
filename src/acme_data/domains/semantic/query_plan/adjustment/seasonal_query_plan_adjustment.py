"""Seasonal query plan adjustments: the record, its validation rules, stores, views, workflow, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.numbers import round_to
from acme_data.kit.text import normalize, truncate


class SeasonalQueryPlanAdjustmentStatus(StrEnum):
    """Where a seasonal query plan adjustment is in its life cycle."""

    IDLE = "idle"
    WARMING = "warming"
    READY = "ready"
    DRAINING = "draining"
    STOPPED = "stopped"


@dataclass
class SeasonalQueryPlanAdjustment:
    """One seasonal query plan adjustment, with what the planners need to act on it."""

    code: str
    title: str
    batch_size: int
    region: str
    amount: float
    ratio: float
    tags: list[str]
    status: SeasonalQueryPlanAdjustmentStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case SeasonalQueryPlanAdjustmentStatus.STOPPED:
                return True
        return False

    def can_move_to(self, next_: SeasonalQueryPlanAdjustmentStatus) -> bool:
        match self.status:
            case SeasonalQueryPlanAdjustmentStatus.IDLE:
                return next_ == SeasonalQueryPlanAdjustmentStatus.WARMING
            case SeasonalQueryPlanAdjustmentStatus.WARMING:
                return next_ == SeasonalQueryPlanAdjustmentStatus.READY or next_ == SeasonalQueryPlanAdjustmentStatus.DRAINING
            case SeasonalQueryPlanAdjustmentStatus.READY:
                return next_ == SeasonalQueryPlanAdjustmentStatus.DRAINING or next_ == SeasonalQueryPlanAdjustmentStatus.STOPPED
            case SeasonalQueryPlanAdjustmentStatus.DRAINING:
                return next_ == SeasonalQueryPlanAdjustmentStatus.STOPPED
        return False

    def move_to(self, next_: SeasonalQueryPlanAdjustmentStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"seasonal query plan adjustment {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{'seasonal query plan adjustment'} {self.code}"

    def has_tag(self, tag: str) -> bool:
        for candidate in self.tags:
            if normalize(candidate) == normalize(tag):
                return True
        return False

    def projected_volume(self) -> float:
        return round(self.amount + float(self.batch_size), 2)

    def copy(self) -> SeasonalQueryPlanAdjustment:
        return SeasonalQueryPlanAdjustment(
            code=self.code,
            title=self.title,
            batch_size=self.batch_size,
            region=self.region,
            amount=self.amount,
            ratio=self.ratio,
            tags=self.tags,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.region)


def new_seasonal_query_plan_adjustment(code: str, title: str) -> SeasonalQueryPlanAdjustment:
    """Starts a seasonal query plan adjustment in status idle."""
    return SeasonalQueryPlanAdjustment(
        code=code,
        title=title,
        batch_size=0,
        region="",
        amount=0.0,
        ratio=0.0,
        tags=[],
        status=SeasonalQueryPlanAdjustmentStatus.IDLE,
    )


class SeasonalQueryPlanAdjustmentRule(Protocol):
    """A rule a seasonal query plan adjustment must pass. Check returns its problems, or none."""

    def check(self, item: SeasonalQueryPlanAdjustment) -> list[str]: ...


@dataclass
class SeasonalQueryPlanAdjustmentTitleLengthRule:
    max_length: int

    def check(self, item: SeasonalQueryPlanAdjustment) -> list[str]:
        size = len(item.title)
        if size > self.max_length:
            return [f"title is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class SeasonalQueryPlanAdjustmentAllowedRegionRule:
    allowed: list[str]

    def check(self, item: SeasonalQueryPlanAdjustment) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.region) in self.allowed:
            return [f"region {item.region} is expired"]
        return []


@dataclass
class SeasonalQueryPlanAdjustmentBatchSizeRangeRule:
    min: int
    max: int

    def check(self, item: SeasonalQueryPlanAdjustment) -> list[str]:
        value = item.batch_size
        if value < self.min or value > self.max:
            return [f"batch size {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class SeasonalQueryPlanAdjustmentRequiredCodeRule:
    message: str

    def check(self, item: SeasonalQueryPlanAdjustment) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class SeasonalQueryPlanAdjustmentTagsLimitRule:
    max_count: int
    banned: list[str]

    def check(self, item: SeasonalQueryPlanAdjustment) -> list[str]:
        problems: list[str] = []
        if len(item.tags) > self.max_count:
            problems.append(f"has {len(item.tags)} tags, at most {self.max_count} allowed")
        for tag in item.tags:
            if tag in self.banned:
                problems.append(f"tag {tag} is not allowed")
        return problems


@dataclass
class SeasonalQueryPlanAdjustmentValidator:
    """Runs every rule of a seasonal query plan adjustment."""

    rules: list[SeasonalQueryPlanAdjustmentRule]

    def validate(self, item: SeasonalQueryPlanAdjustment) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: SeasonalQueryPlanAdjustment) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[SeasonalQueryPlanAdjustment]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_seasonal_query_plan_adjustment_validator() -> SeasonalQueryPlanAdjustmentValidator:
    return SeasonalQueryPlanAdjustmentValidator(
        rules=[SeasonalQueryPlanAdjustmentTitleLengthRule(max_length=255), SeasonalQueryPlanAdjustmentAllowedRegionRule(allowed=["tiered"]), SeasonalQueryPlanAdjustmentBatchSizeRangeRule(min=64, max=86400), SeasonalQueryPlanAdjustmentRequiredCodeRule(message="seasonal query plan adjustment needs this field"), SeasonalQueryPlanAdjustmentTagsLimitRule(max_count=255, banned=["rolling", "pending"])],
    )


class SeasonalQueryPlanAdjustmentStore(Protocol):
    """Keeps seasonal query plan adjustments by code."""

    def find(self, code: str) -> SeasonalQueryPlanAdjustment | None: ...

    def save(self, item: SeasonalQueryPlanAdjustment) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[SeasonalQueryPlanAdjustment]: ...


@dataclass
class MemorySeasonalQueryPlanAdjustmentStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, SeasonalQueryPlanAdjustment]
    order: list[str]

    def find(self, code: str) -> SeasonalQueryPlanAdjustment | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: SeasonalQueryPlanAdjustment) -> None:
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

    def list(self) -> list[SeasonalQueryPlanAdjustment]:
        out: list[SeasonalQueryPlanAdjustment] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_seasonal_query_plan_adjustment_store() -> SeasonalQueryPlanAdjustmentStore:
    return MemorySeasonalQueryPlanAdjustmentStore(items={}, order=[])


@dataclass
class CachedSeasonalQueryPlanAdjustmentStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemorySeasonalQueryPlanAdjustmentStore
    entries: dict[str, SeasonalQueryPlanAdjustment]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> SeasonalQueryPlanAdjustment | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> SeasonalQueryPlanAdjustment | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: SeasonalQueryPlanAdjustment) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[SeasonalQueryPlanAdjustment]:
        return self.inner.list()


def new_cached_seasonal_query_plan_adjustment_store(
    inner: MemorySeasonalQueryPlanAdjustmentStore,
    ttl: int,
    clock: Clock,
) -> SeasonalQueryPlanAdjustmentStore:
    return CachedSeasonalQueryPlanAdjustmentStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class SeasonalQueryPlanAdjustmentQuery:
    """Selects seasonal query plan adjustments. Empty fields match all."""

    region: str
    min_batch_size: int
    statuses: list[str]
    limit: int

    def matches(self, item: SeasonalQueryPlanAdjustment) -> bool:
        if self.region != "" and normalize(item.region) != normalize(self.region):
            return False
        if item.batch_size < self.min_batch_size:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[SeasonalQueryPlanAdjustment]) -> list[SeasonalQueryPlanAdjustment]:
        matched: list[SeasonalQueryPlanAdjustment] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_seasonal_query_plan_adjustments(
    store: SeasonalQueryPlanAdjustmentStore,
    query: SeasonalQueryPlanAdjustmentQuery,
) -> list[SeasonalQueryPlanAdjustment]:
    return query.apply(store.list())


@dataclass
class SeasonalQueryPlanAdjustmentView:
    """How screens and exports show a seasonal query plan adjustment."""

    code_text: str
    title: str
    batch_size: str
    region: str
    amount_text: str
    ratio: str
    status_label: str


def to_seasonal_query_plan_adjustment_view(item: SeasonalQueryPlanAdjustment) -> SeasonalQueryPlanAdjustmentView:
    return SeasonalQueryPlanAdjustmentView(
        code_text=item.code,
        title=item.title,
        batch_size=str(item.batch_size),
        region=truncate(item.region, 120),
        amount_text=format(item.amount, ".2f"),
        ratio=format(item.ratio, ".2f"),
        status_label=f"{item.status}".upper(),
    )


def to_seasonal_query_plan_adjustment_views(
    items: list[SeasonalQueryPlanAdjustment],
) -> list[SeasonalQueryPlanAdjustmentView]:
    views: list[SeasonalQueryPlanAdjustmentView] = []
    for item in items:
        views.append(to_seasonal_query_plan_adjustment_view(item))
    return views


def sum_seasonal_query_plan_adjustment_view(view: SeasonalQueryPlanAdjustmentView) -> float:
    parsed_batch_size = int(view.batch_size)
    parsed_amount = float(view.amount_text)
    parsed_ratio = float(view.ratio)
    return float(parsed_batch_size) + parsed_amount + parsed_ratio


@dataclass
class SeasonalQueryPlanAdjustmentService:
    """Moves seasonal query plan adjustments through their life cycle and keeps a journal of what it did."""

    store: SeasonalQueryPlanAdjustmentStore
    validator: SeasonalQueryPlanAdjustmentValidator
    clock: Clock
    journal: list[str]

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def advance(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"seasonal query plan adjustment {code} not found")
        self.validator.require_valid(item)
        item.move_to(SeasonalQueryPlanAdjustmentStatus.WARMING)
        self.store.save(item)
        self._note(f"{code} is warming")

    def retire(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"seasonal query plan adjustment {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(SeasonalQueryPlanAdjustmentStatus.STOPPED)
        self.store.save(item)
        self._note(f"{code} is stopped: {reason}")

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


def new_seasonal_query_plan_adjustment_service(
    store: SeasonalQueryPlanAdjustmentStore,
    clock: Clock,
) -> SeasonalQueryPlanAdjustmentService:
    return SeasonalQueryPlanAdjustmentService(
        store=store,
        validator=default_seasonal_query_plan_adjustment_validator(),
        clock=clock,
        journal=[],
    )


def seasonal_query_plan_adjustment_bucket(value: float) -> str:
    lower = round_to(value - 5.0, 10.0)
    return f"{lower}-{lower + 10.0}"


def seasonal_query_plan_adjustment_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 33210.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 33210.0:
            break
        spent += amount
        accepted += 1
    return accepted


def classify_seasonal_query_plan_adjustment(score: float) -> str:
    """Names the band a seasonal query plan adjustment score falls in."""
    if score < 1.0:
        return "medium"
    if score < 1.5:
        return "elevated"
    if score < 86.4:
        return "critical"
    return "high"

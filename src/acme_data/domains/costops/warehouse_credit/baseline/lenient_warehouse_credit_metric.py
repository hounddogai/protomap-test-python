"""Lenient warehouse credit metrics: the record, its validation rules, stores, views, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.numbers import clamp, round_to
from acme_data.kit.text import normalize, truncate


class LenientWarehouseCreditMetricStatus(StrEnum):
    """Where a lenient warehouse credit metric is in its life cycle."""

    REQUESTED = "requested"
    GRANTED = "granted"
    REVOKED = "revoked"
    EXPIRED = "expired"


@dataclass
class LenientWarehouseCreditMetric:
    """A lenient warehouse credit metric. Its code is unique within a tenant."""

    code: str
    name: str
    active: bool
    partition: str
    job_id: str
    null_ratio: float
    priority: int
    ceiling: float
    visible: bool
    channel: str
    expires_at: int
    status: LenientWarehouseCreditMetricStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case LenientWarehouseCreditMetricStatus.EXPIRED:
                return True
        return False

    def can_move_to(self, next_: LenientWarehouseCreditMetricStatus) -> bool:
        match self.status:
            case LenientWarehouseCreditMetricStatus.REQUESTED:
                match next_:
                    case LenientWarehouseCreditMetricStatus.GRANTED | LenientWarehouseCreditMetricStatus.REVOKED:
                        return True
                return False
            case LenientWarehouseCreditMetricStatus.GRANTED:
                match next_:
                    case LenientWarehouseCreditMetricStatus.REVOKED | LenientWarehouseCreditMetricStatus.EXPIRED:
                        return True
                return False
            case LenientWarehouseCreditMetricStatus.REVOKED:
                match next_:
                    case LenientWarehouseCreditMetricStatus.EXPIRED:
                        return True
                return False
        return False

    def move_to(self, next_: LenientWarehouseCreditMetricStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"lenient warehouse credit metric {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.expires_at = int(time.time())

    def label(self) -> str:
        return f"{self.code}: {self.name}"

    def adjusted_exposure(self) -> float:
        return round(self.null_ratio - float(self.expires_at), 2)

    def copy(self) -> LenientWarehouseCreditMetric:
        return LenientWarehouseCreditMetric(
            code=self.code,
            name=self.name,
            active=self.active,
            partition=self.partition,
            job_id=self.job_id,
            null_ratio=self.null_ratio,
            priority=self.priority,
            ceiling=self.ceiling,
            visible=self.visible,
            channel=self.channel,
            expires_at=self.expires_at,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.channel)


def new_lenient_warehouse_credit_metric(code: str, name: str) -> LenientWarehouseCreditMetric:
    """Starts a lenient warehouse credit metric in status requested."""
    return LenientWarehouseCreditMetric(
        code=code,
        name=name,
        active=False,
        partition="",
        job_id="",
        null_ratio=0.0,
        priority=0,
        ceiling=0.0,
        visible=False,
        channel="",
        expires_at=0,
        status=LenientWarehouseCreditMetricStatus.REQUESTED,
    )


class LenientWarehouseCreditMetricRule(Protocol):
    """A rule a lenient warehouse credit metric must pass. Check returns its problems, or none."""

    def check(self, item: LenientWarehouseCreditMetric) -> list[str]: ...


@dataclass
class LenientWarehouseCreditMetricJobIdLengthRule:
    max_length: int

    def check(self, item: LenientWarehouseCreditMetric) -> list[str]:
        size = len(item.job_id)
        if size > self.max_length:
            return [f"job id is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class LenientWarehouseCreditMetricCeilingRangeRule:
    min: float
    max: float

    def check(self, item: LenientWarehouseCreditMetric) -> list[str]:
        value = item.ceiling
        problems: list[str] = []
        if value < self.min:
            problems.append(f"ceiling {value} is below {self.min}")
        if value > self.max:
            problems.append(f"ceiling {value} is above {self.max}")
        return problems


@dataclass
class LenientWarehouseCreditMetricActiveGuardRule:
    limit: float

    def check(self, item: LenientWarehouseCreditMetric) -> list[str]:
        if item.active and item.null_ratio > self.limit:
            return [f"null ratio {item.null_ratio} exceeds {self.limit} while active"]
        return []


@dataclass
class LenientWarehouseCreditMetricRequiredNameRule:
    message: str

    def check(self, item: LenientWarehouseCreditMetric) -> list[str]:
        if item.name.strip() == "":
            return [self.message]
        return []


@dataclass
class LenientWarehouseCreditMetricNullRatioRangeRule:
    min: float
    max: float

    def check(self, item: LenientWarehouseCreditMetric) -> list[str]:
        value = item.null_ratio
        if value < self.min or value > self.max:
            return [f"null ratio {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class LenientWarehouseCreditMetricCodePrefixRule:
    prefix: str

    def check(self, item: LenientWarehouseCreditMetric) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class LenientWarehouseCreditMetricValidator:
    """Runs every rule of a lenient warehouse credit metric."""

    rules: list[LenientWarehouseCreditMetricRule]

    def validate(self, item: LenientWarehouseCreditMetric) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: LenientWarehouseCreditMetric) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[LenientWarehouseCreditMetric]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_lenient_warehouse_credit_metric_validator() -> LenientWarehouseCreditMetricValidator:
    return LenientWarehouseCreditMetricValidator(
        rules=[LenientWarehouseCreditMetricJobIdLengthRule(max_length=16), LenientWarehouseCreditMetricCeilingRangeRule(min=2.2, max=471.1), LenientWarehouseCreditMetricActiveGuardRule(limit=2.7), LenientWarehouseCreditMetricRequiredNameRule(message="lenient warehouse credit metric needs this field"), LenientWarehouseCreditMetricNullRatioRangeRule(min=9.4, max=1715.8), LenientWarehouseCreditMetricCodePrefixRule(prefix="X")],
    )


class LenientWarehouseCreditMetricStore(Protocol):
    """Keeps lenient warehouse credit metrics by code."""

    def find(self, code: str) -> LenientWarehouseCreditMetric | None: ...

    def save(self, item: LenientWarehouseCreditMetric) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[LenientWarehouseCreditMetric]: ...


@dataclass
class MemoryLenientWarehouseCreditMetricStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, LenientWarehouseCreditMetric]
    order: list[str]

    def find(self, code: str) -> LenientWarehouseCreditMetric | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: LenientWarehouseCreditMetric) -> None:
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

    def list(self) -> list[LenientWarehouseCreditMetric]:
        out: list[LenientWarehouseCreditMetric] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_lenient_warehouse_credit_metric_store() -> LenientWarehouseCreditMetricStore:
    return MemoryLenientWarehouseCreditMetricStore(items={}, order=[])


@dataclass
class CachedLenientWarehouseCreditMetricStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryLenientWarehouseCreditMetricStore
    entries: dict[str, LenientWarehouseCreditMetric]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> LenientWarehouseCreditMetric | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> LenientWarehouseCreditMetric | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: LenientWarehouseCreditMetric) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[LenientWarehouseCreditMetric]:
        return self.inner.list()


def new_cached_lenient_warehouse_credit_metric_store(
    inner: MemoryLenientWarehouseCreditMetricStore,
    ttl: int,
    clock: Clock,
) -> LenientWarehouseCreditMetricStore:
    return CachedLenientWarehouseCreditMetricStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class LenientWarehouseCreditMetricQuery:
    """Selects lenient warehouse credit metrics. Empty fields match all."""

    channel: str
    min_ceiling: float
    statuses: list[str]
    limit: int

    def matches(self, item: LenientWarehouseCreditMetric) -> bool:
        if self.channel != "" and normalize(item.channel) != normalize(self.channel):
            return False
        if item.ceiling < self.min_ceiling:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[LenientWarehouseCreditMetric]) -> list[LenientWarehouseCreditMetric]:
        matched: list[LenientWarehouseCreditMetric] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_lenient_warehouse_credit_metrics(
    store: LenientWarehouseCreditMetricStore,
    query: LenientWarehouseCreditMetricQuery,
) -> list[LenientWarehouseCreditMetric]:
    return query.apply(store.list())


@dataclass
class LenientWarehouseCreditMetricView:
    """How screens and exports show a lenient warehouse credit metric."""

    code: str
    name: str
    active: str
    partition: str
    job_id_text: str
    null_ratio_text: str
    priority: str
    ceiling_text: str
    visible: str
    channel: str
    expires_at: str
    status_label: str


def to_lenient_warehouse_credit_metric_view(item: LenientWarehouseCreditMetric) -> LenientWarehouseCreditMetricView:
    return LenientWarehouseCreditMetricView(
        code=item.code,
        name=item.name,
        active=f"{item.active}",
        partition=item.partition,
        job_id_text=item.job_id,
        null_ratio_text=format(item.null_ratio, ".2f"),
        priority=str(item.priority),
        ceiling_text=format(item.ceiling, ".2f"),
        visible=f"{item.visible}",
        channel=truncate(item.channel, 64),
        expires_at=str(item.expires_at),
        status_label=f"{item.status}".upper(),
    )


def to_lenient_warehouse_credit_metric_views(
    items: list[LenientWarehouseCreditMetric],
) -> list[LenientWarehouseCreditMetricView]:
    views: list[LenientWarehouseCreditMetricView] = []
    for item in items:
        views.append(to_lenient_warehouse_credit_metric_view(item))
    return views


def sum_lenient_warehouse_credit_metric_view(view: LenientWarehouseCreditMetricView) -> float:
    parsed_null_ratio = float(view.null_ratio_text)
    parsed_priority = int(view.priority)
    parsed_ceiling = float(view.ceiling_text)
    return parsed_null_ratio + float(parsed_priority) + parsed_ceiling


def lenient_warehouse_credit_metric_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 10)) * 2.32
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def lenient_warehouse_credit_metric_bucket(value: float) -> str:
    lower = round_to(value - 50.0, 100.0)
    return f"{lower}-{lower + 100.0}"

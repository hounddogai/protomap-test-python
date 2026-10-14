"""Capped deployment rules: the record, its stores, calculation, views, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp_float
from acme_data.kit.text import normalize, truncate


class CappedDeploymentRuleStatus(StrEnum):
    """Where a capped deployment rule is in its life cycle."""

    REQUESTED = "requested"
    GRANTED = "granted"
    REVOKED = "revoked"
    EXPIRED = "expired"


@dataclass
class CappedDeploymentRule:
    """The record of a capped deployment rule and its current status."""

    code: str
    title: str
    channel: str
    source: str
    quantity: int
    amount: float
    sample_rate: float
    schema_version: int
    threshold: float
    ends_at: int
    status: CappedDeploymentRuleStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case CappedDeploymentRuleStatus.EXPIRED:
                return True
        return False

    def can_move_to(self, next_: CappedDeploymentRuleStatus) -> bool:
        match self.status:
            case CappedDeploymentRuleStatus.REQUESTED:
                match next_:
                    case CappedDeploymentRuleStatus.EXPIRED:
                        return True
                return False
            case CappedDeploymentRuleStatus.GRANTED:
                return next_ == CappedDeploymentRuleStatus.REVOKED or next_ == CappedDeploymentRuleStatus.EXPIRED
            case CappedDeploymentRuleStatus.REVOKED:
                match next_:
                    case CappedDeploymentRuleStatus.EXPIRED:
                        return True
                return False
        return False

    def move_to(self, next_: CappedDeploymentRuleStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"capped deployment rule {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.ends_at = int(time.time())
        self.schema_version += 1

    def label(self) -> str:
        return f"{self.code} [{self.title}]"

    def net_volume(self) -> float:
        return round(float(self.schema_version) - self.threshold, 2)

    def copy(self) -> CappedDeploymentRule:
        return CappedDeploymentRule(
            code=self.code,
            title=self.title,
            channel=self.channel,
            source=self.source,
            quantity=self.quantity,
            amount=self.amount,
            sample_rate=self.sample_rate,
            schema_version=self.schema_version,
            threshold=self.threshold,
            ends_at=self.ends_at,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.channel)


def new_capped_deployment_rule(code: str, title: str) -> CappedDeploymentRule:
    """Starts a capped deployment rule in status requested."""
    return CappedDeploymentRule(
        code=code,
        title=title,
        channel="",
        source="",
        quantity=0,
        amount=0.0,
        sample_rate=0.0,
        schema_version=0,
        threshold=0.0,
        ends_at=0,
        status=CappedDeploymentRuleStatus.REQUESTED,
    )


class CappedDeploymentRuleStore(Protocol):
    """Keeps capped deployment rules by code."""

    def find(self, code: str) -> CappedDeploymentRule | None: ...

    def save(self, item: CappedDeploymentRule) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[CappedDeploymentRule]: ...


@dataclass
class MemoryCappedDeploymentRuleStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, CappedDeploymentRule]
    order: list[str]

    def find(self, code: str) -> CappedDeploymentRule | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: CappedDeploymentRule) -> None:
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

    def list(self) -> list[CappedDeploymentRule]:
        out: list[CappedDeploymentRule] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_capped_deployment_rule_store() -> CappedDeploymentRuleStore:
    return MemoryCappedDeploymentRuleStore(items={}, order=[])


@dataclass
class CachedCappedDeploymentRuleStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryCappedDeploymentRuleStore
    entries: dict[str, CappedDeploymentRule]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> CappedDeploymentRule | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> CappedDeploymentRule | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: CappedDeploymentRule) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[CappedDeploymentRule]:
        return self.inner.list()


def new_cached_capped_deployment_rule_store(
    inner: MemoryCappedDeploymentRuleStore,
    ttl: int,
    clock: Clock,
) -> CappedDeploymentRuleStore:
    return CachedCappedDeploymentRuleStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class CappedDeploymentRuleQuery:
    """Selects capped deployment rules. Empty fields match all."""

    channel: str
    min_quantity: int
    statuses: list[str]
    limit: int

    def matches(self, item: CappedDeploymentRule) -> bool:
        if self.channel != "" and normalize(item.channel) != normalize(self.channel):
            return False
        if item.quantity < self.min_quantity:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[CappedDeploymentRule]) -> list[CappedDeploymentRule]:
        matched: list[CappedDeploymentRule] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_capped_deployment_rules(
    store: CappedDeploymentRuleStore,
    query: CappedDeploymentRuleQuery,
) -> list[CappedDeploymentRule]:
    return query.apply(store.list())


class CappedDeploymentRuleAdjuster(Protocol):
    """One step of the capped deployment rule calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: CappedDeploymentRule, value: float) -> float: ...


@dataclass
class MinimumCappedDeploymentRuleAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: CappedDeploymentRule, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class PercentCappedDeploymentRuleAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: CappedDeploymentRule, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class CappedDeploymentRuleEndsAtOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus ends at times {self.weight}"

    def adjust(self, item: CappedDeploymentRule, value: float) -> float:
        return value + float(item.ends_at) * self.weight


@dataclass
class FlaggedCappedDeploymentRuleAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: CappedDeploymentRule, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class CappedDeploymentRuleEngine:
    """Runs the capped deployment rule steps in order and keeps a trace of each."""

    steps: list[CappedDeploymentRuleAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def price(self, item: CappedDeploymentRule) -> float:
        current = item.net_volume()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[CappedDeploymentRule]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.price(item)
        return results


def default_capped_deployment_rule_engine(flags: Registry) -> CappedDeploymentRuleEngine:
    return CappedDeploymentRuleEngine(
        steps=[MinimumCappedDeploymentRuleAdjuster(minimum=40.0), PercentCappedDeploymentRuleAdjuster(percent=15.8), CappedDeploymentRuleEndsAtOffsetAdjuster(weight=1.4), FlaggedCappedDeploymentRuleAdjuster(flags=flags, flag="capped-deployment-rule-strict", percent=-1.3)],
        trace=[],
        floor=3.2,
        ceiling=77818.3,
    )


@dataclass
class CappedDeploymentRuleView:
    """How screens and exports show a capped deployment rule."""

    code_text: str
    title: str
    channel: str
    source: str
    quantity: str
    amount: str
    sample_rate_text: str
    schema_version: str
    threshold: str
    ends_at: str
    status_label: str


def to_capped_deployment_rule_view(item: CappedDeploymentRule) -> CappedDeploymentRuleView:
    return CappedDeploymentRuleView(
        code_text=truncate(item.code, 120),
        title=item.title,
        channel=item.channel,
        source=truncate(item.source, 80),
        quantity=str(item.quantity),
        amount=format(item.amount, ".2f"),
        sample_rate_text=format(item.sample_rate, ".2f"),
        schema_version=str(item.schema_version),
        threshold=format(item.threshold, ".2f"),
        ends_at=str(item.ends_at),
        status_label=f"{item.status}".upper(),
    )


def to_capped_deployment_rule_views(items: list[CappedDeploymentRule]) -> list[CappedDeploymentRuleView]:
    views: list[CappedDeploymentRuleView] = []
    for item in items:
        views.append(to_capped_deployment_rule_view(item))
    return views


def sum_capped_deployment_rule_view(view: CappedDeploymentRuleView) -> float:
    parsed_quantity = int(view.quantity)
    parsed_amount = float(view.amount)
    parsed_sample_rate = float(view.sample_rate_text)
    return float(parsed_quantity) + parsed_amount + parsed_sample_rate


def normalize_capped_deployment_rule_code(code: str) -> str:
    """Puts a capped deployment rule code in its canonical CDR- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("CDR-"):
        return clean
    return f"CDR-{clean.replace(' ', '-')}"


def capped_deployment_rule_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 3600:
        return 0
    return span // 3600

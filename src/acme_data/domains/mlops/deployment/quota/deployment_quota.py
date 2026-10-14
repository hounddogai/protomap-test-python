"""Deployment quotas: the record, its validation rules, stores, calculation, views, reports, workflow, and policies.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take, unique_strings
from acme_data.kit.numbers import clamp_float, percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class DeploymentQuotaStatus(StrEnum):
    """Where a deployment quota is in its life cycle."""

    REQUESTED = "requested"
    GRANTED = "granted"
    REVOKED = "revoked"
    EXPIRED = "expired"


@dataclass
class DeploymentQuota:
    """A deployment quota as the deployment team keeps it."""

    code: str
    name: str
    quantity: int
    title: str
    updated_at: int
    status: DeploymentQuotaStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case DeploymentQuotaStatus.EXPIRED:
                return True
        return False

    def can_move_to(self, next_: DeploymentQuotaStatus) -> bool:
        match self.status:
            case DeploymentQuotaStatus.REQUESTED:
                match next_:
                    case DeploymentQuotaStatus.REVOKED:
                        return True
                return False
            case DeploymentQuotaStatus.GRANTED:
                return next_ == DeploymentQuotaStatus.REVOKED or next_ == DeploymentQuotaStatus.EXPIRED
            case DeploymentQuotaStatus.REVOKED:
                match next_:
                    case DeploymentQuotaStatus.EXPIRED:
                        return True
                return False
        return False

    def move_to(self, next_: DeploymentQuotaStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"deployment quota {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.updated_at = int(time.time())

    def label(self) -> str:
        return f"{self.code} / {self.name}"

    def projected_volume(self) -> float:
        return round(float(self.quantity) * float(self.updated_at), 2)

    def copy(self) -> DeploymentQuota:
        return DeploymentQuota(
            code=self.code,
            name=self.name,
            quantity=self.quantity,
            title=self.title,
            updated_at=self.updated_at,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.name)


def new_deployment_quota(code: str, name: str) -> DeploymentQuota:
    """Starts a deployment quota in status requested."""
    return DeploymentQuota(
        code=code,
        name=name,
        quantity=0,
        title="",
        updated_at=0,
        status=DeploymentQuotaStatus.REQUESTED,
    )


class DeploymentQuotaRule(Protocol):
    """A rule a deployment quota must pass. Check returns its problems, or none."""

    def check(self, item: DeploymentQuota) -> list[str]: ...


@dataclass
class DeploymentQuotaAllowedCodeRule:
    allowed: list[str]

    def check(self, item: DeploymentQuota) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.code) in self.allowed:
            return [f"code {item.code} is too long"]
        return []


@dataclass
class DeploymentQuotaCodePrefixRule:
    prefix: str

    def check(self, item: DeploymentQuota) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class DeploymentQuotaRequiredCodeRule:
    message: str

    def check(self, item: DeploymentQuota) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class DeploymentQuotaTitleLengthRule:
    max_length: int

    def check(self, item: DeploymentQuota) -> list[str]:
        size = len(item.title)
        if size > self.max_length:
            return [f"title is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class DeploymentQuotaValidator:
    """Runs every rule of a deployment quota."""

    rules: list[DeploymentQuotaRule]

    def validate(self, item: DeploymentQuota) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: DeploymentQuota) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[DeploymentQuota]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_deployment_quota_validator() -> DeploymentQuotaValidator:
    return DeploymentQuotaValidator(
        rules=[DeploymentQuotaAllowedCodeRule(allowed=["tiered", "regional"]), DeploymentQuotaCodePrefixRule(prefix="Q"), DeploymentQuotaRequiredCodeRule(message="deployment quota needs a value"), DeploymentQuotaTitleLengthRule(max_length=3600)],
    )


class DeploymentQuotaStore(Protocol):
    """Keeps deployment quotas by code."""

    def find(self, code: str) -> DeploymentQuota | None: ...

    def save(self, item: DeploymentQuota) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[DeploymentQuota]: ...


@dataclass
class MemoryDeploymentQuotaStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, DeploymentQuota]
    order: list[str]

    def find(self, code: str) -> DeploymentQuota | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: DeploymentQuota) -> None:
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

    def list(self) -> list[DeploymentQuota]:
        out: list[DeploymentQuota] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_deployment_quota_store() -> DeploymentQuotaStore:
    return MemoryDeploymentQuotaStore(items={}, order=[])


@dataclass
class CachedDeploymentQuotaStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryDeploymentQuotaStore
    entries: dict[str, DeploymentQuota]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> DeploymentQuota | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> DeploymentQuota | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: DeploymentQuota) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[DeploymentQuota]:
        return self.inner.list()


def new_cached_deployment_quota_store(
    inner: MemoryDeploymentQuotaStore,
    ttl: int,
    clock: Clock,
) -> DeploymentQuotaStore:
    return CachedDeploymentQuotaStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class DeploymentQuotaQuery:
    """Selects deployment quotas. Empty fields match all."""

    name: str
    min_updated_at: int
    statuses: list[str]
    limit: int

    def matches(self, item: DeploymentQuota) -> bool:
        if self.name != "" and normalize(item.name) != normalize(self.name):
            return False
        if item.updated_at < self.min_updated_at:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[DeploymentQuota]) -> list[DeploymentQuota]:
        matched: list[DeploymentQuota] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_deployment_quotas(store: DeploymentQuotaStore, query: DeploymentQuotaQuery) -> list[DeploymentQuota]:
    return query.apply(store.list())


class DeploymentQuotaModifier(Protocol):
    """One step of the deployment quota calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: DeploymentQuota, value: float) -> float: ...


@dataclass
class TieredDeploymentQuotaAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: DeploymentQuota, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class RoundingDeploymentQuotaAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: DeploymentQuota, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class DeploymentQuotaQuantityOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus quantity times {self.weight}"

    def adjust(self, item: DeploymentQuota, value: float) -> float:
        return value + float(item.quantity) * self.weight


@dataclass
class PercentDeploymentQuotaAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: DeploymentQuota, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class CapDeploymentQuotaAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: DeploymentQuota, value: float) -> float:
        return min(value, self.cap)


@dataclass
class DeploymentQuotaEngine:
    """Runs the deployment quota steps in order and keeps a trace of each."""

    steps: list[DeploymentQuotaModifier]
    trace: list[str]
    floor: float
    ceiling: float

    def run(self, item: DeploymentQuota) -> float:
        current = item.projected_volume()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[DeploymentQuota]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.run(item)
        return results


def default_deployment_quota_engine() -> DeploymentQuotaEngine:
    return DeploymentQuotaEngine(
        steps=[TieredDeploymentQuotaAdjuster(bounds=[1625.0, 2831.0, 3997.0, 9654.0], rates=[0.93, 0.84, 1.12, 0.98]), RoundingDeploymentQuotaAdjuster(step=1.0), DeploymentQuotaQuantityOffsetAdjuster(weight=1.27), PercentDeploymentQuotaAdjuster(percent=18.6), CapDeploymentQuotaAdjuster(cap=11637.0)],
        trace=[],
        floor=1.3,
        ceiling=32952.7,
    )


@dataclass
class DeploymentQuotaView:
    """How screens and exports show a deployment quota."""

    code: str
    name: str
    quantity_text: str
    title: str
    updated_at_text: str
    status_label: str


def to_deployment_quota_view(item: DeploymentQuota) -> DeploymentQuotaView:
    return DeploymentQuotaView(
        code=item.code,
        name=item.name,
        quantity_text=str(item.quantity),
        title=truncate(item.title, 64),
        updated_at_text=str(item.updated_at),
        status_label=f"{item.status}".upper(),
    )


def to_deployment_quota_views(items: list[DeploymentQuota]) -> list[DeploymentQuotaView]:
    views: list[DeploymentQuotaView] = []
    for item in items:
        views.append(to_deployment_quota_view(item))
    return views


def sum_deployment_quota_view(view: DeploymentQuotaView) -> float:
    parsed_quantity = int(view.quantity_text)
    parsed_updated_at = int(view.updated_at_text)
    return float(parsed_quantity) + float(parsed_updated_at)


@dataclass
class DeploymentQuotaReport:
    """Totals of deployment quotas by name."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["name", "count", "total", "share"])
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


def build_deployment_quota_report(title: str, items: list[DeploymentQuota], clock: Clock) -> DeploymentQuotaReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        # Closed records count too.
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.projected_volume()
        counts[key] = counts.get(key, 0) + 1
    return DeploymentQuotaReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class DeploymentQuotaService:
    """Moves deployment quotas through their life cycle and keeps a journal of what it did."""

    store: DeploymentQuotaStore
    validator: DeploymentQuotaValidator
    clock: Clock
    journal: list[str]
    engine: DeploymentQuotaEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def submit(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"deployment quota {code} not found")
        self.validator.require_valid(item)
        item.move_to(DeploymentQuotaStatus.GRANTED)
        self.store.save(item)
        self._note(f"{code} is granted")

    def finish(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"deployment quota {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(DeploymentQuotaStatus.EXPIRED)
        self.store.save(item)
        self._note(f"{code} is expired: {reason}")

    def estimate(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"deployment quota {code} not found")
        result = self.engine.run(item)
        self._note(f"{code} evaluated at {result}")
        return result

    def review_stale(self, cutoff: int) -> int:
        changed = 0
        for item in self.store.list():
            if item.is_terminal():
                continue
            if item.updated_at > cutoff:
                continue
            problems = self.validator.validate(item)
            if len(problems) == 0:
                continue
            self._note(f"{item.code} needs attention: {', '.join(problems)}")
            changed += 1
        return changed


def new_deployment_quota_service(store: DeploymentQuotaStore, clock: Clock) -> DeploymentQuotaService:
    return DeploymentQuotaService(
        store=store,
        validator=default_deployment_quota_validator(),
        clock=clock,
        journal=[],
        engine=default_deployment_quota_engine(),
    )


def deployment_quota_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 68618.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 68618.0:
            break
        spent += amount
        accepted += 1
    return accepted


def merge_deployment_quota_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def normalize_deployment_quota_code(code: str) -> str:
    """Puts a deployment quota code in its canonical DQ- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("DQ-"):
        return clean
    return f"DQ-{clean.replace(' ', '-')}"

"""Adaptive rollback estimates: the record, its validation rules, stores, views, reports, workflow, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take
from acme_data.kit.numbers import clamp, percent
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class AdaptiveRollbackEstimateStatus(StrEnum):
    """Where a adaptive rollback estimate is in its life cycle."""

    REQUESTED = "requested"
    GRANTED = "granted"
    REVOKED = "revoked"
    EXPIRED = "expired"


@dataclass
class AdaptiveRollbackEstimate:
    """The record of a adaptive rollback estimate and its current status."""

    code: str
    name: str
    maximum: float
    model_id: str
    limit: int
    status: AdaptiveRollbackEstimateStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case AdaptiveRollbackEstimateStatus.EXPIRED:
                return True
        return False

    def can_move_to(self, next_: AdaptiveRollbackEstimateStatus) -> bool:
        match self.status:
            case AdaptiveRollbackEstimateStatus.REQUESTED:
                return next_ == AdaptiveRollbackEstimateStatus.GRANTED
            case AdaptiveRollbackEstimateStatus.GRANTED:
                match next_:
                    case AdaptiveRollbackEstimateStatus.REVOKED | AdaptiveRollbackEstimateStatus.EXPIRED:
                        return True
                return False
            case AdaptiveRollbackEstimateStatus.REVOKED:
                return next_ == AdaptiveRollbackEstimateStatus.EXPIRED
        return False

    def move_to(self, next_: AdaptiveRollbackEstimateStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"adaptive rollback estimate {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code} [{self.name}]"

    def projected_load(self) -> float:
        return round(float(self.limit) * self.maximum, 2)

    def copy(self) -> AdaptiveRollbackEstimate:
        return AdaptiveRollbackEstimate(
            code=self.code,
            name=self.name,
            maximum=self.maximum,
            model_id=self.model_id,
            limit=self.limit,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.name)


def new_adaptive_rollback_estimate(code: str, name: str) -> AdaptiveRollbackEstimate:
    """Starts a adaptive rollback estimate in status requested."""
    return AdaptiveRollbackEstimate(
        code=code,
        name=name,
        maximum=0.0,
        model_id="",
        limit=0,
        status=AdaptiveRollbackEstimateStatus.REQUESTED,
    )


class AdaptiveRollbackEstimateRule(Protocol):
    """A rule a adaptive rollback estimate must pass. Check returns its problems, or none."""

    def check(self, item: AdaptiveRollbackEstimate) -> list[str]: ...


@dataclass
class AdaptiveRollbackEstimateAllowedNameRule:
    allowed: list[str]

    def check(self, item: AdaptiveRollbackEstimate) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.name) in self.allowed:
            return [f"name {item.name} is inconsistent"]
        return []


@dataclass
class AdaptiveRollbackEstimateRequiredCodeRule:
    message: str

    def check(self, item: AdaptiveRollbackEstimate) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class AdaptiveRollbackEstimateNameLengthRule:
    max_length: int

    def check(self, item: AdaptiveRollbackEstimate) -> list[str]:
        size = len(item.name)
        if size > self.max_length:
            return [f"name is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class AdaptiveRollbackEstimateLimitRangeRule:
    min: int
    max: int

    def check(self, item: AdaptiveRollbackEstimate) -> list[str]:
        value = item.limit
        if value < self.min or value > self.max:
            return [f"limit {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class AdaptiveRollbackEstimateModelIdLengthRule:
    max_length: int

    def check(self, item: AdaptiveRollbackEstimate) -> list[str]:
        size = len(item.model_id)
        if size > self.max_length:
            return [f"model id is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class AdaptiveRollbackEstimateValidator:
    """Runs every rule of a adaptive rollback estimate."""

    rules: list[AdaptiveRollbackEstimateRule]

    def validate(self, item: AdaptiveRollbackEstimate) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: AdaptiveRollbackEstimate) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[AdaptiveRollbackEstimate]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_adaptive_rollback_estimate_validator() -> AdaptiveRollbackEstimateValidator:
    return AdaptiveRollbackEstimateValidator(
        rules=[AdaptiveRollbackEstimateAllowedNameRule(allowed=["manual", "capped", "legacy"]), AdaptiveRollbackEstimateRequiredCodeRule(message="adaptive rollback estimate needs an entry"), AdaptiveRollbackEstimateNameLengthRule(max_length=32), AdaptiveRollbackEstimateLimitRangeRule(min=32, max=86400), AdaptiveRollbackEstimateModelIdLengthRule(max_length=1000)],
    )


class AdaptiveRollbackEstimateStore(Protocol):
    """Keeps adaptive rollback estimates by code."""

    def find(self, code: str) -> AdaptiveRollbackEstimate | None: ...

    def save(self, item: AdaptiveRollbackEstimate) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[AdaptiveRollbackEstimate]: ...


@dataclass
class MemoryAdaptiveRollbackEstimateStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, AdaptiveRollbackEstimate]
    order: list[str]

    def find(self, code: str) -> AdaptiveRollbackEstimate | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: AdaptiveRollbackEstimate) -> None:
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

    def list(self) -> list[AdaptiveRollbackEstimate]:
        out: list[AdaptiveRollbackEstimate] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_adaptive_rollback_estimate_store() -> AdaptiveRollbackEstimateStore:
    return MemoryAdaptiveRollbackEstimateStore(items={}, order=[])


@dataclass
class CachedAdaptiveRollbackEstimateStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryAdaptiveRollbackEstimateStore
    entries: dict[str, AdaptiveRollbackEstimate]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> AdaptiveRollbackEstimate | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> AdaptiveRollbackEstimate | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: AdaptiveRollbackEstimate) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[AdaptiveRollbackEstimate]:
        return self.inner.list()


def new_cached_adaptive_rollback_estimate_store(
    inner: MemoryAdaptiveRollbackEstimateStore,
    ttl: int,
    clock: Clock,
) -> AdaptiveRollbackEstimateStore:
    return CachedAdaptiveRollbackEstimateStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class AdaptiveRollbackEstimateQuery:
    """Selects adaptive rollback estimates. Empty fields match all."""

    name: str
    min_limit: int
    statuses: list[str]
    limit: int

    def matches(self, item: AdaptiveRollbackEstimate) -> bool:
        if self.name != "" and normalize(item.name) != normalize(self.name):
            return False
        if item.limit < self.min_limit:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[AdaptiveRollbackEstimate]) -> list[AdaptiveRollbackEstimate]:
        matched: list[AdaptiveRollbackEstimate] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_adaptive_rollback_estimates(
    store: AdaptiveRollbackEstimateStore,
    query: AdaptiveRollbackEstimateQuery,
) -> list[AdaptiveRollbackEstimate]:
    return query.apply(store.list())


@dataclass
class AdaptiveRollbackEstimateView:
    """How screens and exports show a adaptive rollback estimate."""

    code_text: str
    name: str
    maximum_text: str
    model_id_text: str
    limit: str
    status_label: str


def to_adaptive_rollback_estimate_view(item: AdaptiveRollbackEstimate) -> AdaptiveRollbackEstimateView:
    return AdaptiveRollbackEstimateView(
        code_text=truncate(item.code, 80),
        name=item.name,
        maximum_text=format(item.maximum, ".2f"),
        model_id_text=item.model_id,
        limit=str(item.limit),
        status_label=f"{item.status}".upper(),
    )


def to_adaptive_rollback_estimate_views(
    items: list[AdaptiveRollbackEstimate],
) -> list[AdaptiveRollbackEstimateView]:
    views: list[AdaptiveRollbackEstimateView] = []
    for item in items:
        views.append(to_adaptive_rollback_estimate_view(item))
    return views


def sum_adaptive_rollback_estimate_view(view: AdaptiveRollbackEstimateView) -> float:
    parsed_maximum = float(view.maximum_text)
    parsed_limit = int(view.limit)
    return parsed_maximum + float(parsed_limit)


@dataclass
class AdaptiveRollbackEstimateReport:
    """Totals of adaptive rollback estimates by name."""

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


def build_adaptive_rollback_estimate_report(
    title: str,
    items: list[AdaptiveRollbackEstimate],
    clock: Clock,
) -> AdaptiveRollbackEstimateReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        # Closed records count too.
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.projected_load()
        counts[key] = counts.get(key, 0) + 1
    return AdaptiveRollbackEstimateReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class AdaptiveRollbackEstimateService:
    """Moves adaptive rollback estimates through their life cycle and keeps a journal of what it did."""

    store: AdaptiveRollbackEstimateStore
    validator: AdaptiveRollbackEstimateValidator
    clock: Clock
    journal: list[str]

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def start(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"adaptive rollback estimate {code} not found")
        self.validator.require_valid(item)
        item.move_to(AdaptiveRollbackEstimateStatus.GRANTED)
        self.store.save(item)
        self._note(f"{code} is granted")

    def finish(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"adaptive rollback estimate {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(AdaptiveRollbackEstimateStatus.EXPIRED)
        self.store.save(item)
        self._note(f"{code} is expired: {reason}")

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


def new_adaptive_rollback_estimate_service(
    store: AdaptiveRollbackEstimateStore,
    clock: Clock,
) -> AdaptiveRollbackEstimateService:
    return AdaptiveRollbackEstimateService(
        store=store,
        validator=default_adaptive_rollback_estimate_validator(),
        clock=clock,
        journal=[],
    )


def adaptive_rollback_estimate_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 99)) * 2.11
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def adaptive_rollback_estimate_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    # No grace period.
    return span // 86400


def adaptive_rollback_estimate_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 105.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 105.0:
            break
        spent += amount
        accepted += 1
    return accepted


def probe_adaptive_rollback_estimate() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("adaptive-rollback-estimate")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 5)
    except ValueError:
        return -1
    calls += used
    return calls

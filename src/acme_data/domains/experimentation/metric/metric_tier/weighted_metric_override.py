"""Weighted metric overrides: the record, its validation rules, stores, views, workflow, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.numbers import round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize, truncate


class WeightedMetricOverrideStatus(StrEnum):
    """Where a weighted metric override is in its life cycle."""

    PROPOSED = "proposed"
    APPROVED = "approved"
    REJECTED = "rejected"
    WITHDRAWN = "withdrawn"


@dataclass
class WeightedMetricOverride:
    """A weighted metric override as the metric team keeps it."""

    code: str
    name: str
    currency: str
    country: str
    schema_version: int
    status: WeightedMetricOverrideStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case WeightedMetricOverrideStatus.WITHDRAWN:
                return True
        return False

    def can_move_to(self, next_: WeightedMetricOverrideStatus) -> bool:
        match self.status:
            case WeightedMetricOverrideStatus.PROPOSED:
                match next_:
                    case WeightedMetricOverrideStatus.REJECTED:
                        return True
                return False
            case WeightedMetricOverrideStatus.APPROVED:
                return next_ == WeightedMetricOverrideStatus.REJECTED or next_ == WeightedMetricOverrideStatus.WITHDRAWN
            case WeightedMetricOverrideStatus.REJECTED:
                match next_:
                    case WeightedMetricOverrideStatus.WITHDRAWN:
                        return True
                return False
        return False

    def move_to(self, next_: WeightedMetricOverrideStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"weighted metric override {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.schema_version += 1

    def label(self) -> str:
        return f"{'weighted metric override'} {self.code}"

    def measured_value(self) -> float:
        return float(self.schema_version)

    def copy(self) -> WeightedMetricOverride:
        return WeightedMetricOverride(
            code=self.code,
            name=self.name,
            currency=self.currency,
            country=self.country,
            schema_version=self.schema_version,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.country)


def new_weighted_metric_override(code: str, name: str) -> WeightedMetricOverride:
    """Starts a weighted metric override in status proposed."""
    return WeightedMetricOverride(
        code=code,
        name=name,
        currency="",
        country="",
        schema_version=0,
        status=WeightedMetricOverrideStatus.PROPOSED,
    )


class WeightedMetricOverrideRule(Protocol):
    """A rule a weighted metric override must pass. Check returns its problems, or none."""

    def check(self, item: WeightedMetricOverride) -> list[str]: ...


@dataclass
class WeightedMetricOverrideRequiredCountryRule:
    message: str

    def check(self, item: WeightedMetricOverride) -> list[str]:
        if item.country.strip() == "":
            return [self.message]
        return []


@dataclass
class WeightedMetricOverrideRequiredCurrencyRule:
    message: str

    def check(self, item: WeightedMetricOverride) -> list[str]:
        if item.currency.strip() == "":
            return [self.message]
        return []


@dataclass
class WeightedMetricOverrideCodeLengthRule:
    max_length: int

    def check(self, item: WeightedMetricOverride) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class WeightedMetricOverrideAllowedCurrencyRule:
    allowed: list[str]

    def check(self, item: WeightedMetricOverride) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.currency) in self.allowed:
            return [f"currency {item.currency} is unknown"]
        return []


@dataclass
class WeightedMetricOverrideCodePrefixRule:
    prefix: str

    def check(self, item: WeightedMetricOverride) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class WeightedMetricOverrideValidator:
    """Runs every rule of a weighted metric override."""

    rules: list[WeightedMetricOverrideRule]

    def validate(self, item: WeightedMetricOverride) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: WeightedMetricOverride) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[WeightedMetricOverride]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_weighted_metric_override_validator() -> WeightedMetricOverrideValidator:
    return WeightedMetricOverrideValidator(
        rules=[WeightedMetricOverrideRequiredCountryRule(message="weighted metric override needs an entry"), WeightedMetricOverrideRequiredCurrencyRule(message="weighted metric override needs this field"), WeightedMetricOverrideCodeLengthRule(max_length=16), WeightedMetricOverrideAllowedCurrencyRule(allowed=["global"]), WeightedMetricOverrideCodePrefixRule(prefix="Q")],
    )


class WeightedMetricOverrideStore(Protocol):
    """Keeps weighted metric overrides by code."""

    def find(self, code: str) -> WeightedMetricOverride | None: ...

    def save(self, item: WeightedMetricOverride) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[WeightedMetricOverride]: ...


@dataclass
class MemoryWeightedMetricOverrideStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, WeightedMetricOverride]
    order: list[str]

    def find(self, code: str) -> WeightedMetricOverride | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: WeightedMetricOverride) -> None:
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

    def list(self) -> list[WeightedMetricOverride]:
        out: list[WeightedMetricOverride] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_weighted_metric_override_store() -> WeightedMetricOverrideStore:
    return MemoryWeightedMetricOverrideStore(items={}, order=[])


@dataclass
class CachedWeightedMetricOverrideStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryWeightedMetricOverrideStore
    entries: dict[str, WeightedMetricOverride]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> WeightedMetricOverride | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> WeightedMetricOverride | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: WeightedMetricOverride) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[WeightedMetricOverride]:
        return self.inner.list()


def new_cached_weighted_metric_override_store(
    inner: MemoryWeightedMetricOverrideStore,
    ttl: int,
    clock: Clock,
) -> WeightedMetricOverrideStore:
    return CachedWeightedMetricOverrideStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class WeightedMetricOverrideQuery:
    """Selects weighted metric overrides. Empty fields match all."""

    country: str
    min_schema_version: int
    statuses: list[str]
    limit: int

    def matches(self, item: WeightedMetricOverride) -> bool:
        if self.country != "" and normalize(item.country) != normalize(self.country):
            return False
        if item.schema_version < self.min_schema_version:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[WeightedMetricOverride]) -> list[WeightedMetricOverride]:
        matched: list[WeightedMetricOverride] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_weighted_metric_overrides(
    store: WeightedMetricOverrideStore,
    query: WeightedMetricOverrideQuery,
) -> list[WeightedMetricOverride]:
    return query.apply(store.list())


@dataclass
class WeightedMetricOverrideView:
    """How screens and exports show a weighted metric override."""

    code: str
    name: str
    currency: str
    country_text: str
    schema_version_text: str
    status_label: str


def to_weighted_metric_override_view(item: WeightedMetricOverride) -> WeightedMetricOverrideView:
    return WeightedMetricOverrideView(
        code=truncate(item.code, 40),
        name=item.name,
        currency=truncate(item.currency, 80),
        country_text=item.country,
        schema_version_text=str(item.schema_version),
        status_label=f"{item.status}".upper(),
    )


def to_weighted_metric_override_views(items: list[WeightedMetricOverride]) -> list[WeightedMetricOverrideView]:
    views: list[WeightedMetricOverrideView] = []
    for item in items:
        views.append(to_weighted_metric_override_view(item))
    return views


def sum_weighted_metric_override_view(view: WeightedMetricOverrideView) -> float:
    parsed_schema_version = int(view.schema_version_text)
    return float(parsed_schema_version)


@dataclass
class WeightedMetricOverrideManager:
    """Moves weighted metric overrides through their life cycle and keeps a journal of what it did."""

    store: WeightedMetricOverrideStore
    validator: WeightedMetricOverrideValidator
    clock: Clock
    journal: list[str]

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def start(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"weighted metric override {code} not found")
        self.validator.require_valid(item)
        item.move_to(WeightedMetricOverrideStatus.APPROVED)
        self.store.save(item)
        self._note(f"{code} is approved")

    def finish(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"weighted metric override {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(WeightedMetricOverrideStatus.WITHDRAWN)
        self.store.save(item)
        self._note(f"{code} is withdrawn: {reason}")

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


def new_weighted_metric_override_manager(
    store: WeightedMetricOverrideStore,
    clock: Clock,
) -> WeightedMetricOverrideManager:
    return WeightedMetricOverrideManager(
        store=store,
        validator=default_weighted_metric_override_validator(),
        clock=clock,
        journal=[],
    )


def weighted_metric_override_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 79302.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 79302.0:
            break
        spent += amount
        accepted += 1
    return accepted


def probe_weighted_metric_override() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("weighted-metric-override")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 5)
    except ValueError:
        return -1
    calls += used
    return calls


def weighted_metric_override_bucket(value: float) -> str:
    lower = round_to(value - 12.5, 25.0)
    return f"{lower}-{lower + 25.0}"


def weighted_metric_override_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    # No grace period.
    return span // 86400

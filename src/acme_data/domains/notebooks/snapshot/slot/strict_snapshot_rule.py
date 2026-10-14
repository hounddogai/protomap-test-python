"""Strict snapshot rules: the record, its validation rules, stores, calculation, views, reports, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp_float, percent, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class StrictSnapshotRuleStatus(StrEnum):
    """Where a strict snapshot rule is in its life cycle."""

    REQUESTED = "requested"
    GRANTED = "granted"
    REVOKED = "revoked"
    EXPIRED = "expired"


@dataclass
class StrictSnapshotRule:
    """One strict snapshot rule, with what the planners need to act on it."""

    code: str
    name: str
    minimum: float
    external_ref: str
    currency: str
    expires_at: int
    status: StrictSnapshotRuleStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case StrictSnapshotRuleStatus.EXPIRED:
                return True
        return False

    def can_move_to(self, next_: StrictSnapshotRuleStatus) -> bool:
        match self.status:
            case StrictSnapshotRuleStatus.REQUESTED:
                return next_ == StrictSnapshotRuleStatus.GRANTED or next_ == StrictSnapshotRuleStatus.REVOKED
            case StrictSnapshotRuleStatus.GRANTED:
                return next_ == StrictSnapshotRuleStatus.REVOKED
            case StrictSnapshotRuleStatus.REVOKED:
                return next_ == StrictSnapshotRuleStatus.EXPIRED
        return False

    def move_to(self, next_: StrictSnapshotRuleStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"strict snapshot rule {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.expires_at = int(time.time())

    def label(self) -> str:
        return f"{self.code}: {self.name}"

    def projected_value(self) -> float:
        return round(float(self.expires_at) * self.minimum, 2)

    def copy(self) -> StrictSnapshotRule:
        return StrictSnapshotRule(
            code=self.code,
            name=self.name,
            minimum=self.minimum,
            external_ref=self.external_ref,
            currency=self.currency,
            expires_at=self.expires_at,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.name)


def new_strict_snapshot_rule(code: str, name: str) -> StrictSnapshotRule:
    """Starts a strict snapshot rule in status requested."""
    return StrictSnapshotRule(
        code=code,
        name=name,
        minimum=0.0,
        external_ref="",
        currency="",
        expires_at=0,
        status=StrictSnapshotRuleStatus.REQUESTED,
    )


class StrictSnapshotRuleRule(Protocol):
    """A rule a strict snapshot rule must pass. Check returns its problems, or none."""

    def check(self, item: StrictSnapshotRule) -> list[str]: ...


@dataclass
class StrictSnapshotRuleNameLengthRule:
    max_length: int

    def check(self, item: StrictSnapshotRule) -> list[str]:
        size = len(item.name)
        if size > self.max_length:
            return [f"name is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class StrictSnapshotRuleCodePrefixRule:
    prefix: str

    def check(self, item: StrictSnapshotRule) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class StrictSnapshotRuleRequiredExternalRefRule:
    message: str

    def check(self, item: StrictSnapshotRule) -> list[str]:
        if item.external_ref.strip() == "":
            return [self.message]
        return []


@dataclass
class StrictSnapshotRuleRequiredCurrencyRule:
    message: str

    def check(self, item: StrictSnapshotRule) -> list[str]:
        if item.currency.strip() == "":
            return [self.message]
        return []


@dataclass
class StrictSnapshotRuleCodeLengthRule:
    max_length: int

    def check(self, item: StrictSnapshotRule) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class StrictSnapshotRuleValidator:
    """Runs every rule of a strict snapshot rule."""

    rules: list[StrictSnapshotRuleRule]

    def validate(self, item: StrictSnapshotRule) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: StrictSnapshotRule) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[StrictSnapshotRule]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_strict_snapshot_rule_validator() -> StrictSnapshotRuleValidator:
    return StrictSnapshotRuleValidator(
        rules=[StrictSnapshotRuleNameLengthRule(max_length=86400), StrictSnapshotRuleCodePrefixRule(prefix="REF"), StrictSnapshotRuleRequiredExternalRefRule(message="strict snapshot rule needs an entry"), StrictSnapshotRuleRequiredCurrencyRule(message="strict snapshot rule needs an entry"), StrictSnapshotRuleCodeLengthRule(max_length=32)],
    )


class StrictSnapshotRuleStore(Protocol):
    """Keeps strict snapshot rules by code."""

    def find(self, code: str) -> StrictSnapshotRule | None: ...

    def save(self, item: StrictSnapshotRule) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[StrictSnapshotRule]: ...


@dataclass
class MemoryStrictSnapshotRuleStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, StrictSnapshotRule]
    order: list[str]

    def find(self, code: str) -> StrictSnapshotRule | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: StrictSnapshotRule) -> None:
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

    def list(self) -> list[StrictSnapshotRule]:
        out: list[StrictSnapshotRule] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_strict_snapshot_rule_store() -> StrictSnapshotRuleStore:
    return MemoryStrictSnapshotRuleStore(items={}, order=[])


@dataclass
class CachedStrictSnapshotRuleStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryStrictSnapshotRuleStore
    entries: dict[str, StrictSnapshotRule]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> StrictSnapshotRule | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> StrictSnapshotRule | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: StrictSnapshotRule) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[StrictSnapshotRule]:
        return self.inner.list()


def new_cached_strict_snapshot_rule_store(
    inner: MemoryStrictSnapshotRuleStore,
    ttl: int,
    clock: Clock,
) -> StrictSnapshotRuleStore:
    return CachedStrictSnapshotRuleStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class StrictSnapshotRuleQuery:
    """Selects strict snapshot rules. Empty fields match all."""

    name: str
    min_expires_at: int
    statuses: list[str]
    limit: int

    def matches(self, item: StrictSnapshotRule) -> bool:
        if self.name != "" and normalize(item.name) != normalize(self.name):
            return False
        if item.expires_at < self.min_expires_at:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[StrictSnapshotRule]) -> list[StrictSnapshotRule]:
        matched: list[StrictSnapshotRule] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_strict_snapshot_rules(
    store: StrictSnapshotRuleStore,
    query: StrictSnapshotRuleQuery,
) -> list[StrictSnapshotRule]:
    return query.apply(store.list())


class StrictSnapshotRuleModifier(Protocol):
    """One step of the strict snapshot rule calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: StrictSnapshotRule, value: float) -> float: ...


@dataclass
class RoundingStrictSnapshotRuleAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: StrictSnapshotRule, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class TieredStrictSnapshotRuleAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: StrictSnapshotRule, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class FlaggedStrictSnapshotRuleAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: StrictSnapshotRule, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class PercentStrictSnapshotRuleAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: StrictSnapshotRule, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class StrictSnapshotRuleExpiresAtOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus expires at times {self.weight}"

    def adjust(self, item: StrictSnapshotRule, value: float) -> float:
        return value + float(item.expires_at) * self.weight


@dataclass
class StrictSnapshotRuleEngine:
    """Runs the strict snapshot rule steps in order and keeps a trace of each."""

    steps: list[StrictSnapshotRuleModifier]
    trace: list[str]
    floor: float
    ceiling: float

    def compute(self, item: StrictSnapshotRule) -> float:
        current = item.projected_value()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[StrictSnapshotRule]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.compute(item)
        return results


def default_strict_snapshot_rule_engine(flags: Registry) -> StrictSnapshotRuleEngine:
    return StrictSnapshotRuleEngine(
        steps=[RoundingStrictSnapshotRuleAdjuster(step=0.5), TieredStrictSnapshotRuleAdjuster(bounds=[1415.0, 1667.0, 7727.0], rates=[1.02, 0.91, 1.19]), FlaggedStrictSnapshotRuleAdjuster(flags=flags, flag="strict-snapshot-rule-batched", percent=6.0), PercentStrictSnapshotRuleAdjuster(percent=-1.6), StrictSnapshotRuleExpiresAtOffsetAdjuster(weight=1.81)],
        trace=[],
        floor=2.4,
        ceiling=46346.2,
    )


@dataclass
class StrictSnapshotRuleView:
    """How screens and exports show a strict snapshot rule."""

    code: str
    name: str
    minimum: str
    external_ref: str
    currency: str
    expires_at: str
    status_label: str


def to_strict_snapshot_rule_view(item: StrictSnapshotRule) -> StrictSnapshotRuleView:
    return StrictSnapshotRuleView(
        code=truncate(item.code, 80),
        name=item.name,
        minimum=format(item.minimum, ".2f"),
        external_ref=truncate(item.external_ref, 80),
        currency=item.currency,
        expires_at=str(item.expires_at),
        status_label=f"{item.status}".upper(),
    )


def to_strict_snapshot_rule_views(items: list[StrictSnapshotRule]) -> list[StrictSnapshotRuleView]:
    views: list[StrictSnapshotRuleView] = []
    for item in items:
        views.append(to_strict_snapshot_rule_view(item))
    return views


def sum_strict_snapshot_rule_view(view: StrictSnapshotRuleView) -> float:
    parsed_minimum = float(view.minimum)
    parsed_expires_at = int(view.expires_at)
    return parsed_minimum + float(parsed_expires_at)


@dataclass
class StrictSnapshotRuleReport:
    """Totals of strict snapshot rules by name."""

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


def build_strict_snapshot_rule_report(
    title: str,
    items: list[StrictSnapshotRule],
    clock: Clock,
) -> StrictSnapshotRuleReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        # Closed records count too.
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.projected_value()
        counts[key] = counts.get(key, 0) + 1
    return StrictSnapshotRuleReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def normalize_strict_snapshot_rule_code(code: str) -> str:
    """Puts a strict snapshot rule code in its canonical SSR- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("SSR-"):
        return clean
    return f"SSR-{clean.replace(' ', '-')}"


def probe_strict_snapshot_rule() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("strict-snapshot-rule")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 5)
    except ValueError:
        return -1
    calls += used
    return calls

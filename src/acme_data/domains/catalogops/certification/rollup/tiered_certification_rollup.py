"""Tiered certification rollups: the record, its validation rules, stores, calculation, views, workflow, policies, and
what it derives from other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.catalogops.steward.rule.steward_exception import StewardException
from acme_data.domains.catalogops.steward.rule.steward_rule import normalize_steward_rule_code
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take, unique_strings
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize


class TieredCertificationRollupStatus(StrEnum):
    """Where a tiered certification rollup is in its life cycle."""

    PROPOSED = "proposed"
    APPROVED = "approved"
    REJECTED = "rejected"
    WITHDRAWN = "withdrawn"


@dataclass
class TieredCertificationRollup:
    """A tiered certification rollup as the certification team keeps it."""

    code: str
    label: str
    cost: float
    margin: float
    column: str
    limit: int
    title: str
    bytes_scanned: int
    floor_value: float
    status: TieredCertificationRollupStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case TieredCertificationRollupStatus.WITHDRAWN:
                return True
        return False

    def can_move_to(self, next_: TieredCertificationRollupStatus) -> bool:
        match self.status:
            case TieredCertificationRollupStatus.PROPOSED:
                return next_ == TieredCertificationRollupStatus.APPROVED or next_ == TieredCertificationRollupStatus.REJECTED
            case TieredCertificationRollupStatus.APPROVED:
                return next_ == TieredCertificationRollupStatus.REJECTED
            case TieredCertificationRollupStatus.REJECTED:
                return next_ == TieredCertificationRollupStatus.WITHDRAWN
        return False

    def move_to(self, next_: TieredCertificationRollupStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"tiered certification rollup {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{self.code} / {self.label}"

    def adjusted_total(self) -> float:
        return round(self.margin - self.floor_value, 2)

    def copy(self) -> TieredCertificationRollup:
        return TieredCertificationRollup(
            code=self.code,
            label=self.label,
            cost=self.cost,
            margin=self.margin,
            column=self.column,
            limit=self.limit,
            title=self.title,
            bytes_scanned=self.bytes_scanned,
            floor_value=self.floor_value,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.label)


def new_tiered_certification_rollup(code: str, label: str) -> TieredCertificationRollup:
    """Starts a tiered certification rollup in status proposed."""
    return TieredCertificationRollup(
        code=code,
        label=label,
        cost=0.0,
        margin=0.0,
        column="",
        limit=0,
        title="",
        bytes_scanned=0,
        floor_value=0.0,
        status=TieredCertificationRollupStatus.PROPOSED,
    )


class TieredCertificationRollupRule(Protocol):
    """A rule a tiered certification rollup must pass. Check returns its problems, or none."""

    def check(self, item: TieredCertificationRollup) -> list[str]: ...


@dataclass
class TieredCertificationRollupRequiredColumnRule:
    message: str

    def check(self, item: TieredCertificationRollup) -> list[str]:
        if item.column.strip() == "":
            return [self.message]
        return []


@dataclass
class TieredCertificationRollupMarginRangeRule:
    min: float
    max: float

    def check(self, item: TieredCertificationRollup) -> list[str]:
        value = item.margin
        problems: list[str] = []
        if value < self.min:
            problems.append(f"margin {value} is below {self.min}")
        if value > self.max:
            problems.append(f"margin {value} is above {self.max}")
        return problems


@dataclass
class TieredCertificationRollupColumnLengthRule:
    max_length: int

    def check(self, item: TieredCertificationRollup) -> list[str]:
        size = len(item.column)
        if size > self.max_length:
            return [f"column is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class TieredCertificationRollupAllowedCodeRule:
    allowed: list[str]

    def check(self, item: TieredCertificationRollup) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.code) in self.allowed:
            return [f"code {item.code} is not allowed"]
        return []


@dataclass
class TieredCertificationRollupCodePrefixRule:
    prefix: str

    def check(self, item: TieredCertificationRollup) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class TieredCertificationRollupValidator:
    """Runs every rule of a tiered certification rollup."""

    rules: list[TieredCertificationRollupRule]

    def validate(self, item: TieredCertificationRollup) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: TieredCertificationRollup) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[TieredCertificationRollup]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_tiered_certification_rollup_validator() -> TieredCertificationRollupValidator:
    return TieredCertificationRollupValidator(
        rules=[TieredCertificationRollupRequiredColumnRule(message="tiered certification rollup needs an entry"), TieredCertificationRollupMarginRangeRule(min=5.5, max=2518.4), TieredCertificationRollupColumnLengthRule(max_length=120), TieredCertificationRollupAllowedCodeRule(allowed=[]), TieredCertificationRollupCodePrefixRule(prefix="OPS")],
    )


class TieredCertificationRollupStore(Protocol):
    """Keeps tiered certification rollups by code."""

    def find(self, code: str) -> TieredCertificationRollup | None: ...

    def save(self, item: TieredCertificationRollup) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[TieredCertificationRollup]: ...


@dataclass
class MemoryTieredCertificationRollupStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, TieredCertificationRollup]
    order: list[str]

    def find(self, code: str) -> TieredCertificationRollup | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: TieredCertificationRollup) -> None:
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

    def list(self) -> list[TieredCertificationRollup]:
        out: list[TieredCertificationRollup] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_tiered_certification_rollup_store() -> TieredCertificationRollupStore:
    return MemoryTieredCertificationRollupStore(items={}, order=[])


@dataclass
class CachedTieredCertificationRollupStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryTieredCertificationRollupStore
    entries: dict[str, TieredCertificationRollup]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> TieredCertificationRollup | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> TieredCertificationRollup | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: TieredCertificationRollup) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[TieredCertificationRollup]:
        return self.inner.list()


def new_cached_tiered_certification_rollup_store(
    inner: MemoryTieredCertificationRollupStore,
    ttl: int,
    clock: Clock,
) -> TieredCertificationRollupStore:
    return CachedTieredCertificationRollupStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class TieredCertificationRollupQuery:
    """Selects tiered certification rollups. Empty fields match all."""

    label: str
    min_limit: int
    statuses: list[str]
    limit: int

    def matches(self, item: TieredCertificationRollup) -> bool:
        if self.label != "" and normalize(item.label) != normalize(self.label):
            return False
        if item.limit < self.min_limit:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[TieredCertificationRollup]) -> list[TieredCertificationRollup]:
        matched: list[TieredCertificationRollup] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_tiered_certification_rollups(
    store: TieredCertificationRollupStore,
    query: TieredCertificationRollupQuery,
) -> list[TieredCertificationRollup]:
    return query.apply(store.list())


class TieredCertificationRollupAdjuster(Protocol):
    """One step of the tiered certification rollup calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: TieredCertificationRollup, value: float) -> float: ...


@dataclass
class RoundingTieredCertificationRollupAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: TieredCertificationRollup, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class TieredCertificationRollupFloorValueOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus floor value times {self.weight}"

    def adjust(self, item: TieredCertificationRollup, value: float) -> float:
        return value + item.floor_value * self.weight


@dataclass
class FlaggedTieredCertificationRollupAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: TieredCertificationRollup, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class MinimumTieredCertificationRollupAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: TieredCertificationRollup, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class TieredTieredCertificationRollupAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: TieredCertificationRollup, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class CapTieredCertificationRollupAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: TieredCertificationRollup, value: float) -> float:
        return min(value, self.cap)


@dataclass
class TieredCertificationRollupEngine:
    """Runs the tiered certification rollup steps in order and keeps a trace of each."""

    steps: list[TieredCertificationRollupAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def price(self, item: TieredCertificationRollup) -> float:
        current = item.adjusted_total()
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

    def evaluate_all(self, items: list[TieredCertificationRollup]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.price(item)
        return results


def default_tiered_certification_rollup_engine(flags: Registry) -> TieredCertificationRollupEngine:
    return TieredCertificationRollupEngine(
        steps=[RoundingTieredCertificationRollupAdjuster(step=0.25), TieredCertificationRollupFloorValueOffsetAdjuster(weight=1.63), FlaggedTieredCertificationRollupAdjuster(flags=flags, flag="tiered-certification-rollup-adaptive", percent=3.4), MinimumTieredCertificationRollupAdjuster(minimum=12.9), TieredTieredCertificationRollupAdjuster(bounds=[3986.0, 6599.0], rates=[0.83, 0.8]), CapTieredCertificationRollupAdjuster(cap=2489.0)],
        trace=[],
        floor=4.2,
        ceiling=86275.2,
    )


@dataclass
class TieredCertificationRollupView:
    """How screens and exports show a tiered certification rollup."""

    code: str
    label: str
    cost: str
    margin_text: str
    column: str
    limit: str
    title: str
    bytes_scanned: str
    floor_value: str
    status_label: str


def to_tiered_certification_rollup_view(item: TieredCertificationRollup) -> TieredCertificationRollupView:
    return TieredCertificationRollupView(
        code=item.code,
        label=item.label,
        cost=format(item.cost, ".2f"),
        margin_text=format(item.margin, ".2f"),
        column=item.column,
        limit=str(item.limit),
        title=item.title,
        bytes_scanned=str(item.bytes_scanned),
        floor_value=format(item.floor_value, ".2f"),
        status_label=f"{item.status}".upper(),
    )


def to_tiered_certification_rollup_views(
    items: list[TieredCertificationRollup],
) -> list[TieredCertificationRollupView]:
    views: list[TieredCertificationRollupView] = []
    for item in items:
        views.append(to_tiered_certification_rollup_view(item))
    return views


def sum_tiered_certification_rollup_view(view: TieredCertificationRollupView) -> float:
    parsed_cost = float(view.cost)
    parsed_margin = float(view.margin_text)
    parsed_limit = int(view.limit)
    return parsed_cost + parsed_margin + float(parsed_limit)


@dataclass
class TieredCertificationRollupWorkflow:
    """Moves tiered certification rollups through their life cycle and keeps a journal of what it did."""

    store: TieredCertificationRollupStore
    validator: TieredCertificationRollupValidator
    clock: Clock
    journal: list[str]
    engine: TieredCertificationRollupEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def start(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"tiered certification rollup {code} not found")
        self.validator.require_valid(item)
        item.move_to(TieredCertificationRollupStatus.APPROVED)
        self.store.save(item)
        self._note(f"{code} is approved")

    def settle(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"tiered certification rollup {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(TieredCertificationRollupStatus.WITHDRAWN)
        self.store.save(item)
        self._note(f"{code} is withdrawn: {reason}")

    def estimate(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"tiered certification rollup {code} not found")
        result = self.engine.price(item)
        self._note(f"{code} evaluated at {result}")
        return result

    def review_stale(self, cutoff: int) -> int:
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


def new_tiered_certification_rollup_workflow(
    store: TieredCertificationRollupStore,
    clock: Clock,
    flags: Registry,
) -> TieredCertificationRollupWorkflow:
    return TieredCertificationRollupWorkflow(
        store=store,
        validator=default_tiered_certification_rollup_validator(),
        clock=clock,
        journal=[],
        engine=default_tiered_certification_rollup_engine(flags),
    )


def merge_tiered_certification_rollup_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def probe_tiered_certification_rollup() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("tiered-certification-rollup")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 4)
    except ValueError:
        return -1
    calls += used
    return calls


def tiered_certification_rollup_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    # No grace period.
    return span // 60


def classify_tiered_certification_rollup(score: float) -> str:
    """Names the band a tiered certification rollup score falls in."""
    if score < 9.7:
        return "elevated"
    if score < 20.7:
        return "medium"
    if score < 50.7:
        return "critical"
    if score < 88.0:
        return "watch"
    return "ok"


def summarize_steward_exceptions_for_rollup(items: list[StewardException]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.measured_value()
    return totals


def derive_tiered_certification_rollups_from_exception(
    items: list[StewardException],
) -> list[TieredCertificationRollup]:
    out: list[TieredCertificationRollup] = []
    for item in items:
        derived = new_tiered_certification_rollup(item.code + "-copy", item.label())
        out.append(derived)
    return out


def balance_tiered_certification_rollup(item: TieredCertificationRollup) -> str:
    return normalize_steward_rule_code(item.code)

"""Primary quarantine overrides: the record, its validation rules, stores, calculation, views, reports, workflow,
policies, and what it derives from other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.quality.rule_set.claim.manual_rule_set_cycle import ManualRuleSetCycle
from acme_data.domains.quality.rule_set.claim.manual_rule_set_schedule import classify_manual_rule_set_schedule
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take
from acme_data.kit.numbers import percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class PrimaryQuarantineOverrideStatus(StrEnum):
    """Where a primary quarantine override is in its life cycle."""

    OPEN = "open"
    IN_REVIEW = "in_review"
    RESOLVED = "resolved"
    REOPENED = "reopened"
    ARCHIVED = "archived"


@dataclass
class PrimaryQuarantineOverride:
    """One primary quarantine override, with what the planners need to act on it."""

    code: str
    name: str
    watermark: int
    summary: str
    feature_name: str
    timezone: str
    status: PrimaryQuarantineOverrideStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case PrimaryQuarantineOverrideStatus.ARCHIVED:
                return True
        return False

    def can_move_to(self, next_: PrimaryQuarantineOverrideStatus) -> bool:
        match self.status:
            case PrimaryQuarantineOverrideStatus.OPEN:
                return next_ == PrimaryQuarantineOverrideStatus.IN_REVIEW
            case PrimaryQuarantineOverrideStatus.IN_REVIEW:
                return next_ == PrimaryQuarantineOverrideStatus.ARCHIVED
            case PrimaryQuarantineOverrideStatus.RESOLVED:
                match next_:
                    case PrimaryQuarantineOverrideStatus.REOPENED:
                        return True
                return False
            case PrimaryQuarantineOverrideStatus.REOPENED:
                match next_:
                    case PrimaryQuarantineOverrideStatus.ARCHIVED:
                        return True
                return False
        return False

    def move_to(self, next_: PrimaryQuarantineOverrideStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"primary quarantine override {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code}: {self.name}"

    def measured_value(self) -> float:
        return float(self.watermark)

    def copy(self) -> PrimaryQuarantineOverride:
        return PrimaryQuarantineOverride(
            code=self.code,
            name=self.name,
            watermark=self.watermark,
            summary=self.summary,
            feature_name=self.feature_name,
            timezone=self.timezone,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.name)


def new_primary_quarantine_override(code: str, name: str) -> PrimaryQuarantineOverride:
    """Starts a primary quarantine override in status open."""
    return PrimaryQuarantineOverride(
        code=code,
        name=name,
        watermark=0,
        summary="",
        feature_name="",
        timezone="",
        status=PrimaryQuarantineOverrideStatus.OPEN,
    )


class PrimaryQuarantineOverrideRule(Protocol):
    """A rule a primary quarantine override must pass. Check returns its problems, or none."""

    def check(self, item: PrimaryQuarantineOverride) -> list[str]: ...


@dataclass
class PrimaryQuarantineOverrideRequiredCodeRule:
    message: str

    def check(self, item: PrimaryQuarantineOverride) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class PrimaryQuarantineOverrideCodePrefixRule:
    prefix: str

    def check(self, item: PrimaryQuarantineOverride) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class PrimaryQuarantineOverrideFeatureNameLengthRule:
    max_length: int

    def check(self, item: PrimaryQuarantineOverride) -> list[str]:
        size = len(item.feature_name)
        if size > self.max_length:
            return [f"feature name is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class PrimaryQuarantineOverrideRequiredNameRule:
    message: str

    def check(self, item: PrimaryQuarantineOverride) -> list[str]:
        if item.name.strip() == "":
            return [self.message]
        return []


@dataclass
class PrimaryQuarantineOverrideValidator:
    """Runs every rule of a primary quarantine override."""

    rules: list[PrimaryQuarantineOverrideRule]

    def validate(self, item: PrimaryQuarantineOverride) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: PrimaryQuarantineOverride) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[PrimaryQuarantineOverride]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_primary_quarantine_override_validator() -> PrimaryQuarantineOverrideValidator:
    return PrimaryQuarantineOverrideValidator(
        rules=[PrimaryQuarantineOverrideRequiredCodeRule(message="primary quarantine override needs an entry"), PrimaryQuarantineOverrideCodePrefixRule(prefix="REF"), PrimaryQuarantineOverrideFeatureNameLengthRule(max_length=1000), PrimaryQuarantineOverrideRequiredNameRule(message="primary quarantine override needs this field")],
    )


class PrimaryQuarantineOverrideStore(Protocol):
    """Keeps primary quarantine overrides by code."""

    def find(self, code: str) -> PrimaryQuarantineOverride | None: ...

    def save(self, item: PrimaryQuarantineOverride) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[PrimaryQuarantineOverride]: ...


@dataclass
class MemoryPrimaryQuarantineOverrideStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, PrimaryQuarantineOverride]
    order: list[str]

    def find(self, code: str) -> PrimaryQuarantineOverride | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: PrimaryQuarantineOverride) -> None:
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

    def list(self) -> list[PrimaryQuarantineOverride]:
        out: list[PrimaryQuarantineOverride] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_primary_quarantine_override_store() -> PrimaryQuarantineOverrideStore:
    return MemoryPrimaryQuarantineOverrideStore(items={}, order=[])


@dataclass
class CachedPrimaryQuarantineOverrideStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryPrimaryQuarantineOverrideStore
    entries: dict[str, PrimaryQuarantineOverride]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> PrimaryQuarantineOverride | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> PrimaryQuarantineOverride | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: PrimaryQuarantineOverride) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[PrimaryQuarantineOverride]:
        return self.inner.list()


def new_cached_primary_quarantine_override_store(
    inner: MemoryPrimaryQuarantineOverrideStore,
    ttl: int,
    clock: Clock,
) -> PrimaryQuarantineOverrideStore:
    return CachedPrimaryQuarantineOverrideStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class PrimaryQuarantineOverrideQuery:
    """Selects primary quarantine overrides. Empty fields match all."""

    name: str
    min_watermark: int
    statuses: list[str]
    limit: int

    def matches(self, item: PrimaryQuarantineOverride) -> bool:
        if self.name != "" and normalize(item.name) != normalize(self.name):
            return False
        if item.watermark < self.min_watermark:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[PrimaryQuarantineOverride]) -> list[PrimaryQuarantineOverride]:
        matched: list[PrimaryQuarantineOverride] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_primary_quarantine_overrides(
    store: PrimaryQuarantineOverrideStore,
    query: PrimaryQuarantineOverrideQuery,
) -> list[PrimaryQuarantineOverride]:
    return query.apply(store.list())


class PrimaryQuarantineOverrideFactor(Protocol):
    """One step of the primary quarantine override calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: PrimaryQuarantineOverride, value: float) -> float: ...


@dataclass
class NamePrimaryQuarantineOverrideAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by name"

    def adjust(self, item: PrimaryQuarantineOverride, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class RoundingPrimaryQuarantineOverrideAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: PrimaryQuarantineOverride, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class TieredPrimaryQuarantineOverrideAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: PrimaryQuarantineOverride, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class PrimaryQuarantineOverrideEngine:
    """Runs the primary quarantine override steps in order and keeps a trace of each."""

    steps: list[PrimaryQuarantineOverrideFactor]
    trace: list[str]
    floor: float
    ceiling: float

    def price(self, item: PrimaryQuarantineOverride) -> float:
        current = item.measured_value()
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

    def evaluate_all(self, items: list[PrimaryQuarantineOverride]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.price(item)
        return results


def default_primary_quarantine_override_engine() -> PrimaryQuarantineOverrideEngine:
    return PrimaryQuarantineOverrideEngine(
        steps=[NamePrimaryQuarantineOverrideAdjuster(factors={"online": 1.37, "retail": 1.25}), RoundingPrimaryQuarantineOverrideAdjuster(step=0.25), TieredPrimaryQuarantineOverrideAdjuster(bounds=[2211.0, 5035.0, 6516.0, 7373.0], rates=[0.89, 1.03, 1.19, 1.15])],
        trace=[],
        floor=2.4,
        ceiling=97594.4,
    )


@dataclass
class PrimaryQuarantineOverrideView:
    """How screens and exports show a primary quarantine override."""

    code_text: str
    name: str
    watermark_text: str
    summary: str
    feature_name_text: str
    timezone: str
    status_label: str


def to_primary_quarantine_override_view(item: PrimaryQuarantineOverride) -> PrimaryQuarantineOverrideView:
    return PrimaryQuarantineOverrideView(
        code_text=item.code,
        name=truncate(item.name, 40),
        watermark_text=str(item.watermark),
        summary=item.summary,
        feature_name_text=item.feature_name,
        timezone=truncate(item.timezone, 64),
        status_label=f"{item.status}".upper(),
    )


def to_primary_quarantine_override_views(
    items: list[PrimaryQuarantineOverride],
) -> list[PrimaryQuarantineOverrideView]:
    views: list[PrimaryQuarantineOverrideView] = []
    for item in items:
        views.append(to_primary_quarantine_override_view(item))
    return views


def sum_primary_quarantine_override_view(view: PrimaryQuarantineOverrideView) -> float:
    parsed_watermark = int(view.watermark_text)
    return float(parsed_watermark)


@dataclass
class PrimaryQuarantineOverrideReport:
    """Totals of primary quarantine overrides by name."""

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


def build_primary_quarantine_override_report(
    title: str,
    items: list[PrimaryQuarantineOverride],
    clock: Clock,
) -> PrimaryQuarantineOverrideReport:
    groups: dict[str, list[PrimaryQuarantineOverride]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[PrimaryQuarantineOverride] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.measured_value()), 2)
        counts[key] = len(members)
    return PrimaryQuarantineOverrideReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class PrimaryQuarantineOverrideManager:
    """Moves primary quarantine overrides through their life cycle and keeps a journal of what it did."""

    store: PrimaryQuarantineOverrideStore
    validator: PrimaryQuarantineOverrideValidator
    clock: Clock
    journal: list[str]
    engine: PrimaryQuarantineOverrideEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def start(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"primary quarantine override {code} not found")
        self.validator.require_valid(item)
        item.move_to(PrimaryQuarantineOverrideStatus.IN_REVIEW)
        self.store.save(item)
        self._note(f"{code} is in review")

    def settle(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"primary quarantine override {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(PrimaryQuarantineOverrideStatus.ARCHIVED)
        self.store.save(item)
        self._note(f"{code} is archived: {reason}")

    def estimate(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"primary quarantine override {code} not found")
        result = self.engine.price(item)
        self._note(f"{code} evaluated at {result}")
        return result

    def scan(self, cutoff: int) -> int:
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


def new_primary_quarantine_override_manager(
    store: PrimaryQuarantineOverrideStore,
    clock: Clock,
) -> PrimaryQuarantineOverrideManager:
    return PrimaryQuarantineOverrideManager(
        store=store,
        validator=default_primary_quarantine_override_validator(),
        clock=clock,
        journal=[],
        engine=default_primary_quarantine_override_engine(),
    )


def classify_primary_quarantine_override(score: float) -> str:
    """Names the band a primary quarantine override score falls in."""
    if score < 23.6:
        return "low"
    if score < 66.8:
        return "high"
    if score < 73.6:
        return "minimal"
    if score < 82.2:
        return "elevated"
    return "watch"


def primary_quarantine_override_bucket(value: float) -> str:
    lower = round_to(value - 25.0, 50.0)
    return f"{lower}-{lower + 50.0}"


def summarize_manual_rule_set_cycles_for_override(items: list[ManualRuleSetCycle]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.net_value()
    return totals


def derive_primary_quarantine_overrides_from_cycle(
    items: list[ManualRuleSetCycle],
) -> list[PrimaryQuarantineOverride]:
    out: list[PrimaryQuarantineOverride] = []
    for item in items:
        derived = new_primary_quarantine_override(item.code + "-plan", item.display_label())
        out.append(derived)
    return out


def settle_primary_quarantine_override(item: PrimaryQuarantineOverride) -> str:
    return classify_manual_rule_set_schedule(item.measured_value())

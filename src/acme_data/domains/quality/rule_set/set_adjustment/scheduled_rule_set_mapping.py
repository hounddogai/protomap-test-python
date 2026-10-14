"""Scheduled rule set mappings: the record, its validation rules, stores, calculation, views, reports, workflow, and
policies.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take, unique_strings
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import percent, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class ScheduledRuleSetMappingStatus(StrEnum):
    """Where a scheduled rule set mapping is in its life cycle."""

    CREATED = "created"
    VALIDATED = "validated"
    PUBLISHED = "published"
    RETIRED = "retired"


@dataclass
class ScheduledRuleSetMapping:
    """A scheduled rule set mapping. Its code is unique within a tenant."""

    code: str
    title: str
    window_days: int
    margin: float
    label: str
    timezone: str
    archived: bool
    retries: int
    status: ScheduledRuleSetMappingStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ScheduledRuleSetMappingStatus.RETIRED:
                return True
        return False

    def can_move_to(self, next_: ScheduledRuleSetMappingStatus) -> bool:
        match self.status:
            case ScheduledRuleSetMappingStatus.CREATED:
                return next_ == ScheduledRuleSetMappingStatus.PUBLISHED
            case ScheduledRuleSetMappingStatus.VALIDATED:
                return next_ == ScheduledRuleSetMappingStatus.PUBLISHED or next_ == ScheduledRuleSetMappingStatus.RETIRED
            case ScheduledRuleSetMappingStatus.PUBLISHED:
                match next_:
                    case ScheduledRuleSetMappingStatus.RETIRED:
                        return True
                return False
        return False

    def move_to(self, next_: ScheduledRuleSetMappingStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"scheduled rule set mapping {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{'scheduled rule set mapping'} {self.code}"

    def effective_value(self) -> float:
        return round(self.margin - float(self.retries), 2)

    def copy(self) -> ScheduledRuleSetMapping:
        return ScheduledRuleSetMapping(
            code=self.code,
            title=self.title,
            window_days=self.window_days,
            margin=self.margin,
            label=self.label,
            timezone=self.timezone,
            archived=self.archived,
            retries=self.retries,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.title)


def new_scheduled_rule_set_mapping(code: str, title: str) -> ScheduledRuleSetMapping:
    """Starts a scheduled rule set mapping in status created."""
    return ScheduledRuleSetMapping(
        code=code,
        title=title,
        window_days=0,
        margin=0.0,
        label="",
        timezone="",
        archived=False,
        retries=0,
        status=ScheduledRuleSetMappingStatus.CREATED,
    )


class ScheduledRuleSetMappingRule(Protocol):
    """A rule a scheduled rule set mapping must pass. Check returns its problems, or none."""

    def check(self, item: ScheduledRuleSetMapping) -> list[str]: ...


@dataclass
class ScheduledRuleSetMappingArchivedGuardRule:
    limit: int

    def check(self, item: ScheduledRuleSetMapping) -> list[str]:
        if item.archived and item.window_days > self.limit:
            return [f"window days {item.window_days} exceeds {self.limit} while archived"]
        return []


@dataclass
class ScheduledRuleSetMappingRequiredTimezoneRule:
    message: str

    def check(self, item: ScheduledRuleSetMapping) -> list[str]:
        if item.timezone.strip() == "":
            return [self.message]
        return []


@dataclass
class ScheduledRuleSetMappingLabelLengthRule:
    max_length: int

    def check(self, item: ScheduledRuleSetMapping) -> list[str]:
        size = len(item.label)
        if size > self.max_length:
            return [f"label is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ScheduledRuleSetMappingValidator:
    """Runs every rule of a scheduled rule set mapping."""

    rules: list[ScheduledRuleSetMappingRule]

    def validate(self, item: ScheduledRuleSetMapping) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: ScheduledRuleSetMapping) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[ScheduledRuleSetMapping]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_scheduled_rule_set_mapping_validator() -> ScheduledRuleSetMappingValidator:
    return ScheduledRuleSetMappingValidator(
        rules=[ScheduledRuleSetMappingArchivedGuardRule(limit=3600), ScheduledRuleSetMappingRequiredTimezoneRule(message="scheduled rule set mapping needs a value"), ScheduledRuleSetMappingLabelLengthRule(max_length=80)],
    )


class ScheduledRuleSetMappingStore(Protocol):
    """Keeps scheduled rule set mappings by code."""

    def find(self, code: str) -> ScheduledRuleSetMapping | None: ...

    def save(self, item: ScheduledRuleSetMapping) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[ScheduledRuleSetMapping]: ...


@dataclass
class MemoryScheduledRuleSetMappingStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, ScheduledRuleSetMapping]
    order: list[str]

    def find(self, code: str) -> ScheduledRuleSetMapping | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: ScheduledRuleSetMapping) -> None:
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

    def list(self) -> list[ScheduledRuleSetMapping]:
        out: list[ScheduledRuleSetMapping] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_scheduled_rule_set_mapping_store() -> ScheduledRuleSetMappingStore:
    return MemoryScheduledRuleSetMappingStore(items={}, order=[])


@dataclass
class CachedScheduledRuleSetMappingStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryScheduledRuleSetMappingStore
    entries: dict[str, ScheduledRuleSetMapping]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> ScheduledRuleSetMapping | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> ScheduledRuleSetMapping | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: ScheduledRuleSetMapping) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[ScheduledRuleSetMapping]:
        return self.inner.list()


def new_cached_scheduled_rule_set_mapping_store(
    inner: MemoryScheduledRuleSetMappingStore,
    ttl: int,
    clock: Clock,
) -> ScheduledRuleSetMappingStore:
    return CachedScheduledRuleSetMappingStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class ScheduledRuleSetMappingQuery:
    """Selects scheduled rule set mappings. Empty fields match all."""

    title: str
    min_margin: float
    statuses: list[str]
    limit: int

    def matches(self, item: ScheduledRuleSetMapping) -> bool:
        if self.title != "" and normalize(item.title) != normalize(self.title):
            return False
        if item.margin < self.min_margin:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[ScheduledRuleSetMapping]) -> list[ScheduledRuleSetMapping]:
        matched: list[ScheduledRuleSetMapping] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_scheduled_rule_set_mappings(
    store: ScheduledRuleSetMappingStore,
    query: ScheduledRuleSetMappingQuery,
) -> list[ScheduledRuleSetMapping]:
    return query.apply(store.list())


class ScheduledRuleSetMappingAdjuster(Protocol):
    """One step of the scheduled rule set mapping calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: ScheduledRuleSetMapping, value: float) -> float: ...


@dataclass
class TieredScheduledRuleSetMappingAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: ScheduledRuleSetMapping, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class TitleScheduledRuleSetMappingAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by title"

    def adjust(self, item: ScheduledRuleSetMapping, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class ScheduledRuleSetMappingRetriesOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus retries times {self.weight}"

    def adjust(self, item: ScheduledRuleSetMapping, value: float) -> float:
        return value + float(item.retries) * self.weight


@dataclass
class FlaggedScheduledRuleSetMappingAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: ScheduledRuleSetMapping, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class RoundingScheduledRuleSetMappingAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: ScheduledRuleSetMapping, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class ScheduledRuleSetMappingEngine:
    """Runs the scheduled rule set mapping steps in order and keeps a trace of each."""

    steps: list[ScheduledRuleSetMappingAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def run(self, item: ScheduledRuleSetMapping) -> float:
        current = item.effective_value()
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

    def evaluate_all(self, items: list[ScheduledRuleSetMapping]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.run(item)
        return results


def default_scheduled_rule_set_mapping_engine(flags: Registry) -> ScheduledRuleSetMappingEngine:
    return ScheduledRuleSetMappingEngine(
        steps=[TieredScheduledRuleSetMappingAdjuster(bounds=[4834.0, 9142.0, 9574.0], rates=[1.18, 0.81, 1.06]), TitleScheduledRuleSetMappingAdjuster(factors={"north": 1.07, "online": 1.35, "retail": 1.21}), ScheduledRuleSetMappingRetriesOffsetAdjuster(weight=1.77), FlaggedScheduledRuleSetMappingAdjuster(flags=flags, flag="scheduled-rule-set-mapping-tiered", percent=-0.3), RoundingScheduledRuleSetMappingAdjuster(step=0.05)],
        trace=[],
        floor=3.5,
        ceiling=79842.1,
    )


@dataclass
class ScheduledRuleSetMappingView:
    """How screens and exports show a scheduled rule set mapping."""

    code: str
    title: str
    window_days_text: str
    margin: str
    label: str
    timezone: str
    archived_text: str
    retries: str
    status_label: str


def to_scheduled_rule_set_mapping_view(item: ScheduledRuleSetMapping) -> ScheduledRuleSetMappingView:
    return ScheduledRuleSetMappingView(
        code=item.code,
        title=item.title,
        window_days_text=str(item.window_days),
        margin=format(item.margin, ".2f"),
        label=item.label,
        timezone=item.timezone,
        archived_text=f"{item.archived}",
        retries=str(item.retries),
        status_label=f"{item.status}".upper(),
    )


def to_scheduled_rule_set_mapping_views(items: list[ScheduledRuleSetMapping]) -> list[ScheduledRuleSetMappingView]:
    views: list[ScheduledRuleSetMappingView] = []
    for item in items:
        views.append(to_scheduled_rule_set_mapping_view(item))
    return views


def sum_scheduled_rule_set_mapping_view(view: ScheduledRuleSetMappingView) -> float:
    parsed_window_days = int(view.window_days_text)
    parsed_margin = float(view.margin)
    parsed_retries = int(view.retries)
    return float(parsed_window_days) + parsed_margin + float(parsed_retries)


@dataclass
class ScheduledRuleSetMappingReport:
    """Totals of scheduled rule set mappings by title."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["title", "count", "total", "share"])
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


def build_scheduled_rule_set_mapping_report(
    title: str,
    items: list[ScheduledRuleSetMapping],
    clock: Clock,
) -> ScheduledRuleSetMappingReport:
    groups: dict[str, list[ScheduledRuleSetMapping]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[ScheduledRuleSetMapping] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.effective_value()), 2)
        counts[key] = len(members)
    return ScheduledRuleSetMappingReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class ScheduledRuleSetMappingCoordinator:
    """Moves scheduled rule set mappings through their life cycle and keeps a journal of what it did."""

    store: ScheduledRuleSetMappingStore
    validator: ScheduledRuleSetMappingValidator
    clock: Clock
    journal: list[str]
    engine: ScheduledRuleSetMappingEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def start(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"scheduled rule set mapping {code} not found")
        self.validator.require_valid(item)
        item.move_to(ScheduledRuleSetMappingStatus.VALIDATED)
        self.store.save(item)
        self._note(f"{code} is validated")

    def close(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"scheduled rule set mapping {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(ScheduledRuleSetMappingStatus.RETIRED)
        self.store.save(item)
        self._note(f"{code} is retired: {reason}")

    def evaluate(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"scheduled rule set mapping {code} not found")
        result = self.engine.run(item)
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


def new_scheduled_rule_set_mapping_coordinator(
    store: ScheduledRuleSetMappingStore,
    clock: Clock,
    flags: Registry,
) -> ScheduledRuleSetMappingCoordinator:
    return ScheduledRuleSetMappingCoordinator(
        store=store,
        validator=default_scheduled_rule_set_mapping_validator(),
        clock=clock,
        journal=[],
        engine=default_scheduled_rule_set_mapping_engine(flags),
    )


def probe_scheduled_rule_set_mapping() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("scheduled-rule-set-mapping")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 2)
    except ValueError:
        return -1
    calls += used
    return calls


def normalize_scheduled_rule_set_mapping_code(code: str) -> str:
    """Puts a scheduled rule set mapping code in its canonical SRSM- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("SRSM-"):
        return clean
    return f"SRSM-{clean.replace(' ', '-')}"


def merge_scheduled_rule_set_mapping_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def scheduled_rule_set_mapping_bucket(value: float) -> str:
    lower = round_to(value - 50.0, 100.0)
    return f"{lower}-{lower + 100.0}"

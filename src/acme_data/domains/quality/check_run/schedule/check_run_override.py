"""Check run overrides: the record, its validation rules, stores, calculation, views, reports, workflow, policies, and
what it derives from other records.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.quality.rule_set.tier.rule_set_profile import RuleSetProfile
from acme_data.domains.quality.rule_set.tier.rule_set_segment import rule_set_segment_bucket
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take, unique_strings
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp, clamp_float, percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class CheckRunOverrideStatus(StrEnum):
    """Where a check run override is in its life cycle."""

    IDLE = "idle"
    WARMING = "warming"
    READY = "ready"
    DRAINING = "draining"
    STOPPED = "stopped"


@dataclass
class CheckRunOverride:
    """A check run override as the check run team keeps it."""

    code: str
    title: str
    bytes_scanned: int
    channel: str
    schema_version: int
    starts_at: int
    freshness_hours: int
    attempts: int
    name: str
    active: bool
    archived: bool
    status: CheckRunOverrideStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case CheckRunOverrideStatus.STOPPED:
                return True
        return False

    def can_move_to(self, next_: CheckRunOverrideStatus) -> bool:
        match self.status:
            case CheckRunOverrideStatus.IDLE:
                match next_:
                    case CheckRunOverrideStatus.WARMING:
                        return True
                return False
            case CheckRunOverrideStatus.WARMING:
                match next_:
                    case CheckRunOverrideStatus.DRAINING:
                        return True
                return False
            case CheckRunOverrideStatus.READY:
                match next_:
                    case CheckRunOverrideStatus.DRAINING | CheckRunOverrideStatus.STOPPED:
                        return True
                return False
            case CheckRunOverrideStatus.DRAINING:
                match next_:
                    case CheckRunOverrideStatus.STOPPED:
                        return True
                return False
        return False

    def move_to(self, next_: CheckRunOverrideStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"check run override {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.starts_at = int(time.time())
        self.schema_version += 1

    def label(self) -> str:
        return f"{self.code}: {self.title}"

    def net_volume(self) -> float:
        return round(float(self.schema_version) * float(self.bytes_scanned), 2)

    def copy(self) -> CheckRunOverride:
        return CheckRunOverride(
            code=self.code,
            title=self.title,
            bytes_scanned=self.bytes_scanned,
            channel=self.channel,
            schema_version=self.schema_version,
            starts_at=self.starts_at,
            freshness_hours=self.freshness_hours,
            attempts=self.attempts,
            name=self.name,
            active=self.active,
            archived=self.archived,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.channel)


def new_check_run_override(code: str, title: str) -> CheckRunOverride:
    """Starts a check run override in status idle."""
    return CheckRunOverride(
        code=code,
        title=title,
        bytes_scanned=0,
        channel="",
        schema_version=0,
        starts_at=0,
        freshness_hours=0,
        attempts=0,
        name="",
        active=False,
        archived=False,
        status=CheckRunOverrideStatus.IDLE,
    )


class CheckRunOverrideRule(Protocol):
    """A rule a check run override must pass. Check returns its problems, or none."""

    def check(self, item: CheckRunOverride) -> list[str]: ...


@dataclass
class CheckRunOverrideTitleLengthRule:
    max_length: int

    def check(self, item: CheckRunOverride) -> list[str]:
        size = len(item.title)
        if size > self.max_length:
            return [f"title is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class CheckRunOverrideSchemaVersionRangeRule:
    min: int
    max: int

    def check(self, item: CheckRunOverride) -> list[str]:
        value = item.schema_version
        if value < self.min or value > self.max:
            return [f"schema version {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class CheckRunOverrideRequiredChannelRule:
    message: str

    def check(self, item: CheckRunOverride) -> list[str]:
        if item.channel.strip() == "":
            return [self.message]
        return []


@dataclass
class CheckRunOverrideCodeLengthRule:
    max_length: int

    def check(self, item: CheckRunOverride) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class CheckRunOverrideChannelLengthRule:
    max_length: int

    def check(self, item: CheckRunOverride) -> list[str]:
        size = len(item.channel)
        if size > self.max_length:
            return [f"channel is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class CheckRunOverrideValidator:
    """Runs every rule of a check run override."""

    rules: list[CheckRunOverrideRule]

    def validate(self, item: CheckRunOverride) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: CheckRunOverride) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[CheckRunOverride]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_check_run_override_validator() -> CheckRunOverrideValidator:
    return CheckRunOverrideValidator(
        rules=[CheckRunOverrideTitleLengthRule(max_length=255), CheckRunOverrideSchemaVersionRangeRule(min=32, max=80), CheckRunOverrideRequiredChannelRule(message="check run override needs an entry"), CheckRunOverrideCodeLengthRule(max_length=64), CheckRunOverrideChannelLengthRule(max_length=86400)],
    )


class CheckRunOverrideStore(Protocol):
    """Keeps check run overrides by code."""

    def find(self, code: str) -> CheckRunOverride | None: ...

    def save(self, item: CheckRunOverride) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[CheckRunOverride]: ...


@dataclass
class MemoryCheckRunOverrideStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, CheckRunOverride]
    order: list[str]

    def find(self, code: str) -> CheckRunOverride | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: CheckRunOverride) -> None:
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

    def list(self) -> list[CheckRunOverride]:
        out: list[CheckRunOverride] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_check_run_override_store() -> CheckRunOverrideStore:
    return MemoryCheckRunOverrideStore(items={}, order=[])


@dataclass
class CachedCheckRunOverrideStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryCheckRunOverrideStore
    entries: dict[str, CheckRunOverride]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> CheckRunOverride | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> CheckRunOverride | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: CheckRunOverride) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[CheckRunOverride]:
        return self.inner.list()


def new_cached_check_run_override_store(
    inner: MemoryCheckRunOverrideStore,
    ttl: int,
    clock: Clock,
) -> CheckRunOverrideStore:
    return CachedCheckRunOverrideStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class CheckRunOverrideQuery:
    """Selects check run overrides. Empty fields match all."""

    channel: str
    min_bytes_scanned: int
    statuses: list[str]
    limit: int

    def matches(self, item: CheckRunOverride) -> bool:
        if self.channel != "" and normalize(item.channel) != normalize(self.channel):
            return False
        if item.bytes_scanned < self.min_bytes_scanned:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[CheckRunOverride]) -> list[CheckRunOverride]:
        matched: list[CheckRunOverride] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_check_run_overrides(store: CheckRunOverrideStore, query: CheckRunOverrideQuery) -> list[CheckRunOverride]:
    return query.apply(store.list())


class CheckRunOverrideModifier(Protocol):
    """One step of the check run override calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: CheckRunOverride, value: float) -> float: ...


@dataclass
class FlaggedCheckRunOverrideAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: CheckRunOverride, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class CheckRunOverrideSchemaVersionOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus schema version times {self.weight}"

    def adjust(self, item: CheckRunOverride, value: float) -> float:
        return value + float(item.schema_version) * self.weight


@dataclass
class ChannelCheckRunOverrideAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by channel"

    def adjust(self, item: CheckRunOverride, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class RoundingCheckRunOverrideAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: CheckRunOverride, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class CapCheckRunOverrideAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: CheckRunOverride, value: float) -> float:
        return min(value, self.cap)


@dataclass
class MinimumCheckRunOverrideAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: CheckRunOverride, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class CheckRunOverrideEngine:
    """Runs the check run override steps in order and keeps a trace of each."""

    steps: list[CheckRunOverrideModifier]
    trace: list[str]
    floor: float
    ceiling: float

    def price(self, item: CheckRunOverride) -> float:
        current = item.net_volume()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[CheckRunOverride]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.price(item)
        return results


def default_check_run_override_engine(flags: Registry) -> CheckRunOverrideEngine:
    return CheckRunOverrideEngine(
        steps=[FlaggedCheckRunOverrideAdjuster(flags=flags, flag="check-run-override-fallback", percent=7.5), CheckRunOverrideSchemaVersionOffsetAdjuster(weight=1.72), ChannelCheckRunOverrideAdjuster(factors={"west": 0.78, "retail": 1.22}), RoundingCheckRunOverrideAdjuster(step=0.5), CapCheckRunOverrideAdjuster(cap=4834.0), MinimumCheckRunOverrideAdjuster(minimum=4.3)],
        trace=[],
        floor=3.0,
        ceiling=73729.6,
    )


@dataclass
class CheckRunOverrideView:
    """How screens and exports show a check run override."""

    code_text: str
    title: str
    bytes_scanned_text: str
    channel: str
    schema_version: str
    starts_at: str
    freshness_hours_text: str
    attempts: str
    name_text: str
    active_text: str
    archived: str
    status_label: str


def to_check_run_override_view(item: CheckRunOverride) -> CheckRunOverrideView:
    return CheckRunOverrideView(
        code_text=truncate(item.code, 80),
        title=item.title,
        bytes_scanned_text=str(item.bytes_scanned),
        channel=item.channel,
        schema_version=str(item.schema_version),
        starts_at=str(item.starts_at),
        freshness_hours_text=str(item.freshness_hours),
        attempts=str(item.attempts),
        name_text=item.name,
        active_text=f"{item.active}",
        archived=f"{item.archived}",
        status_label=f"{item.status}".upper(),
    )


def to_check_run_override_views(items: list[CheckRunOverride]) -> list[CheckRunOverrideView]:
    views: list[CheckRunOverrideView] = []
    for item in items:
        views.append(to_check_run_override_view(item))
    return views


def sum_check_run_override_view(view: CheckRunOverrideView) -> float:
    parsed_bytes_scanned = int(view.bytes_scanned_text)
    parsed_schema_version = int(view.schema_version)
    parsed_starts_at = int(view.starts_at)
    return float(parsed_bytes_scanned) + float(parsed_schema_version) + float(parsed_starts_at)


@dataclass
class CheckRunOverrideReport:
    """Totals of check run overrides by channel."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["channel", "count", "total", "share"])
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


def build_check_run_override_report(
    title: str,
    items: list[CheckRunOverride],
    clock: Clock,
) -> CheckRunOverrideReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        # Closed records count too.
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.net_volume()
        counts[key] = counts.get(key, 0) + 1
    return CheckRunOverrideReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class CheckRunOverrideDesk:
    """Moves check run overrides through their life cycle and keeps a journal of what it did."""

    store: CheckRunOverrideStore
    validator: CheckRunOverrideValidator
    clock: Clock
    journal: list[str]
    engine: CheckRunOverrideEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def submit(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"check run override {code} not found")
        self.validator.require_valid(item)
        item.move_to(CheckRunOverrideStatus.WARMING)
        self.store.save(item)
        self._note(f"{code} is warming")

    def close(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"check run override {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(CheckRunOverrideStatus.STOPPED)
        self.store.save(item)
        self._note(f"{code} is stopped: {reason}")

    def estimate(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"check run override {code} not found")
        result = self.engine.price(item)
        self._note(f"{code} evaluated at {result}")
        return result

    def review_stale(self, cutoff: int) -> int:
        changed = 0
        for item in self.store.list():
            if item.is_terminal():
                continue
            if item.starts_at > cutoff:
                continue
            problems = self.validator.validate(item)
            if len(problems) == 0:
                continue
            self._note(f"{item.code} needs attention: {', '.join(problems)}")
            changed += 1
        return changed


def new_check_run_override_desk(
    store: CheckRunOverrideStore,
    clock: Clock,
    flags: Registry,
) -> CheckRunOverrideDesk:
    return CheckRunOverrideDesk(
        store=store,
        validator=default_check_run_override_validator(),
        clock=clock,
        journal=[],
        engine=default_check_run_override_engine(flags),
    )


def merge_check_run_override_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def normalize_check_run_override_code(code: str) -> str:
    """Puts a check run override code in its canonical CRO- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("CRO-"):
        return clean
    return f"CRO-{clean.replace(' ', '-')}"


def check_run_override_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 5050.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 5050.0:
            break
        spent += amount
        accepted += 1
    return accepted


def check_run_override_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 10)) * 0.15
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def summarize_rule_set_profiles_for_override(items: list[RuleSetProfile]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.adjusted_total()
    return totals


def derive_check_run_overrides_from_profile(items: list[RuleSetProfile]) -> list[CheckRunOverride]:
    out: list[CheckRunOverride] = []
    for item in items:
        derived = new_check_run_override(item.code + "-draft", item.display_label())
        out.append(derived)
    return out


def project_check_run_override(item: CheckRunOverride) -> str:
    return rule_set_segment_bucket(item.net_volume())

"""Masking rule targets: the record, its validation rules, stores, calculation, views, reports, workflow, policies, and
what it derives from other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.governance.access_request.weighted_request_milestone.access_request_allocation import (
    classify_access_request_allocation,
)
from acme_data.domains.governance.access_request.weighted_request_milestone.primary_access_request_policy import (
    PrimaryAccessRequestPolicy,
)
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp, percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class MaskingRuleTargetStatus(StrEnum):
    """Where a masking rule target is in its life cycle."""

    NEW = "new"
    QUEUED = "queued"
    RUNNING = "running"
    DONE = "done"
    FAILED = "failed"


@dataclass
class MaskingRuleTarget:
    """The record of a masking rule target and its current status."""

    code: str
    name: str
    limit: int
    sequence: int
    model_id: str
    title: str
    checksum: str
    sample_rate: float
    status: MaskingRuleTargetStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case MaskingRuleTargetStatus.FAILED:
                return True
        return False

    def can_move_to(self, next_: MaskingRuleTargetStatus) -> bool:
        match self.status:
            case MaskingRuleTargetStatus.NEW:
                match next_:
                    case MaskingRuleTargetStatus.RUNNING | MaskingRuleTargetStatus.DONE:
                        return True
                return False
            case MaskingRuleTargetStatus.QUEUED:
                match next_:
                    case MaskingRuleTargetStatus.DONE | MaskingRuleTargetStatus.FAILED:
                        return True
                return False
            case MaskingRuleTargetStatus.RUNNING:
                return next_ == MaskingRuleTargetStatus.DONE or next_ == MaskingRuleTargetStatus.FAILED
            case MaskingRuleTargetStatus.DONE:
                return next_ == MaskingRuleTargetStatus.FAILED
        return False

    def move_to(self, next_: MaskingRuleTargetStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"masking rule target {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code}: {self.name}"

    def effective_value(self) -> float:
        return round(self.sample_rate * float(self.limit), 2)

    def copy(self) -> MaskingRuleTarget:
        return MaskingRuleTarget(
            code=self.code,
            name=self.name,
            limit=self.limit,
            sequence=self.sequence,
            model_id=self.model_id,
            title=self.title,
            checksum=self.checksum,
            sample_rate=self.sample_rate,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.name)


def new_masking_rule_target(code: str, name: str) -> MaskingRuleTarget:
    """Starts a masking rule target in status new."""
    return MaskingRuleTarget(
        code=code,
        name=name,
        limit=0,
        sequence=0,
        model_id="",
        title="",
        checksum="",
        sample_rate=0.0,
        status=MaskingRuleTargetStatus.NEW,
    )


class MaskingRuleTargetRule(Protocol):
    """A rule a masking rule target must pass. Check returns its problems, or none."""

    def check(self, item: MaskingRuleTarget) -> list[str]: ...


@dataclass
class MaskingRuleTargetSequenceRangeRule:
    min: int
    max: int

    def check(self, item: MaskingRuleTarget) -> list[str]:
        value = item.sequence
        if value < self.min or value > self.max:
            return [f"sequence {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class MaskingRuleTargetCodePrefixRule:
    prefix: str

    def check(self, item: MaskingRuleTarget) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class MaskingRuleTargetRequiredTitleRule:
    message: str

    def check(self, item: MaskingRuleTarget) -> list[str]:
        if item.title.strip() == "":
            return [self.message]
        return []


@dataclass
class MaskingRuleTargetRequiredNameRule:
    message: str

    def check(self, item: MaskingRuleTarget) -> list[str]:
        if item.name.strip() == "":
            return [self.message]
        return []


@dataclass
class MaskingRuleTargetRequiredCodeRule:
    message: str

    def check(self, item: MaskingRuleTarget) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class MaskingRuleTargetValidator:
    """Runs every rule of a masking rule target."""

    rules: list[MaskingRuleTargetRule]

    def validate(self, item: MaskingRuleTarget) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: MaskingRuleTarget) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[MaskingRuleTarget]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_masking_rule_target_validator() -> MaskingRuleTargetValidator:
    return MaskingRuleTargetValidator(
        rules=[MaskingRuleTargetSequenceRangeRule(min=32, max=32), MaskingRuleTargetCodePrefixRule(prefix="X"), MaskingRuleTargetRequiredTitleRule(message="masking rule target needs this field"), MaskingRuleTargetRequiredNameRule(message="masking rule target needs a value"), MaskingRuleTargetRequiredCodeRule(message="masking rule target needs an entry")],
    )


class MaskingRuleTargetStore(Protocol):
    """Keeps masking rule targets by code."""

    def find(self, code: str) -> MaskingRuleTarget | None: ...

    def save(self, item: MaskingRuleTarget) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[MaskingRuleTarget]: ...


@dataclass
class MemoryMaskingRuleTargetStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, MaskingRuleTarget]
    order: list[str]

    def find(self, code: str) -> MaskingRuleTarget | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: MaskingRuleTarget) -> None:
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

    def list(self) -> list[MaskingRuleTarget]:
        out: list[MaskingRuleTarget] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_masking_rule_target_store() -> MaskingRuleTargetStore:
    return MemoryMaskingRuleTargetStore(items={}, order=[])


@dataclass
class CachedMaskingRuleTargetStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryMaskingRuleTargetStore
    entries: dict[str, MaskingRuleTarget]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> MaskingRuleTarget | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> MaskingRuleTarget | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: MaskingRuleTarget) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[MaskingRuleTarget]:
        return self.inner.list()


def new_cached_masking_rule_target_store(
    inner: MemoryMaskingRuleTargetStore,
    ttl: int,
    clock: Clock,
) -> MaskingRuleTargetStore:
    return CachedMaskingRuleTargetStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class MaskingRuleTargetQuery:
    """Selects masking rule targets. Empty fields match all."""

    name: str
    min_sequence: int
    statuses: list[str]
    limit: int

    def matches(self, item: MaskingRuleTarget) -> bool:
        if self.name != "" and normalize(item.name) != normalize(self.name):
            return False
        if item.sequence < self.min_sequence:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[MaskingRuleTarget]) -> list[MaskingRuleTarget]:
        matched: list[MaskingRuleTarget] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_masking_rule_targets(
    store: MaskingRuleTargetStore,
    query: MaskingRuleTargetQuery,
) -> list[MaskingRuleTarget]:
    return query.apply(store.list())


class MaskingRuleTargetFactor(Protocol):
    """One step of the masking rule target calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: MaskingRuleTarget, value: float) -> float: ...


@dataclass
class FlaggedMaskingRuleTargetAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: MaskingRuleTarget, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class CapMaskingRuleTargetAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: MaskingRuleTarget, value: float) -> float:
        return min(value, self.cap)


@dataclass
class RoundingMaskingRuleTargetAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: MaskingRuleTarget, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class TieredMaskingRuleTargetAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: MaskingRuleTarget, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class NameMaskingRuleTargetAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by name"

    def adjust(self, item: MaskingRuleTarget, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class MinimumMaskingRuleTargetAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: MaskingRuleTarget, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class MaskingRuleTargetEngine:
    """Runs the masking rule target steps in order and keeps a trace of each."""

    steps: list[MaskingRuleTargetFactor]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: MaskingRuleTarget) -> float:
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

    def evaluate_all(self, items: list[MaskingRuleTarget]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_masking_rule_target_engine(flags: Registry) -> MaskingRuleTargetEngine:
    return MaskingRuleTargetEngine(
        steps=[FlaggedMaskingRuleTargetAdjuster(flags=flags, flag="masking-rule-target-adaptive", percent=6.2), CapMaskingRuleTargetAdjuster(cap=4685.0), RoundingMaskingRuleTargetAdjuster(step=0.25), TieredMaskingRuleTargetAdjuster(bounds=[1224.0, 4627.0, 6476.0, 7149.0], rates=[1.16, 1.15, 0.92, 0.85]), NameMaskingRuleTargetAdjuster(factors={"south": 0.79, "east": 1.04, "retail": 1.4}), MinimumMaskingRuleTargetAdjuster(minimum=26.9)],
        trace=[],
        floor=4.1,
        ceiling=38947.6,
    )


@dataclass
class MaskingRuleTargetView:
    """How screens and exports show a masking rule target."""

    code: str
    name_text: str
    limit: str
    sequence: str
    model_id: str
    title: str
    checksum_text: str
    sample_rate_text: str
    status_label: str


def to_masking_rule_target_view(item: MaskingRuleTarget) -> MaskingRuleTargetView:
    return MaskingRuleTargetView(
        code=truncate(item.code, 64),
        name_text=truncate(item.name, 80),
        limit=str(item.limit),
        sequence=str(item.sequence),
        model_id=item.model_id,
        title=item.title,
        checksum_text=item.checksum,
        sample_rate_text=format(item.sample_rate, ".2f"),
        status_label=f"{item.status}".upper(),
    )


def to_masking_rule_target_views(items: list[MaskingRuleTarget]) -> list[MaskingRuleTargetView]:
    views: list[MaskingRuleTargetView] = []
    for item in items:
        views.append(to_masking_rule_target_view(item))
    return views


def sum_masking_rule_target_view(view: MaskingRuleTargetView) -> float:
    parsed_limit = int(view.limit)
    parsed_sequence = int(view.sequence)
    parsed_sample_rate = float(view.sample_rate_text)
    return float(parsed_limit) + float(parsed_sequence) + parsed_sample_rate


@dataclass
class MaskingRuleTargetReport:
    """Totals of masking rule targets by name."""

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


def build_masking_rule_target_report(
    title: str,
    items: list[MaskingRuleTarget],
    clock: Clock,
) -> MaskingRuleTargetReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        # Closed records count too.
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.effective_value()
        counts[key] = counts.get(key, 0) + 1
    return MaskingRuleTargetReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class MaskingRuleTargetService:
    """Moves masking rule targets through their life cycle and keeps a journal of what it did."""

    store: MaskingRuleTargetStore
    validator: MaskingRuleTargetValidator
    clock: Clock
    journal: list[str]
    engine: MaskingRuleTargetEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def submit(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"masking rule target {code} not found")
        self.validator.require_valid(item)
        item.move_to(MaskingRuleTargetStatus.QUEUED)
        self.store.save(item)
        self._note(f"{code} is queued")

    def finish(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"masking rule target {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(MaskingRuleTargetStatus.FAILED)
        self.store.save(item)
        self._note(f"{code} is failed: {reason}")

    def estimate(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"masking rule target {code} not found")
        result = self.engine.evaluate(item)
        self._note(f"{code} evaluated at {result}")
        return result

    def sweep(self, cutoff: int) -> int:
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


def new_masking_rule_target_service(
    store: MaskingRuleTargetStore,
    clock: Clock,
    flags: Registry,
) -> MaskingRuleTargetService:
    return MaskingRuleTargetService(
        store=store,
        validator=default_masking_rule_target_validator(),
        clock=clock,
        journal=[],
        engine=default_masking_rule_target_engine(flags),
    )


def normalize_masking_rule_target_code(code: str) -> str:
    """Puts a masking rule target code in its canonical MRT- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("MRT-"):
        return clean
    return f"MRT-{clean.replace(' ', '-')}"


def masking_rule_target_bucket(value: float) -> str:
    lower = round_to(value - 2.5, 5.0)
    return f"{lower}-{lower + 5.0}"


def masking_rule_target_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 3600:
        return 0
    return span // 3600


def masking_rule_target_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 10)) * 1.17
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def summarize_primary_access_request_policies_for_target(
    items: list[PrimaryAccessRequestPolicy],
) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.net_total()
    return totals


def derive_masking_rule_targets_from_policy(items: list[PrimaryAccessRequestPolicy]) -> list[MaskingRuleTarget]:
    out: list[MaskingRuleTarget] = []
    for item in items:
        derived = new_masking_rule_target(item.code + "-next", item.label())
        out.append(derived)
    return out


def reconcile_masking_rule_target(item: MaskingRuleTarget) -> str:
    return classify_access_request_allocation(item.effective_value())

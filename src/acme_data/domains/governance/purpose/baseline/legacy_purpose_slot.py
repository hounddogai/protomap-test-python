"""Legacy purpose slots: the record, its validation rules, stores, calculation, views, reports, workflow, and policies.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take
from acme_data.kit.numbers import clamp, clamp_float, percent
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class LegacyPurposeSlotStatus(StrEnum):
    """Where a legacy purpose slot is in its life cycle."""

    REQUESTED = "requested"
    GRANTED = "granted"
    REVOKED = "revoked"
    EXPIRED = "expired"


@dataclass
class LegacyPurposeSlot:
    """A legacy purpose slot. Its code is unique within a tenant."""

    code: str
    label: str
    archived: bool
    external_ref: str
    limit: int
    ceiling: float
    score: float
    name: str
    description: str
    owner_id: str
    status: LegacyPurposeSlotStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case LegacyPurposeSlotStatus.EXPIRED:
                return True
        return False

    def can_move_to(self, next_: LegacyPurposeSlotStatus) -> bool:
        match self.status:
            case LegacyPurposeSlotStatus.REQUESTED:
                return next_ == LegacyPurposeSlotStatus.REVOKED or next_ == LegacyPurposeSlotStatus.EXPIRED
            case LegacyPurposeSlotStatus.GRANTED:
                match next_:
                    case LegacyPurposeSlotStatus.REVOKED | LegacyPurposeSlotStatus.EXPIRED:
                        return True
                return False
            case LegacyPurposeSlotStatus.REVOKED:
                match next_:
                    case LegacyPurposeSlotStatus.EXPIRED:
                        return True
                return False
        return False

    def move_to(self, next_: LegacyPurposeSlotStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"legacy purpose slot {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{self.code}: {self.label}"

    def projected_total(self) -> float:
        return round(self.ceiling + self.score, 2)

    def copy(self) -> LegacyPurposeSlot:
        return LegacyPurposeSlot(
            code=self.code,
            label=self.label,
            archived=self.archived,
            external_ref=self.external_ref,
            limit=self.limit,
            ceiling=self.ceiling,
            score=self.score,
            name=self.name,
            description=self.description,
            owner_id=self.owner_id,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.label)


def new_legacy_purpose_slot(code: str, label: str) -> LegacyPurposeSlot:
    """Starts a legacy purpose slot in status requested."""
    return LegacyPurposeSlot(
        code=code,
        label=label,
        archived=False,
        external_ref="",
        limit=0,
        ceiling=0.0,
        score=0.0,
        name="",
        description="",
        owner_id="",
        status=LegacyPurposeSlotStatus.REQUESTED,
    )


class LegacyPurposeSlotRule(Protocol):
    """A rule a legacy purpose slot must pass. Check returns its problems, or none."""

    def check(self, item: LegacyPurposeSlot) -> list[str]: ...


@dataclass
class LegacyPurposeSlotCodePrefixRule:
    prefix: str

    def check(self, item: LegacyPurposeSlot) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class LegacyPurposeSlotExternalRefLengthRule:
    max_length: int

    def check(self, item: LegacyPurposeSlot) -> list[str]:
        size = len(item.external_ref)
        if size > self.max_length:
            return [f"external ref is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class LegacyPurposeSlotScoreRangeRule:
    min: float
    max: float

    def check(self, item: LegacyPurposeSlot) -> list[str]:
        value = item.score
        problems: list[str] = []
        if value < self.min:
            problems.append(f"score {value} is below {self.min}")
        if value > self.max:
            problems.append(f"score {value} is above {self.max}")
        return problems


@dataclass
class LegacyPurposeSlotNameLengthRule:
    max_length: int

    def check(self, item: LegacyPurposeSlot) -> list[str]:
        size = len(item.name)
        if size > self.max_length:
            return [f"name is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class LegacyPurposeSlotLabelLengthRule:
    max_length: int

    def check(self, item: LegacyPurposeSlot) -> list[str]:
        size = len(item.label)
        if size > self.max_length:
            return [f"label is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class LegacyPurposeSlotLimitRangeRule:
    min: int
    max: int

    def check(self, item: LegacyPurposeSlot) -> list[str]:
        value = item.limit
        if value < self.min or value > self.max:
            return [f"limit {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class LegacyPurposeSlotValidator:
    """Runs every rule of a legacy purpose slot."""

    rules: list[LegacyPurposeSlotRule]

    def validate(self, item: LegacyPurposeSlot) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: LegacyPurposeSlot) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[LegacyPurposeSlot]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_legacy_purpose_slot_validator() -> LegacyPurposeSlotValidator:
    return LegacyPurposeSlotValidator(
        rules=[LegacyPurposeSlotCodePrefixRule(prefix="X"), LegacyPurposeSlotExternalRefLengthRule(max_length=80), LegacyPurposeSlotScoreRangeRule(min=8.4, max=704.4), LegacyPurposeSlotNameLengthRule(max_length=64), LegacyPurposeSlotLabelLengthRule(max_length=86400), LegacyPurposeSlotLimitRangeRule(min=3600, max=86400)],
    )


class LegacyPurposeSlotStore(Protocol):
    """Keeps legacy purpose slots by code."""

    def find(self, code: str) -> LegacyPurposeSlot | None: ...

    def save(self, item: LegacyPurposeSlot) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[LegacyPurposeSlot]: ...


@dataclass
class MemoryLegacyPurposeSlotStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, LegacyPurposeSlot]
    order: list[str]

    def find(self, code: str) -> LegacyPurposeSlot | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: LegacyPurposeSlot) -> None:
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

    def list(self) -> list[LegacyPurposeSlot]:
        out: list[LegacyPurposeSlot] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_legacy_purpose_slot_store() -> LegacyPurposeSlotStore:
    return MemoryLegacyPurposeSlotStore(items={}, order=[])


@dataclass
class CachedLegacyPurposeSlotStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryLegacyPurposeSlotStore
    entries: dict[str, LegacyPurposeSlot]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> LegacyPurposeSlot | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> LegacyPurposeSlot | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: LegacyPurposeSlot) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[LegacyPurposeSlot]:
        return self.inner.list()


def new_cached_legacy_purpose_slot_store(
    inner: MemoryLegacyPurposeSlotStore,
    ttl: int,
    clock: Clock,
) -> LegacyPurposeSlotStore:
    return CachedLegacyPurposeSlotStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class LegacyPurposeSlotQuery:
    """Selects legacy purpose slots. Empty fields match all."""

    label: str
    min_ceiling: float
    statuses: list[str]
    limit: int

    def matches(self, item: LegacyPurposeSlot) -> bool:
        if self.label != "" and normalize(item.label) != normalize(self.label):
            return False
        if item.ceiling < self.min_ceiling:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[LegacyPurposeSlot]) -> list[LegacyPurposeSlot]:
        matched: list[LegacyPurposeSlot] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_legacy_purpose_slots(
    store: LegacyPurposeSlotStore,
    query: LegacyPurposeSlotQuery,
) -> list[LegacyPurposeSlot]:
    return query.apply(store.list())


class LegacyPurposeSlotAdjuster(Protocol):
    """One step of the legacy purpose slot calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: LegacyPurposeSlot, value: float) -> float: ...


@dataclass
class PercentLegacyPurposeSlotAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: LegacyPurposeSlot, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class CapLegacyPurposeSlotAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: LegacyPurposeSlot, value: float) -> float:
        return min(value, self.cap)


@dataclass
class MinimumLegacyPurposeSlotAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: LegacyPurposeSlot, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class LabelLegacyPurposeSlotAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by label"

    def adjust(self, item: LegacyPurposeSlot, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class LegacyPurposeSlotEngine:
    """Runs the legacy purpose slot steps in order and keeps a trace of each."""

    steps: list[LegacyPurposeSlotAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def run(self, item: LegacyPurposeSlot) -> float:
        current = item.projected_total()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[LegacyPurposeSlot]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.run(item)
        return results


def default_legacy_purpose_slot_engine() -> LegacyPurposeSlotEngine:
    return LegacyPurposeSlotEngine(
        steps=[PercentLegacyPurposeSlotAdjuster(percent=-5.2), CapLegacyPurposeSlotAdjuster(cap=24761.0), MinimumLegacyPurposeSlotAdjuster(minimum=15.2), LabelLegacyPurposeSlotAdjuster(factors={"north": 1.24, "west": 1.32})],
        trace=[],
        floor=1.0,
        ceiling=6635.3,
    )


@dataclass
class LegacyPurposeSlotView:
    """How screens and exports show a legacy purpose slot."""

    code: str
    label_text: str
    archived: str
    external_ref: str
    limit: str
    ceiling: str
    score_text: str
    name: str
    description: str
    owner_id: str
    status_label: str


def to_legacy_purpose_slot_view(item: LegacyPurposeSlot) -> LegacyPurposeSlotView:
    return LegacyPurposeSlotView(
        code=item.code,
        label_text=item.label,
        archived=f"{item.archived}",
        external_ref=truncate(item.external_ref, 120),
        limit=str(item.limit),
        ceiling=format(item.ceiling, ".2f"),
        score_text=format(item.score, ".2f"),
        name=item.name,
        description=item.description,
        owner_id=truncate(item.owner_id, 64),
        status_label=f"{item.status}".upper(),
    )


def to_legacy_purpose_slot_views(items: list[LegacyPurposeSlot]) -> list[LegacyPurposeSlotView]:
    views: list[LegacyPurposeSlotView] = []
    for item in items:
        views.append(to_legacy_purpose_slot_view(item))
    return views


def sum_legacy_purpose_slot_view(view: LegacyPurposeSlotView) -> float:
    parsed_limit = int(view.limit)
    parsed_ceiling = float(view.ceiling)
    parsed_score = float(view.score_text)
    return float(parsed_limit) + parsed_ceiling + parsed_score


@dataclass
class LegacyPurposeSlotReport:
    """Totals of legacy purpose slots by label."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["label", "count", "total", "share"])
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


def build_legacy_purpose_slot_report(
    title: str,
    items: list[LegacyPurposeSlot],
    clock: Clock,
) -> LegacyPurposeSlotReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        if item.is_terminal():
            continue
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.projected_total()
        counts[key] = counts.get(key, 0) + 1
    return LegacyPurposeSlotReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class LegacyPurposeSlotCoordinator:
    """Moves legacy purpose slots through their life cycle and keeps a journal of what it did."""

    store: LegacyPurposeSlotStore
    validator: LegacyPurposeSlotValidator
    clock: Clock
    journal: list[str]
    engine: LegacyPurposeSlotEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def advance(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"legacy purpose slot {code} not found")
        self.validator.require_valid(item)
        item.move_to(LegacyPurposeSlotStatus.GRANTED)
        self.store.save(item)
        self._note(f"{code} is granted")

    def retire(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"legacy purpose slot {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(LegacyPurposeSlotStatus.EXPIRED)
        self.store.save(item)
        self._note(f"{code} is expired: {reason}")

    def score(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"legacy purpose slot {code} not found")
        result = self.engine.run(item)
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


def new_legacy_purpose_slot_coordinator(
    store: LegacyPurposeSlotStore,
    clock: Clock,
) -> LegacyPurposeSlotCoordinator:
    return LegacyPurposeSlotCoordinator(
        store=store,
        validator=default_legacy_purpose_slot_validator(),
        clock=clock,
        journal=[],
        engine=default_legacy_purpose_slot_engine(),
    )


def legacy_purpose_slot_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 10)) * 1.73
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def legacy_purpose_slot_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    # No grace period.
    return span // 86400

"""Global glossary term templates: the record, its validation rules, stores, calculation, views, reports, workflow, and
policies.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class GlobalGlossaryTermTemplateStatus(StrEnum):
    """Where a global glossary term template is in its life cycle."""

    DRAFT = "draft"
    PENDING = "pending"
    ACTIVE = "active"
    SUSPENDED = "suspended"
    CLOSED = "closed"


@dataclass
class GlobalGlossaryTermTemplate:
    """One global glossary term template, with what the planners need to act on it."""

    code: str
    name: str
    column: str
    country: str
    bytes_scanned: int
    channel: str
    sequence: int
    job_id: str
    updated_at: int
    unit: str
    limit: int
    status: GlobalGlossaryTermTemplateStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case GlobalGlossaryTermTemplateStatus.CLOSED:
                return True
        return False

    def can_move_to(self, next_: GlobalGlossaryTermTemplateStatus) -> bool:
        match self.status:
            case GlobalGlossaryTermTemplateStatus.DRAFT:
                match next_:
                    case GlobalGlossaryTermTemplateStatus.CLOSED:
                        return True
                return False
            case GlobalGlossaryTermTemplateStatus.PENDING:
                match next_:
                    case GlobalGlossaryTermTemplateStatus.SUSPENDED:
                        return True
                return False
            case GlobalGlossaryTermTemplateStatus.ACTIVE:
                return next_ == GlobalGlossaryTermTemplateStatus.CLOSED
            case GlobalGlossaryTermTemplateStatus.SUSPENDED:
                return next_ == GlobalGlossaryTermTemplateStatus.CLOSED
        return False

    def move_to(self, next_: GlobalGlossaryTermTemplateStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"global glossary term template {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.updated_at = int(time.time())

    def label(self) -> str:
        return f"{'global glossary term template'} {self.code}"

    def net_total(self) -> float:
        return round(float(self.updated_at) - float(self.sequence), 2)

    def copy(self) -> GlobalGlossaryTermTemplate:
        return GlobalGlossaryTermTemplate(
            code=self.code,
            name=self.name,
            column=self.column,
            country=self.country,
            bytes_scanned=self.bytes_scanned,
            channel=self.channel,
            sequence=self.sequence,
            job_id=self.job_id,
            updated_at=self.updated_at,
            unit=self.unit,
            limit=self.limit,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.country)


def new_global_glossary_term_template(code: str, name: str) -> GlobalGlossaryTermTemplate:
    """Starts a global glossary term template in status draft."""
    return GlobalGlossaryTermTemplate(
        code=code,
        name=name,
        column="",
        country="",
        bytes_scanned=0,
        channel="",
        sequence=0,
        job_id="",
        updated_at=0,
        unit="",
        limit=0,
        status=GlobalGlossaryTermTemplateStatus.DRAFT,
    )


class GlobalGlossaryTermTemplateRule(Protocol):
    """A rule a global glossary term template must pass. Check returns its problems, or none."""

    def check(self, item: GlobalGlossaryTermTemplate) -> list[str]: ...


@dataclass
class GlobalGlossaryTermTemplateSequenceRangeRule:
    min: int
    max: int

    def check(self, item: GlobalGlossaryTermTemplate) -> list[str]:
        value = item.sequence
        problems: list[str] = []
        if value < self.min:
            problems.append(f"sequence {value} is below {self.min}")
        if value > self.max:
            problems.append(f"sequence {value} is above {self.max}")
        return problems


@dataclass
class GlobalGlossaryTermTemplateRequiredCountryRule:
    message: str

    def check(self, item: GlobalGlossaryTermTemplate) -> list[str]:
        if item.country.strip() == "":
            return [self.message]
        return []


@dataclass
class GlobalGlossaryTermTemplateCountryLengthRule:
    max_length: int

    def check(self, item: GlobalGlossaryTermTemplate) -> list[str]:
        size = len(item.country)
        if size > self.max_length:
            return [f"country is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class GlobalGlossaryTermTemplateAllowedNameRule:
    allowed: list[str]

    def check(self, item: GlobalGlossaryTermTemplate) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.name) in self.allowed:
            return [f"name {item.name} is below minimum"]
        return []


@dataclass
class GlobalGlossaryTermTemplateNameLengthRule:
    max_length: int

    def check(self, item: GlobalGlossaryTermTemplate) -> list[str]:
        size = len(item.name)
        if size > self.max_length:
            return [f"name is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class GlobalGlossaryTermTemplateBytesScannedRangeRule:
    min: int
    max: int

    def check(self, item: GlobalGlossaryTermTemplate) -> list[str]:
        value = item.bytes_scanned
        problems: list[str] = []
        if value < self.min:
            problems.append(f"bytes scanned {value} is below {self.min}")
        if value > self.max:
            problems.append(f"bytes scanned {value} is above {self.max}")
        return problems


@dataclass
class GlobalGlossaryTermTemplateValidator:
    """Runs every rule of a global glossary term template."""

    rules: list[GlobalGlossaryTermTemplateRule]

    def validate(self, item: GlobalGlossaryTermTemplate) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: GlobalGlossaryTermTemplate) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[GlobalGlossaryTermTemplate]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_global_glossary_term_template_validator() -> GlobalGlossaryTermTemplateValidator:
    return GlobalGlossaryTermTemplateValidator(
        rules=[GlobalGlossaryTermTemplateSequenceRangeRule(min=32, max=86400), GlobalGlossaryTermTemplateRequiredCountryRule(message="global glossary term template needs this field"), GlobalGlossaryTermTemplateCountryLengthRule(max_length=64), GlobalGlossaryTermTemplateAllowedNameRule(allowed=["manual", "primary", "rolling"]), GlobalGlossaryTermTemplateNameLengthRule(max_length=86400), GlobalGlossaryTermTemplateBytesScannedRangeRule(min=16, max=80)],
    )


class GlobalGlossaryTermTemplateStore(Protocol):
    """Keeps global glossary term templates by code."""

    def find(self, code: str) -> GlobalGlossaryTermTemplate | None: ...

    def save(self, item: GlobalGlossaryTermTemplate) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[GlobalGlossaryTermTemplate]: ...


@dataclass
class MemoryGlobalGlossaryTermTemplateStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, GlobalGlossaryTermTemplate]
    order: list[str]

    def find(self, code: str) -> GlobalGlossaryTermTemplate | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: GlobalGlossaryTermTemplate) -> None:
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

    def list(self) -> list[GlobalGlossaryTermTemplate]:
        out: list[GlobalGlossaryTermTemplate] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_global_glossary_term_template_store() -> GlobalGlossaryTermTemplateStore:
    return MemoryGlobalGlossaryTermTemplateStore(items={}, order=[])


@dataclass
class CachedGlobalGlossaryTermTemplateStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryGlobalGlossaryTermTemplateStore
    entries: dict[str, GlobalGlossaryTermTemplate]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> GlobalGlossaryTermTemplate | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> GlobalGlossaryTermTemplate | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: GlobalGlossaryTermTemplate) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[GlobalGlossaryTermTemplate]:
        return self.inner.list()


def new_cached_global_glossary_term_template_store(
    inner: MemoryGlobalGlossaryTermTemplateStore,
    ttl: int,
    clock: Clock,
) -> GlobalGlossaryTermTemplateStore:
    return CachedGlobalGlossaryTermTemplateStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class GlobalGlossaryTermTemplateQuery:
    """Selects global glossary term templates. Empty fields match all."""

    country: str
    min_bytes_scanned: int
    statuses: list[str]
    limit: int

    def matches(self, item: GlobalGlossaryTermTemplate) -> bool:
        if self.country != "" and normalize(item.country) != normalize(self.country):
            return False
        if item.bytes_scanned < self.min_bytes_scanned:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[GlobalGlossaryTermTemplate]) -> list[GlobalGlossaryTermTemplate]:
        matched: list[GlobalGlossaryTermTemplate] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_global_glossary_term_templates(
    store: GlobalGlossaryTermTemplateStore,
    query: GlobalGlossaryTermTemplateQuery,
) -> list[GlobalGlossaryTermTemplate]:
    return query.apply(store.list())


class GlobalGlossaryTermTemplateModifier(Protocol):
    """One step of the global glossary term template calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: GlobalGlossaryTermTemplate, value: float) -> float: ...


@dataclass
class TieredGlobalGlossaryTermTemplateAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: GlobalGlossaryTermTemplate, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class FlaggedGlobalGlossaryTermTemplateAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: GlobalGlossaryTermTemplate, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class CountryGlobalGlossaryTermTemplateAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by country"

    def adjust(self, item: GlobalGlossaryTermTemplate, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class GlobalGlossaryTermTemplateSequenceOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus sequence times {self.weight}"

    def adjust(self, item: GlobalGlossaryTermTemplate, value: float) -> float:
        return value + float(item.sequence) * self.weight


@dataclass
class CapGlobalGlossaryTermTemplateAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: GlobalGlossaryTermTemplate, value: float) -> float:
        return min(value, self.cap)


@dataclass
class RoundingGlobalGlossaryTermTemplateAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: GlobalGlossaryTermTemplate, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class GlobalGlossaryTermTemplateEngine:
    """Runs the global glossary term template steps in order and keeps a trace of each."""

    steps: list[GlobalGlossaryTermTemplateModifier]
    trace: list[str]
    floor: float
    ceiling: float

    def compute(self, item: GlobalGlossaryTermTemplate) -> float:
        current = item.net_total()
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

    def evaluate_all(self, items: list[GlobalGlossaryTermTemplate]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.compute(item)
        return results


def default_global_glossary_term_template_engine(flags: Registry) -> GlobalGlossaryTermTemplateEngine:
    return GlobalGlossaryTermTemplateEngine(
        steps=[TieredGlobalGlossaryTermTemplateAdjuster(bounds=[2035.0, 2151.0, 9668.0], rates=[1.04, 0.97, 1.13]), FlaggedGlobalGlossaryTermTemplateAdjuster(flags=flags, flag="global-glossary-term-template-capped", percent=-1.3), CountryGlobalGlossaryTermTemplateAdjuster(factors={"east": 1.31, "west": 1.24}), GlobalGlossaryTermTemplateSequenceOffsetAdjuster(weight=1.14), CapGlobalGlossaryTermTemplateAdjuster(cap=24528.0), RoundingGlobalGlossaryTermTemplateAdjuster(step=0.5)],
        trace=[],
        floor=2.8,
        ceiling=61072.6,
    )


@dataclass
class GlobalGlossaryTermTemplateView:
    """How screens and exports show a global glossary term template."""

    code_text: str
    name: str
    column_text: str
    country_text: str
    bytes_scanned_text: str
    channel: str
    sequence: str
    job_id: str
    updated_at: str
    unit_text: str
    limit_text: str
    status_label: str


def to_global_glossary_term_template_view(item: GlobalGlossaryTermTemplate) -> GlobalGlossaryTermTemplateView:
    return GlobalGlossaryTermTemplateView(
        code_text=truncate(item.code, 80),
        name=item.name,
        column_text=item.column,
        country_text=item.country,
        bytes_scanned_text=str(item.bytes_scanned),
        channel=truncate(item.channel, 40),
        sequence=str(item.sequence),
        job_id=item.job_id,
        updated_at=str(item.updated_at),
        unit_text=item.unit,
        limit_text=str(item.limit),
        status_label=f"{item.status}".upper(),
    )


def to_global_glossary_term_template_views(
    items: list[GlobalGlossaryTermTemplate],
) -> list[GlobalGlossaryTermTemplateView]:
    views: list[GlobalGlossaryTermTemplateView] = []
    for item in items:
        views.append(to_global_glossary_term_template_view(item))
    return views


def sum_global_glossary_term_template_view(view: GlobalGlossaryTermTemplateView) -> float:
    parsed_bytes_scanned = int(view.bytes_scanned_text)
    parsed_sequence = int(view.sequence)
    parsed_updated_at = int(view.updated_at)
    return float(parsed_bytes_scanned) + float(parsed_sequence) + float(parsed_updated_at)


@dataclass
class GlobalGlossaryTermTemplateReport:
    """Totals of global glossary term templates by country."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["country", "count", "total", "share"])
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


def build_global_glossary_term_template_report(
    title: str,
    items: list[GlobalGlossaryTermTemplate],
    clock: Clock,
) -> GlobalGlossaryTermTemplateReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        if item.is_terminal():
            continue
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.net_total()
        counts[key] = counts.get(key, 0) + 1
    return GlobalGlossaryTermTemplateReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class GlobalGlossaryTermTemplateCoordinator:
    """Moves global glossary term templates through their life cycle and keeps a journal of what it did."""

    store: GlobalGlossaryTermTemplateStore
    validator: GlobalGlossaryTermTemplateValidator
    clock: Clock
    journal: list[str]
    engine: GlobalGlossaryTermTemplateEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def advance(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"global glossary term template {code} not found")
        self.validator.require_valid(item)
        item.move_to(GlobalGlossaryTermTemplateStatus.PENDING)
        self.store.save(item)
        self._note(f"{code} is pending")

    def settle(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"global glossary term template {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(GlobalGlossaryTermTemplateStatus.CLOSED)
        self.store.save(item)
        self._note(f"{code} is closed: {reason}")

    def quote(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"global glossary term template {code} not found")
        result = self.engine.compute(item)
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


def new_global_glossary_term_template_coordinator(
    store: GlobalGlossaryTermTemplateStore,
    clock: Clock,
    flags: Registry,
) -> GlobalGlossaryTermTemplateCoordinator:
    return GlobalGlossaryTermTemplateCoordinator(
        store=store,
        validator=default_global_glossary_term_template_validator(),
        clock=clock,
        journal=[],
        engine=default_global_glossary_term_template_engine(flags),
    )


def normalize_global_glossary_term_template_code(code: str) -> str:
    """Puts a global glossary term template code in its canonical GGTT- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("GGTT-"):
        return clean
    return f"GGTT-{clean.replace(' ', '-')}"


def global_glossary_term_template_bucket(value: float) -> str:
    lower = round_to(value - 12.5, 25.0)
    return f"{lower}-{lower + 25.0}"

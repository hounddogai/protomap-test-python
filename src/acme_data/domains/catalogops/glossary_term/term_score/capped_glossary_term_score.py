"""Capped glossary term scores: the record, its validation rules, stores, calculation, views, reports, workflow,
policies, and what it derives from other records.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.catalogops.domain.agreement.scheduled_domain_checkpoint import (
    ScheduledDomainCheckpoint,
    scheduled_domain_checkpoint_bucket,
)
from acme_data.domains.catalogops.glossary_term.allocation.glossary_term_mapping import glossary_term_mapping_bucket
from acme_data.domains.catalogops.glossary_term.allocation.weighted_glossary_term_proposal import (
    WeightedGlossaryTermProposal,
)
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class CappedGlossaryTermScoreStatus(StrEnum):
    """Where a capped glossary term score is in its life cycle."""

    CREATED = "created"
    VALIDATED = "validated"
    PUBLISHED = "published"
    RETIRED = "retired"


@dataclass
class CappedGlossaryTermScore:
    """A capped glossary term score as the glossary term team keeps it."""

    code: str
    title: str
    updated_at: int
    timezone: str
    locale: str
    status: CappedGlossaryTermScoreStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case CappedGlossaryTermScoreStatus.RETIRED:
                return True
        return False

    def can_move_to(self, next_: CappedGlossaryTermScoreStatus) -> bool:
        match self.status:
            case CappedGlossaryTermScoreStatus.CREATED:
                return next_ == CappedGlossaryTermScoreStatus.RETIRED
            case CappedGlossaryTermScoreStatus.VALIDATED:
                match next_:
                    case CappedGlossaryTermScoreStatus.RETIRED:
                        return True
                return False
            case CappedGlossaryTermScoreStatus.PUBLISHED:
                return next_ == CappedGlossaryTermScoreStatus.RETIRED
        return False

    def move_to(self, next_: CappedGlossaryTermScoreStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"capped glossary term score {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.updated_at = int(time.time())

    def label(self) -> str:
        return f"{'capped glossary term score'} {self.code}"

    def measured_value(self) -> float:
        return float(self.updated_at)

    def copy(self) -> CappedGlossaryTermScore:
        return CappedGlossaryTermScore(
            code=self.code,
            title=self.title,
            updated_at=self.updated_at,
            timezone=self.timezone,
            locale=self.locale,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.locale)


def new_capped_glossary_term_score(code: str, title: str) -> CappedGlossaryTermScore:
    """Starts a capped glossary term score in status created."""
    return CappedGlossaryTermScore(
        code=code,
        title=title,
        updated_at=0,
        timezone="",
        locale="",
        status=CappedGlossaryTermScoreStatus.CREATED,
    )


class CappedGlossaryTermScoreRule(Protocol):
    """A rule a capped glossary term score must pass. Check returns its problems, or none."""

    def check(self, item: CappedGlossaryTermScore) -> list[str]: ...


@dataclass
class CappedGlossaryTermScoreTitleLengthRule:
    max_length: int

    def check(self, item: CappedGlossaryTermScore) -> list[str]:
        size = len(item.title)
        if size > self.max_length:
            return [f"title is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class CappedGlossaryTermScoreRequiredCodeRule:
    message: str

    def check(self, item: CappedGlossaryTermScore) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class CappedGlossaryTermScoreTimezoneLengthRule:
    max_length: int

    def check(self, item: CappedGlossaryTermScore) -> list[str]:
        size = len(item.timezone)
        if size > self.max_length:
            return [f"timezone is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class CappedGlossaryTermScoreRequiredTimezoneRule:
    message: str

    def check(self, item: CappedGlossaryTermScore) -> list[str]:
        if item.timezone.strip() == "":
            return [self.message]
        return []


@dataclass
class CappedGlossaryTermScoreCodePrefixRule:
    prefix: str

    def check(self, item: CappedGlossaryTermScore) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class CappedGlossaryTermScoreValidator:
    """Runs every rule of a capped glossary term score."""

    rules: list[CappedGlossaryTermScoreRule]

    def validate(self, item: CappedGlossaryTermScore) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: CappedGlossaryTermScore) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[CappedGlossaryTermScore]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_capped_glossary_term_score_validator() -> CappedGlossaryTermScoreValidator:
    return CappedGlossaryTermScoreValidator(
        rules=[CappedGlossaryTermScoreTitleLengthRule(max_length=255), CappedGlossaryTermScoreRequiredCodeRule(message="capped glossary term score needs a value"), CappedGlossaryTermScoreTimezoneLengthRule(max_length=1000), CappedGlossaryTermScoreRequiredTimezoneRule(message="capped glossary term score needs this field"), CappedGlossaryTermScoreCodePrefixRule(prefix="OPS")],
    )


class CappedGlossaryTermScoreStore(Protocol):
    """Keeps capped glossary term scores by code."""

    def find(self, code: str) -> CappedGlossaryTermScore | None: ...

    def save(self, item: CappedGlossaryTermScore) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[CappedGlossaryTermScore]: ...


@dataclass
class MemoryCappedGlossaryTermScoreStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, CappedGlossaryTermScore]
    order: list[str]

    def find(self, code: str) -> CappedGlossaryTermScore | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: CappedGlossaryTermScore) -> None:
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

    def list(self) -> list[CappedGlossaryTermScore]:
        out: list[CappedGlossaryTermScore] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_capped_glossary_term_score_store() -> CappedGlossaryTermScoreStore:
    return MemoryCappedGlossaryTermScoreStore(items={}, order=[])


@dataclass
class CachedCappedGlossaryTermScoreStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryCappedGlossaryTermScoreStore
    entries: dict[str, CappedGlossaryTermScore]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> CappedGlossaryTermScore | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> CappedGlossaryTermScore | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: CappedGlossaryTermScore) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[CappedGlossaryTermScore]:
        return self.inner.list()


def new_cached_capped_glossary_term_score_store(
    inner: MemoryCappedGlossaryTermScoreStore,
    ttl: int,
    clock: Clock,
) -> CappedGlossaryTermScoreStore:
    return CachedCappedGlossaryTermScoreStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class CappedGlossaryTermScoreQuery:
    """Selects capped glossary term scores. Empty fields match all."""

    locale: str
    min_updated_at: int
    statuses: list[str]
    limit: int

    def matches(self, item: CappedGlossaryTermScore) -> bool:
        if self.locale != "" and normalize(item.locale) != normalize(self.locale):
            return False
        if item.updated_at < self.min_updated_at:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[CappedGlossaryTermScore]) -> list[CappedGlossaryTermScore]:
        matched: list[CappedGlossaryTermScore] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_capped_glossary_term_scores(
    store: CappedGlossaryTermScoreStore,
    query: CappedGlossaryTermScoreQuery,
) -> list[CappedGlossaryTermScore]:
    return query.apply(store.list())


class CappedGlossaryTermScoreModifier(Protocol):
    """One step of the capped glossary term score calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: CappedGlossaryTermScore, value: float) -> float: ...


@dataclass
class CappedGlossaryTermScoreUpdatedAtOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus updated at times {self.weight}"

    def adjust(self, item: CappedGlossaryTermScore, value: float) -> float:
        return value + float(item.updated_at) * self.weight


@dataclass
class MinimumCappedGlossaryTermScoreAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: CappedGlossaryTermScore, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class RoundingCappedGlossaryTermScoreAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: CappedGlossaryTermScore, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class LocaleCappedGlossaryTermScoreAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by locale"

    def adjust(self, item: CappedGlossaryTermScore, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class FlaggedCappedGlossaryTermScoreAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: CappedGlossaryTermScore, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class CappedGlossaryTermScoreEngine:
    """Runs the capped glossary term score steps in order and keeps a trace of each."""

    steps: list[CappedGlossaryTermScoreModifier]
    trace: list[str]
    floor: float
    ceiling: float

    def run(self, item: CappedGlossaryTermScore) -> float:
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

    def evaluate_all(self, items: list[CappedGlossaryTermScore]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.run(item)
        return results


def default_capped_glossary_term_score_engine(flags: Registry) -> CappedGlossaryTermScoreEngine:
    return CappedGlossaryTermScoreEngine(
        steps=[CappedGlossaryTermScoreUpdatedAtOffsetAdjuster(weight=1.81), MinimumCappedGlossaryTermScoreAdjuster(minimum=39.7), RoundingCappedGlossaryTermScoreAdjuster(step=0.5), LocaleCappedGlossaryTermScoreAdjuster(factors={"central": 1.1}), FlaggedCappedGlossaryTermScoreAdjuster(flags=flags, flag="capped-glossary-term-score-regional", percent=0.1)],
        trace=[],
        floor=2.6,
        ceiling=27624.6,
    )


@dataclass
class CappedGlossaryTermScoreView:
    """How screens and exports show a capped glossary term score."""

    code: str
    title: str
    updated_at: str
    timezone: str
    locale: str
    status_label: str


def to_capped_glossary_term_score_view(item: CappedGlossaryTermScore) -> CappedGlossaryTermScoreView:
    return CappedGlossaryTermScoreView(
        code=truncate(item.code, 64),
        title=truncate(item.title, 40),
        updated_at=str(item.updated_at),
        timezone=truncate(item.timezone, 40),
        locale=truncate(item.locale, 40),
        status_label=f"{item.status}".upper(),
    )


def to_capped_glossary_term_score_views(items: list[CappedGlossaryTermScore]) -> list[CappedGlossaryTermScoreView]:
    views: list[CappedGlossaryTermScoreView] = []
    for item in items:
        views.append(to_capped_glossary_term_score_view(item))
    return views


def sum_capped_glossary_term_score_view(view: CappedGlossaryTermScoreView) -> float:
    parsed_updated_at = int(view.updated_at)
    return float(parsed_updated_at)


@dataclass
class CappedGlossaryTermScoreReport:
    """Totals of capped glossary term scores by locale."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["locale", "count", "total", "share"])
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


def build_capped_glossary_term_score_report(
    title: str,
    items: list[CappedGlossaryTermScore],
    clock: Clock,
) -> CappedGlossaryTermScoreReport:
    groups: dict[str, list[CappedGlossaryTermScore]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[CappedGlossaryTermScore] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.measured_value()), 2)
        counts[key] = len(members)
    return CappedGlossaryTermScoreReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class CappedGlossaryTermScoreDesk:
    """Moves capped glossary term scores through their life cycle and keeps a journal of what it did."""

    store: CappedGlossaryTermScoreStore
    validator: CappedGlossaryTermScoreValidator
    clock: Clock
    journal: list[str]
    engine: CappedGlossaryTermScoreEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def advance(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"capped glossary term score {code} not found")
        self.validator.require_valid(item)
        item.move_to(CappedGlossaryTermScoreStatus.VALIDATED)
        self.store.save(item)
        self._note(f"{code} is validated")

    def retire(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"capped glossary term score {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(CappedGlossaryTermScoreStatus.RETIRED)
        self.store.save(item)
        self._note(f"{code} is retired: {reason}")

    def evaluate(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"capped glossary term score {code} not found")
        result = self.engine.run(item)
        self._note(f"{code} evaluated at {result}")
        return result

    def scan(self, cutoff: int) -> int:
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


def new_capped_glossary_term_score_desk(
    store: CappedGlossaryTermScoreStore,
    clock: Clock,
    flags: Registry,
) -> CappedGlossaryTermScoreDesk:
    return CappedGlossaryTermScoreDesk(
        store=store,
        validator=default_capped_glossary_term_score_validator(),
        clock=clock,
        journal=[],
        engine=default_capped_glossary_term_score_engine(flags),
    )


def normalize_capped_glossary_term_score_code(code: str) -> str:
    """Puts a capped glossary term score code in its canonical CGTS- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("CGTS-"):
        return clean
    return f"CGTS-{clean.replace(' ', '-')}"


def capped_glossary_term_score_bucket(value: float) -> str:
    lower = round_to(value - 2.5, 5.0)
    return f"{lower}-{lower + 5.0}"


def capped_glossary_term_score_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 6678.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 6678.0:
            break
        spent += amount
        accepted += 1
    return accepted


def classify_capped_glossary_term_score(score: float) -> str:
    """Names the band a capped glossary term score score falls in."""
    if score < 61.9:
        return "elevated"
    if score < 74.5:
        return "watch"
    if score < 84.2:
        return "minimal"
    return "critical"


def summarize_scheduled_domain_checkpoints_for_score(items: list[ScheduledDomainCheckpoint]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.adjusted_volume()
    return totals


def derive_capped_glossary_term_scores_from_checkpoint(
    items: list[ScheduledDomainCheckpoint],
) -> list[CappedGlossaryTermScore]:
    out: list[CappedGlossaryTermScore] = []
    for item in items:
        derived = new_capped_glossary_term_score(item.code + "-draft", item.display_label())
        out.append(derived)
    return out


def match_capped_glossary_term_score(item: CappedGlossaryTermScore) -> str:
    return scheduled_domain_checkpoint_bucket(item.measured_value())


def summarize_weighted_glossary_term_proposals_for_score(
    items: list[WeightedGlossaryTermProposal],
) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.projected_volume()
    return totals


def derive_capped_glossary_term_scores_from_proposal(
    items: list[WeightedGlossaryTermProposal],
) -> list[CappedGlossaryTermScore]:
    out: list[CappedGlossaryTermScore] = []
    for item in items:
        derived = new_capped_glossary_term_score(item.code + "-plan", item.label())
        out.append(derived)
    return out


def allocate_capped_glossary_term_score(item: CappedGlossaryTermScore) -> str:
    return glossary_term_mapping_bucket(item.measured_value())

"""Tiered rule set preferences: the record, its validation rules, stores, calculation, views, reports, workflow,
policies, and what it derives from other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.quality.profile.agreement.adaptive_profile_record import adaptive_profile_record_weight
from acme_data.domains.quality.profile.agreement.legacy_profile_summary import LegacyProfileSummary
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp, clamp_float, percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class TieredRuleSetPreferenceStatus(StrEnum):
    """Where a tiered rule set preference is in its life cycle."""

    OPEN = "open"
    IN_REVIEW = "in_review"
    RESOLVED = "resolved"
    REOPENED = "reopened"
    ARCHIVED = "archived"


@dataclass
class TieredRuleSetPreference:
    """One tiered rule set preference, with what the planners need to act on it."""

    code: str
    title: str
    grace_days: int
    job_id: str
    score: float
    approved: bool
    reviewer: str
    status: TieredRuleSetPreferenceStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case TieredRuleSetPreferenceStatus.ARCHIVED:
                return True
        return False

    def can_move_to(self, next_: TieredRuleSetPreferenceStatus) -> bool:
        match self.status:
            case TieredRuleSetPreferenceStatus.OPEN:
                match next_:
                    case TieredRuleSetPreferenceStatus.REOPENED | TieredRuleSetPreferenceStatus.ARCHIVED:
                        return True
                return False
            case TieredRuleSetPreferenceStatus.IN_REVIEW:
                return next_ == TieredRuleSetPreferenceStatus.RESOLVED or next_ == TieredRuleSetPreferenceStatus.ARCHIVED
            case TieredRuleSetPreferenceStatus.RESOLVED:
                return next_ == TieredRuleSetPreferenceStatus.REOPENED or next_ == TieredRuleSetPreferenceStatus.ARCHIVED
            case TieredRuleSetPreferenceStatus.REOPENED:
                return next_ == TieredRuleSetPreferenceStatus.ARCHIVED
        return False

    def move_to(self, next_: TieredRuleSetPreferenceStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"tiered rule set preference {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code} ({self.title})"

    def net_value(self) -> float:
        return round(float(self.grace_days) - self.score, 2)

    def copy(self) -> TieredRuleSetPreference:
        return TieredRuleSetPreference(
            code=self.code,
            title=self.title,
            grace_days=self.grace_days,
            job_id=self.job_id,
            score=self.score,
            approved=self.approved,
            reviewer=self.reviewer,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.title)


def new_tiered_rule_set_preference(code: str, title: str) -> TieredRuleSetPreference:
    """Starts a tiered rule set preference in status open."""
    return TieredRuleSetPreference(
        code=code,
        title=title,
        grace_days=0,
        job_id="",
        score=0.0,
        approved=False,
        reviewer="",
        status=TieredRuleSetPreferenceStatus.OPEN,
    )


class TieredRuleSetPreferenceRule(Protocol):
    """A rule a tiered rule set preference must pass. Check returns its problems, or none."""

    def check(self, item: TieredRuleSetPreference) -> list[str]: ...


@dataclass
class TieredRuleSetPreferenceRequiredCodeRule:
    message: str

    def check(self, item: TieredRuleSetPreference) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class TieredRuleSetPreferenceRequiredJobIdRule:
    message: str

    def check(self, item: TieredRuleSetPreference) -> list[str]:
        if item.job_id.strip() == "":
            return [self.message]
        return []


@dataclass
class TieredRuleSetPreferenceApprovedGuardRule:
    limit: int

    def check(self, item: TieredRuleSetPreference) -> list[str]:
        if item.approved and item.grace_days > self.limit:
            return [f"grace days {item.grace_days} exceeds {self.limit} while approved"]
        return []


@dataclass
class TieredRuleSetPreferenceValidator:
    """Runs every rule of a tiered rule set preference."""

    rules: list[TieredRuleSetPreferenceRule]

    def validate(self, item: TieredRuleSetPreference) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: TieredRuleSetPreference) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[TieredRuleSetPreference]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_tiered_rule_set_preference_validator() -> TieredRuleSetPreferenceValidator:
    return TieredRuleSetPreferenceValidator(
        rules=[TieredRuleSetPreferenceRequiredCodeRule(message="tiered rule set preference needs this field"), TieredRuleSetPreferenceRequiredJobIdRule(message="tiered rule set preference needs a value"), TieredRuleSetPreferenceApprovedGuardRule(limit=32)],
    )


class TieredRuleSetPreferenceStore(Protocol):
    """Keeps tiered rule set preferences by code."""

    def find(self, code: str) -> TieredRuleSetPreference | None: ...

    def save(self, item: TieredRuleSetPreference) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[TieredRuleSetPreference]: ...


@dataclass
class MemoryTieredRuleSetPreferenceStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, TieredRuleSetPreference]
    order: list[str]

    def find(self, code: str) -> TieredRuleSetPreference | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: TieredRuleSetPreference) -> None:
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

    def list(self) -> list[TieredRuleSetPreference]:
        out: list[TieredRuleSetPreference] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_tiered_rule_set_preference_store() -> TieredRuleSetPreferenceStore:
    return MemoryTieredRuleSetPreferenceStore(items={}, order=[])


@dataclass
class CachedTieredRuleSetPreferenceStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryTieredRuleSetPreferenceStore
    entries: dict[str, TieredRuleSetPreference]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> TieredRuleSetPreference | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> TieredRuleSetPreference | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: TieredRuleSetPreference) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[TieredRuleSetPreference]:
        return self.inner.list()


def new_cached_tiered_rule_set_preference_store(
    inner: MemoryTieredRuleSetPreferenceStore,
    ttl: int,
    clock: Clock,
) -> TieredRuleSetPreferenceStore:
    return CachedTieredRuleSetPreferenceStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class TieredRuleSetPreferenceQuery:
    """Selects tiered rule set preferences. Empty fields match all."""

    title: str
    min_score: float
    statuses: list[str]
    limit: int

    def matches(self, item: TieredRuleSetPreference) -> bool:
        if self.title != "" and normalize(item.title) != normalize(self.title):
            return False
        if item.score < self.min_score:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[TieredRuleSetPreference]) -> list[TieredRuleSetPreference]:
        matched: list[TieredRuleSetPreference] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_tiered_rule_set_preferences(
    store: TieredRuleSetPreferenceStore,
    query: TieredRuleSetPreferenceQuery,
) -> list[TieredRuleSetPreference]:
    return query.apply(store.list())


class TieredRuleSetPreferenceModifier(Protocol):
    """One step of the tiered rule set preference calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: TieredRuleSetPreference, value: float) -> float: ...


@dataclass
class CapTieredRuleSetPreferenceAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: TieredRuleSetPreference, value: float) -> float:
        return min(value, self.cap)


@dataclass
class RoundingTieredRuleSetPreferenceAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: TieredRuleSetPreference, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class TieredTieredRuleSetPreferenceAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: TieredRuleSetPreference, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class PercentTieredRuleSetPreferenceAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: TieredRuleSetPreference, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class FlaggedTieredRuleSetPreferenceAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: TieredRuleSetPreference, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class TieredRuleSetPreferenceScoreOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus score times {self.weight}"

    def adjust(self, item: TieredRuleSetPreference, value: float) -> float:
        return value + item.score * self.weight


@dataclass
class TieredRuleSetPreferenceEngine:
    """Runs the tiered rule set preference steps in order and keeps a trace of each."""

    steps: list[TieredRuleSetPreferenceModifier]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: TieredRuleSetPreference) -> float:
        current = item.net_value()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[TieredRuleSetPreference]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_tiered_rule_set_preference_engine(flags: Registry) -> TieredRuleSetPreferenceEngine:
    return TieredRuleSetPreferenceEngine(
        steps=[CapTieredRuleSetPreferenceAdjuster(cap=28120.0), RoundingTieredRuleSetPreferenceAdjuster(step=0.1), TieredTieredRuleSetPreferenceAdjuster(bounds=[1390.0, 5637.0, 8095.0], rates=[0.82, 1.2, 0.99]), PercentTieredRuleSetPreferenceAdjuster(percent=10.1), FlaggedTieredRuleSetPreferenceAdjuster(flags=flags, flag="tiered-rule-set-preference-seasonal", percent=-4.9), TieredRuleSetPreferenceScoreOffsetAdjuster(weight=0.85)],
        trace=[],
        floor=0.6,
        ceiling=85228.7,
    )


@dataclass
class TieredRuleSetPreferenceView:
    """How screens and exports show a tiered rule set preference."""

    code_text: str
    title_text: str
    grace_days: str
    job_id: str
    score_text: str
    approved: str
    reviewer: str
    status_label: str


def to_tiered_rule_set_preference_view(item: TieredRuleSetPreference) -> TieredRuleSetPreferenceView:
    return TieredRuleSetPreferenceView(
        code_text=item.code,
        title_text=item.title,
        grace_days=str(item.grace_days),
        job_id=item.job_id,
        score_text=format(item.score, ".2f"),
        approved=f"{item.approved}",
        reviewer=truncate(item.reviewer, 80),
        status_label=f"{item.status}".upper(),
    )


def to_tiered_rule_set_preference_views(items: list[TieredRuleSetPreference]) -> list[TieredRuleSetPreferenceView]:
    views: list[TieredRuleSetPreferenceView] = []
    for item in items:
        views.append(to_tiered_rule_set_preference_view(item))
    return views


def sum_tiered_rule_set_preference_view(view: TieredRuleSetPreferenceView) -> float:
    parsed_grace_days = int(view.grace_days)
    parsed_score = float(view.score_text)
    return float(parsed_grace_days) + parsed_score


@dataclass
class TieredRuleSetPreferenceReport:
    """Totals of tiered rule set preferences by title."""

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


def build_tiered_rule_set_preference_report(
    title: str,
    items: list[TieredRuleSetPreference],
    clock: Clock,
) -> TieredRuleSetPreferenceReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        # Closed records count too.
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.net_value()
        counts[key] = counts.get(key, 0) + 1
    return TieredRuleSetPreferenceReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class TieredRuleSetPreferenceWorkflow:
    """Moves tiered rule set preferences through their life cycle and keeps a journal of what it did."""

    store: TieredRuleSetPreferenceStore
    validator: TieredRuleSetPreferenceValidator
    clock: Clock
    journal: list[str]
    engine: TieredRuleSetPreferenceEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def advance(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"tiered rule set preference {code} not found")
        self.validator.require_valid(item)
        item.move_to(TieredRuleSetPreferenceStatus.IN_REVIEW)
        self.store.save(item)
        self._note(f"{code} is in review")

    def finish(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"tiered rule set preference {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(TieredRuleSetPreferenceStatus.ARCHIVED)
        self.store.save(item)
        self._note(f"{code} is archived: {reason}")

    def score(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"tiered rule set preference {code} not found")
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


def new_tiered_rule_set_preference_workflow(
    store: TieredRuleSetPreferenceStore,
    clock: Clock,
    flags: Registry,
) -> TieredRuleSetPreferenceWorkflow:
    return TieredRuleSetPreferenceWorkflow(
        store=store,
        validator=default_tiered_rule_set_preference_validator(),
        clock=clock,
        journal=[],
        engine=default_tiered_rule_set_preference_engine(flags),
    )


def classify_tiered_rule_set_preference(score: float) -> str:
    """Names the band a tiered rule set preference score falls in."""
    if score < 57.2:
        return "medium"
    if score < 62.2:
        return "elevated"
    return "critical"


def normalize_tiered_rule_set_preference_code(code: str) -> str:
    """Puts a tiered rule set preference code in its canonical TRSP- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("TRSP-"):
        return clean
    return f"TRSP-{clean.replace(' ', '-')}"


def tiered_rule_set_preference_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 9)) * 2.59
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def tiered_rule_set_preference_bucket(value: float) -> str:
    lower = round_to(value - 12.5, 25.0)
    return f"{lower}-{lower + 25.0}"


def summarize_legacy_profile_summaries_for_preference(items: list[LegacyProfileSummary]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.projected_volume()
    return totals


def derive_tiered_rule_set_preferences_from_summary(
    items: list[LegacyProfileSummary],
) -> list[TieredRuleSetPreference]:
    out: list[TieredRuleSetPreference] = []
    for item in items:
        derived = new_tiered_rule_set_preference(item.code + "-copy", item.label())
        out.append(derived)
    return out


def summarize_tiered_rule_set_preference(item: TieredRuleSetPreference) -> float:
    return adaptive_profile_record_weight(5, True)

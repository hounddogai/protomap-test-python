"""Rule set reviews: the record, its validation rules, stores, calculation, views, reports, workflow, policies, and
what it derives from other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.quality.rule_set.set_bundle.capped_rule_set_threshold import (
    classify_capped_rule_set_threshold,
)
from acme_data.domains.quality.rule_set.set_bundle.fallback_rule_set_audit import FallbackRuleSetAudit
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class RuleSetReviewStatus(StrEnum):
    """Where a rule set review is in its life cycle."""

    OPEN = "open"
    IN_REVIEW = "in_review"
    RESOLVED = "resolved"
    REOPENED = "reopened"
    ARCHIVED = "archived"


@dataclass
class RuleSetReview:
    """A rule set review as the rule set team keeps it."""

    code: str
    title: str
    schema_version: int
    visible: bool
    job_id: str
    sequence: int
    tags: list[str]
    active: bool
    status: RuleSetReviewStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case RuleSetReviewStatus.ARCHIVED:
                return True
        return False

    def can_move_to(self, next_: RuleSetReviewStatus) -> bool:
        match self.status:
            case RuleSetReviewStatus.OPEN:
                match next_:
                    case RuleSetReviewStatus.IN_REVIEW:
                        return True
                return False
            case RuleSetReviewStatus.IN_REVIEW:
                return next_ == RuleSetReviewStatus.RESOLVED
            case RuleSetReviewStatus.RESOLVED:
                match next_:
                    case RuleSetReviewStatus.REOPENED | RuleSetReviewStatus.ARCHIVED:
                        return True
                return False
            case RuleSetReviewStatus.REOPENED:
                match next_:
                    case RuleSetReviewStatus.ARCHIVED:
                        return True
                return False
        return False

    def move_to(self, next_: RuleSetReviewStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"rule set review {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.schema_version += 1

    def label(self) -> str:
        return f"{self.code} / {self.title}"

    def has_tag(self, tag: str) -> bool:
        for candidate in self.tags:
            if normalize(candidate) == normalize(tag):
                return True
        return False

    def projected_volume(self) -> float:
        return round(float(self.sequence) * float(self.schema_version), 2)

    def copy(self) -> RuleSetReview:
        return RuleSetReview(
            code=self.code,
            title=self.title,
            schema_version=self.schema_version,
            visible=self.visible,
            job_id=self.job_id,
            sequence=self.sequence,
            tags=self.tags,
            active=self.active,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.title)


def new_rule_set_review(code: str, title: str) -> RuleSetReview:
    """Starts a rule set review in status open."""
    return RuleSetReview(
        code=code,
        title=title,
        schema_version=0,
        visible=False,
        job_id="",
        sequence=0,
        tags=[],
        active=False,
        status=RuleSetReviewStatus.OPEN,
    )


class RuleSetReviewRule(Protocol):
    """A rule a rule set review must pass. Check returns its problems, or none."""

    def check(self, item: RuleSetReview) -> list[str]: ...


@dataclass
class RuleSetReviewRequiredCodeRule:
    message: str

    def check(self, item: RuleSetReview) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class RuleSetReviewSchemaVersionRangeRule:
    min: int
    max: int

    def check(self, item: RuleSetReview) -> list[str]:
        value = item.schema_version
        problems: list[str] = []
        if value < self.min:
            problems.append(f"schema version {value} is below {self.min}")
        if value > self.max:
            problems.append(f"schema version {value} is above {self.max}")
        return problems


@dataclass
class RuleSetReviewSequenceRangeRule:
    min: int
    max: int

    def check(self, item: RuleSetReview) -> list[str]:
        value = item.sequence
        if value < self.min or value > self.max:
            return [f"sequence {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class RuleSetReviewRequiredJobIdRule:
    message: str

    def check(self, item: RuleSetReview) -> list[str]:
        if item.job_id.strip() == "":
            return [self.message]
        return []


@dataclass
class RuleSetReviewTagsLimitRule:
    max_count: int
    banned: list[str]

    def check(self, item: RuleSetReview) -> list[str]:
        problems: list[str] = []
        if len(item.tags) > self.max_count:
            problems.append(f"has {len(item.tags)} tags, at most {self.max_count} allowed")
        for tag in item.tags:
            if tag in self.banned:
                problems.append(f"tag {tag} is not allowed")
        return problems


@dataclass
class RuleSetReviewValidator:
    """Runs every rule of a rule set review."""

    rules: list[RuleSetReviewRule]

    def validate(self, item: RuleSetReview) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: RuleSetReview) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[RuleSetReview]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_rule_set_review_validator() -> RuleSetReviewValidator:
    return RuleSetReviewValidator(
        rules=[RuleSetReviewRequiredCodeRule(message="rule set review needs a value"), RuleSetReviewSchemaVersionRangeRule(min=32, max=3600), RuleSetReviewSequenceRangeRule(min=32, max=255), RuleSetReviewRequiredJobIdRule(message="rule set review needs a value"), RuleSetReviewTagsLimitRule(max_count=80, banned=[])],
    )


class RuleSetReviewStore(Protocol):
    """Keeps rule set reviews by code."""

    def find(self, code: str) -> RuleSetReview | None: ...

    def save(self, item: RuleSetReview) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[RuleSetReview]: ...


@dataclass
class MemoryRuleSetReviewStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, RuleSetReview]
    order: list[str]

    def find(self, code: str) -> RuleSetReview | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: RuleSetReview) -> None:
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

    def list(self) -> list[RuleSetReview]:
        out: list[RuleSetReview] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_rule_set_review_store() -> RuleSetReviewStore:
    return MemoryRuleSetReviewStore(items={}, order=[])


@dataclass
class CachedRuleSetReviewStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryRuleSetReviewStore
    entries: dict[str, RuleSetReview]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> RuleSetReview | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> RuleSetReview | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: RuleSetReview) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[RuleSetReview]:
        return self.inner.list()


def new_cached_rule_set_review_store(inner: MemoryRuleSetReviewStore, ttl: int, clock: Clock) -> RuleSetReviewStore:
    return CachedRuleSetReviewStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class RuleSetReviewQuery:
    """Selects rule set reviews. Empty fields match all."""

    title: str
    min_sequence: int
    statuses: list[str]
    limit: int

    def matches(self, item: RuleSetReview) -> bool:
        if self.title != "" and normalize(item.title) != normalize(self.title):
            return False
        if item.sequence < self.min_sequence:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[RuleSetReview]) -> list[RuleSetReview]:
        matched: list[RuleSetReview] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_rule_set_reviews(store: RuleSetReviewStore, query: RuleSetReviewQuery) -> list[RuleSetReview]:
    return query.apply(store.list())


class RuleSetReviewStep(Protocol):
    """One step of the rule set review calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: RuleSetReview, value: float) -> float: ...


@dataclass
class CapRuleSetReviewAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: RuleSetReview, value: float) -> float:
        return min(value, self.cap)


@dataclass
class TitleRuleSetReviewAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by title"

    def adjust(self, item: RuleSetReview, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class FlaggedRuleSetReviewAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: RuleSetReview, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class RoundingRuleSetReviewAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: RuleSetReview, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class MinimumRuleSetReviewAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: RuleSetReview, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class RuleSetReviewEngine:
    """Runs the rule set review steps in order and keeps a trace of each."""

    steps: list[RuleSetReviewStep]
    trace: list[str]
    floor: float
    ceiling: float

    def run(self, item: RuleSetReview) -> float:
        current = item.projected_volume()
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

    def evaluate_all(self, items: list[RuleSetReview]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.run(item)
        return results


def default_rule_set_review_engine(flags: Registry) -> RuleSetReviewEngine:
    return RuleSetReviewEngine(
        steps=[CapRuleSetReviewAdjuster(cap=24786.0), TitleRuleSetReviewAdjuster(factors={"west": 0.78}), FlaggedRuleSetReviewAdjuster(flags=flags, flag="rule-set-review-tiered", percent=7.9), RoundingRuleSetReviewAdjuster(step=0.1), MinimumRuleSetReviewAdjuster(minimum=7.7)],
        trace=[],
        floor=1.4,
        ceiling=31478.2,
    )


@dataclass
class RuleSetReviewView:
    """How screens and exports show a rule set review."""

    code: str
    title: str
    schema_version: str
    visible_text: str
    job_id_text: str
    sequence: str
    active: str
    status_label: str


def to_rule_set_review_view(item: RuleSetReview) -> RuleSetReviewView:
    return RuleSetReviewView(
        code=truncate(item.code, 120),
        title=item.title,
        schema_version=str(item.schema_version),
        visible_text=f"{item.visible}",
        job_id_text=truncate(item.job_id, 40),
        sequence=str(item.sequence),
        active=f"{item.active}",
        status_label=f"{item.status}".upper(),
    )


def to_rule_set_review_views(items: list[RuleSetReview]) -> list[RuleSetReviewView]:
    views: list[RuleSetReviewView] = []
    for item in items:
        views.append(to_rule_set_review_view(item))
    return views


def sum_rule_set_review_view(view: RuleSetReviewView) -> float:
    parsed_schema_version = int(view.schema_version)
    parsed_sequence = int(view.sequence)
    return float(parsed_schema_version) + float(parsed_sequence)


@dataclass
class RuleSetReviewReport:
    """Totals of rule set reviews by title."""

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


def build_rule_set_review_report(title: str, items: list[RuleSetReview], clock: Clock) -> RuleSetReviewReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        # Closed records count too.
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.projected_volume()
        counts[key] = counts.get(key, 0) + 1
    return RuleSetReviewReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class RuleSetReviewManager:
    """Moves rule set reviews through their life cycle and keeps a journal of what it did."""

    store: RuleSetReviewStore
    validator: RuleSetReviewValidator
    clock: Clock
    journal: list[str]
    engine: RuleSetReviewEngine

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def advance(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"rule set review {code} not found")
        self.validator.require_valid(item)
        item.move_to(RuleSetReviewStatus.IN_REVIEW)
        self.store.save(item)
        self._note(f"{code} is in review")

    def settle(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"rule set review {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(RuleSetReviewStatus.ARCHIVED)
        self.store.save(item)
        self._note(f"{code} is archived: {reason}")

    def score(self, code: str) -> float:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"rule set review {code} not found")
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


def new_rule_set_review_manager(store: RuleSetReviewStore, clock: Clock, flags: Registry) -> RuleSetReviewManager:
    return RuleSetReviewManager(
        store=store,
        validator=default_rule_set_review_validator(),
        clock=clock,
        journal=[],
        engine=default_rule_set_review_engine(flags),
    )


def normalize_rule_set_review_code(code: str) -> str:
    """Puts a rule set review code in its canonical RSR- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("RSR-"):
        return clean
    return f"RSR-{clean.replace(' ', '-')}"


def classify_rule_set_review(score: float) -> str:
    """Names the band a rule set review score falls in."""
    if score < 36.9:
        return "low"
    if score < 37.6:
        return "watch"
    if score < 58.7:
        return "critical"
    if score < 83.8:
        return "medium"
    return "high"


def rule_set_review_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 89585.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 89585.0:
            break
        spent += amount
        accepted += 1
    return accepted


def summarize_fallback_rule_set_audits_for_review(items: list[FallbackRuleSetAudit]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.projected_volume()
    return totals


def derive_rule_set_reviews_from_audit(items: list[FallbackRuleSetAudit]) -> list[RuleSetReview]:
    out: list[RuleSetReview] = []
    for item in items:
        derived = new_rule_set_review(item.code + "-plan", item.label())
        out.append(derived)
    return out


def score_rule_set_review(item: RuleSetReview) -> str:
    return classify_capped_rule_set_threshold(item.projected_volume())

"""Checks what the agent is told. Whether a model obeys is measured in the evaluation."""

from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import pytest

from factories import CONFIG
from ringwell.agent.prompt import build_greeting, build_instructions
from ringwell.config import BusinessConfig, load_configs

BUSINESSES = load_configs(Path(__file__).parents[2] / "businesses")
# 14:00 in London, and the morning of Friday, February 26 in every demo business.
NOW = datetime(2027, 2, 26, 14, tzinfo=UTC)

every_business = pytest.mark.parametrize(
    "config", BUSINESSES, ids=lambda config: config.business.slug
)


def make_config(**changes: Any) -> BusinessConfig:
    return BusinessConfig.model_validate(CONFIG | changes)


def with_policies(**changes: Any) -> str:
    return build_instructions(make_config(policies=CONFIG["policies"] | changes), NOW)


@every_business
def test_greeting_always_says_it_is_an_ai_and_transcribed(config: BusinessConfig):
    greeting = build_greeting(config)

    assert "AI assistant" in greeting
    assert "transcribed" in greeting
    assert greeting.endswith(config.business.greeting)


@every_business
def test_instructions_include_everything_the_business_wrote(config: BusinessConfig):
    instructions = build_instructions(config, NOW)

    expected = [config.business.name, config.business.tone, config.business.timezone]
    expected += [text for faq in config.faqs for text in (faq.question, faq.answer)]
    expected += [text for field in config.booking_fields for text in (field.label, field.question)]
    expected += [option for field in config.booking_fields for option in field.options or []]
    expected += config.handoff_rules + config.forbidden_topics
    assert [text for text in expected if text not in instructions] == []


@every_business
def test_instructions_never_mention_another_business(config: BusinessConfig):
    instructions = build_instructions(config, NOW)

    others = [other.business.name for other in BUSINESSES if other is not config]
    assert len(others) >= 2
    assert not any(name in instructions for name in others)


@every_business
def test_shared_rules_are_the_same_for_every_business(config: BusinessConfig):
    instructions = build_instructions(config, NOW)

    for rule in (
        "one or two short sentences",
        "Never guess or invent",
        "only after a clear yes",
        "full name and phone number",
        "local emergency services",
        "medical, legal or financial advice",
    ):
        assert rule in instructions


def test_date_and_time_are_local_to_the_business():
    # Already Monday in UTC, but still Sunday evening in Chicago.
    instructions = build_instructions(make_config(), datetime(2027, 3, 1, 3, 30, tzinfo=UTC))

    assert "9:30 PM on Sunday, February 28, 2027" in instructions
    assert "Dates from today: Sun Feb 28; Mon Mar 1;" in instructions


def test_listed_dates_are_correct_when_the_clocks_change():
    # Clocks in Chicago go forward on March 14.
    now = datetime(2027, 3, 13, 18, tzinfo=UTC)

    assert "Sat Mar 13; Sun Mar 14; Mon Mar 15;" in build_instructions(make_config(), now)


def test_time_without_a_timezone_is_refused():
    with pytest.raises(ValueError, match="must include a timezone"):
        build_instructions(make_config(), datetime(2027, 3, 1, 9))


def test_hours_show_breaks_and_closed_days():
    instructions = build_instructions(make_config(), NOW)

    assert "- Monday: 9:00 AM to 12:00 PM and 1:00 PM to 3:00 PM\n" in instructions
    assert "- Wednesday: closed\n" in instructions


def test_past_holidays_are_left_out():
    assert "Monday, March 8, 2027: Founders Day" in build_instructions(make_config(), NOW)

    later = build_instructions(make_config(), NOW + timedelta(days=30))
    assert "Founders Day" not in later
    assert "Closed on these dates" not in later


def test_policies_are_explained_in_words():
    instructions = with_policies(minimum_notice_minutes=90, max_days_ahead=30)

    assert "at least 90 minutes of notice" in instructions
    assert "The last day that can be booked is Sunday, March 28, 2027." in instructions
    assert "less than 24 hours before they start" in instructions


@pytest.mark.parametrize("changes", [{"late_change": "allow"}, {"cancellation_window_hours": 0}])
def test_late_changes_are_allowed_when_the_business_allows_them(changes: dict[str, Any]):
    instructions = with_policies(**changes)

    assert "can be changed or cancelled until they start" in instructions
    assert "cannot be changed" not in instructions


def test_group_size_is_asked_before_looking_for_times():
    size = {"key": "size", "label": "Size", "type": "integer", "required": True, "question": "?"}

    hint = "You need this before looking for open times."
    matching = make_config(booking_fields=[size | {"matches_capacity": True}])
    assert hint in build_instructions(matching, NOW)
    assert hint not in build_instructions(make_config(booking_fields=[size]), NOW)


def test_sections_without_content_are_left_out():
    instructions = build_instructions(make_config(holidays=[]), NOW)

    for title in ("Closed on these dates", "Common questions", "Never discuss or provide"):
        assert title not in instructions
    assert "None" not in instructions

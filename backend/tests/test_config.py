"""Checks that good configs load and bad ones are rejected with a useful message."""

import subprocess
import sys
from datetime import date, time
from decimal import Decimal
from pathlib import Path

import pytest

from ringwell.config import ConfigError, load_config, load_configs

VALID = """\
schema_version: 1
business:
  slug: example-studio
  name: Example Studio
  greeting: Thanks for calling.
  tone: friendly
  timezone: America/Chicago
  currency: USD
  phone_region: US
hours:
  monday: [{open: 09:00, close: 12:00}, {open: "13:00", close: "17:30"}]
  tuesday: [{open: 10:00, close: 18:00}]
holidays:
  - {date: 2027-01-01, name: New Year's Day}
services:
  - key: basic
    name: Basic
    duration_minutes: 45
    price: {type: fixed, amount: 55.10}
  - key: custom
    name: Custom
    duration_minutes: 60
    buffer_minutes: 15
    price: {type: on_request}
resources:
  - key: one
    name: One
    type: anything at all
    hours: inherit
    services: [basic, custom]
  - key: two
    name: Two
    type: room
    capacity: 6
    hours:
      tuesday: [{open: 12:00, close: 18:00}]
    services: [basic]
booking_fields:
  - key: group_size
    label: Group size
    type: integer
    required: true
    question: How many people?
    matches_capacity: true
policies:
  minimum_notice_minutes: 60
  cancellation_window_hours: 24
  max_days_ahead: 30
faqs:
  - question: Is there parking?
    answer: Yes.
"""


def write(folder: Path, text: str, name: str = "business.yaml") -> Path:
    path = folder / name
    path.write_text(text)
    return path


def problems_after(folder: Path, old: str, new: str) -> list[str]:
    """Make one change to the valid config and return the problems it causes."""
    assert VALID.count(old) == 1, f"{old!r} must appear exactly once"
    with pytest.raises(ConfigError) as caught:
        load_config(write(folder, VALID.replace(old, new)))
    return caught.value.problems


def test_valid_config_loads_with_the_right_values(tmp_path: Path):
    config = load_config(write(tmp_path, VALID))

    assert [period.open for period in config.hours.monday] == [time(9), time(13)]
    assert config.hours.sunday == []
    assert config.holidays[0].date == date(2027, 1, 1)
    assert config.services[0].price.amount == Decimal("55.10")
    assert config.services[0].buffer_minutes == 0
    assert config.resources[0].hours is None
    assert config.resources[1].type == "room"
    assert config.policies.late_change == "handoff"


@pytest.mark.parametrize(
    ("old", "new", "expected"),
    [
        ("  tone: friendly\n", "", "business.tone: This field is required"),
        ("buffer_minutes", "bufer_minutes", "services[1].bufer_minutes: Unknown field"),
        ("tone: friendly", "tone: '  '", "business.tone: String should have at least 1 character"),
        ("schema_version: 1", "schema_version: 2", "schema_version: Input should be 1"),
        ("America/Chicago", "Chicago", "business.timezone: 'Chicago' is not a known timezone"),
        ("example-studio", "Example Studio", "business.slug: 'Example Studio' is not valid. Use"),
        ("USD", "dollars", "business.currency: 'dollars' is not valid. Use a"),
        ("phone_region: US", "phone_region: XX", "business.phone_region: 'XX' is not a known"),
        ("open: 10:00", "open: 25:00", "hours.tuesday[0].open: Use a 24-hour time"),
        ("open: 10:00", "open: 9am", "hours.tuesday[0].open: Use a 24-hour time"),
        ("open: 10:00", "open: 19:00", "hours.tuesday[0]: The opening time must be before"),
        ('open: "13:00"', 'open: "11:00"', "hours.monday: Opening periods overlap"),
        ("2027-01-01", "2027-02-30", "holidays[0].date: Input should be a valid date"),
        ("duration_minutes: 45", "duration_minutes: 0", "services[0].duration_minutes: Input"),
        ("55.10", "-5", "services[0].price.amount: Input should be greater than 0"),
        ("55.10", "55.105", "services[0].price.amount: Decimal input should have no more than 2"),
        (", amount: 55.10", "", "services[0].price: A 'fixed' price needs an amount"),
        (
            "{type: on_request}",
            "{type: on_request, amount: 5}",
            "services[1].price: A price of type 'on_request' cannot have an amount",
        ),
        ("capacity: 6", "capacity: 0", "resources[1].capacity: Input should be greater than"),
        ("hours: inherit", "hours: always", "resources[0].hours: Input should be"),
        ("type: integer", "type: number", "booking_fields[0].type: Input should be 'text'"),
        ("type: integer", "type: choice", "booking_fields[0]: A 'choice' field needs at least two"),
        ("required: true", "required: false", "booking_fields[0]: A field with matches_capacity"),
        ("max_days_ahead: 30", "max_days_ahead: 0", "policies.max_days_ahead: Input should be"),
        ("minimum_notice_minutes: 60", "minimum_notice_minutes: 43200", "policies: minimum_notice"),
    ],
)
def test_bad_values_name_the_field_and_the_reason(
    tmp_path: Path, old: str, new: str, expected: str
):
    problems = problems_after(tmp_path, old, new)

    assert len(problems) == 1
    assert problems[0].startswith(expected)


@pytest.mark.parametrize(
    ("old", "new", "expected"),
    [
        (
            "services: [basic]",
            "services: [basic, missing]",
            "resources[1].services: There is no service called 'missing'",
        ),
        ("[basic, custom]", "[basic]", "services[1]: No resource offers 'custom'"),
        ("key: two", "key: one", "resources: 'one' is used more than once"),
        (
            "open: 12:00, close: 18:00",
            "open: 09:00, close: 18:00",
            "resources[1].hours.tuesday: 09:00 to 18:00 is outside the business opening hours",
        ),
        (
            "duration_minutes: 60",
            "duration_minutes: 500",
            "services[1].duration_minutes: 500 minutes does not fit in any opening period "
            + "of a resource that offers it. The longest is 480 minutes",
        ),
    ],
)
def test_sections_must_agree_with_each_other(tmp_path: Path, old: str, new: str, expected: str):
    assert problems_after(tmp_path, old, new) == [expected]


def test_every_problem_is_reported_at_once(tmp_path: Path):
    text = VALID.replace("USD", "dollars").replace("capacity: 6", "capacity: 0")
    path = write(tmp_path, text)

    with pytest.raises(ConfigError) as caught:
        load_config(path)

    message = str(caught.value)
    assert message.startswith(f"{path}: 2 problems\n")
    assert "business.currency" in message
    assert "resources[1].capacity" in message


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("", "The file must contain named sections"),
        ("- a\n- b\n", "The file must contain named sections"),
        ("business: [\n", "The file is not valid YAML on line 2"),
        ("a: 1\nb: 2\na: 3\n", "The file is not valid YAML on line 3: 'a' appears more than once"),
        ("a: !!python/name:os.system ''\n", "The file is not valid YAML on line 1"),
    ],
)
def test_unreadable_yaml_is_explained(tmp_path: Path, text: str, expected: str):
    with pytest.raises(ConfigError) as caught:
        load_config(write(tmp_path, text))

    assert caught.value.problems[0].startswith(expected)


def test_missing_file_is_explained(tmp_path: Path):
    with pytest.raises(ConfigError, match="Could not read the file"):
        load_config(tmp_path / "missing.yaml")


def test_folder_loads_every_file(tmp_path: Path):
    write(tmp_path, VALID, "a.yaml")
    write(tmp_path, VALID.replace("example-studio", "second-studio"), "b.yml")

    slugs = [config.business.slug for config in load_configs(tmp_path)]

    assert slugs == ["example-studio", "second-studio"]


def test_two_businesses_cannot_share_a_slug(tmp_path: Path):
    write(tmp_path, VALID, "a.yaml")
    write(tmp_path, VALID, "b.yaml")

    with pytest.raises(ConfigError, match="'example-studio' is already used in a.yaml"):
        load_configs(tmp_path)


def test_empty_folder_is_an_error(tmp_path: Path):
    with pytest.raises(ConfigError, match="No .yaml files found"):
        load_configs(tmp_path)


def test_command_line_check(tmp_path: Path):
    def check(path: Path) -> subprocess.CompletedProcess[str]:
        return subprocess.run(
            [sys.executable, "-m", "ringwell.config", str(path)],
            capture_output=True,
            text=True,
            check=False,
        )

    good = check(write(tmp_path, VALID, "good.yaml"))
    bad = check(write(tmp_path, VALID.replace("USD", "dollars"), "bad.yaml"))

    assert (good.returncode, bad.returncode) == (0, 1)
    assert "valid (Example Studio)" in good.stdout
    assert "business.currency" in bad.stderr

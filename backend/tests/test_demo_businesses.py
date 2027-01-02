"""Checks the config files in businesses/, and that the code knows nothing about them."""

import ast
from pathlib import Path

import pytest

import ringwell
from ringwell.config import BusinessConfig, load_config, load_configs

PACKAGE = Path(ringwell.__file__).parent
BUSINESSES = PACKAGE.parents[1] / "businesses"
WEB_APP = PACKAGE.parents[1] / "frontend"
CONFIG_FILES = sorted(BUSINESSES.glob("*.y*ml"))


@pytest.fixture(scope="module")
def configs() -> dict[str, BusinessConfig]:
    return {config.business.slug: config for config in load_configs(BUSINESSES)}


@pytest.mark.parametrize("path", CONFIG_FILES, ids=lambda path: path.stem)
def test_file_is_valid_and_named_after_its_slug(path: Path):
    assert load_config(path).business.slug == path.stem


def test_all_three_demo_businesses_are_present(configs: dict[str, BusinessConfig]):
    assert {"juniper-salon", "copper-fig", "ninefold-repair"} <= configs.keys()


def test_salon_books_a_staff_member(configs: dict[str, BusinessConfig]):
    salon = configs["juniper-salon"]

    assert {resource.type for resource in salon.resources} == {"staff"}
    assert not any(field.matches_capacity for field in salon.booking_fields)


def test_restaurant_books_a_table_that_fits_the_party(configs: dict[str, BusinessConfig]):
    restaurant = configs["copper-fig"]
    [size_field] = [field for field in restaurant.booking_fields if field.matches_capacity]

    assert {resource.type for resource in restaurant.resources} == {"table"}
    assert size_field.key == "party_size"
    assert sorted(resource.capacity for resource in restaurant.resources) == [2, 2, 4, 4, 8]


def test_home_repair_books_a_technician_and_needs_an_address(configs: dict[str, BusinessConfig]):
    repair = configs["ninefold-repair"]
    required = {field.key for field in repair.booking_fields if field.required}

    assert {resource.type for resource in repair.resources} == {"technician"}
    assert "address" in required


def test_code_does_not_mention_any_business(configs: dict[str, BusinessConfig]):
    """Design rule 1: behavior comes from config, never from a business name or type.

    Names are searched for anywhere in the code. Shorter words such as "table" have
    other meanings, so they are only rejected as a complete string, as in
    `if resource.type == "table"`.
    """
    names = {"salon", "restaurant", "home repair"}
    exact_values: set[str] = set()
    for config in configs.values():
        names |= {config.business.name.casefold(), config.business.slug}
        for item in (*config.services, *config.resources):
            exact_values |= {item.key, item.name.casefold()}
        exact_values |= {resource.type.casefold() for resource in config.resources}

    found = []
    for path in PACKAGE.rglob("*.py"):
        source = path.read_text()
        found += [f"{path.name}: {name}" for name in names if name in source.casefold()]
        found += [
            f"{path.name}:{node.lineno}: {node.value}"
            for node in ast.walk(ast.parse(source))
            if isinstance(node, ast.Constant)
            and isinstance(node.value, str)
            and node.value.casefold() in exact_values
        ]

    web = [
        path
        for folder in ("app", "components", "lib")
        for path in (WEB_APP / folder).rglob("*.ts*")
    ]
    assert web, "The web app's code was not found"
    for path in web:
        source = path.read_text().casefold()
        found += [f"{path.name}: {name}" for name in names if name in source]

    assert not found

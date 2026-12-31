"""Reads business config files and turns every problem into a clear message."""

import re
from collections.abc import Hashable
from pathlib import Path
from typing import Any, ClassVar

import yaml
from pydantic import ValidationError

from ringwell.config.schema import BusinessConfig

FRIENDLY_MESSAGES = {
    "missing": "This field is required",
    "extra_forbidden": "Unknown field. Check the spelling",
}


class ConfigError(Exception):
    """A config that cannot be used. The message lists every problem found."""

    def __init__(self, source: Path, problems: list[str]) -> None:
        self.source = source
        self.problems = problems
        count = "1 problem" if len(problems) == 1 else f"{len(problems)} problems"
        super().__init__("\n".join([f"{source}: {count}", *(f"  - {p}" for p in problems)]))


class _ConfigYamlLoader(yaml.SafeLoader):
    """SafeLoader without YAML's surprises.

    Standard YAML 1.1 reads 10:30 as the number 630 and keeps only the last of two
    repeated keys. Here, times and dates stay as text for the schema to check, and a
    repeated key is an error.
    """

    yaml_implicit_resolvers: ClassVar = {
        first: [
            (tag, pattern)
            for tag, pattern in resolvers
            if tag not in ("tag:yaml.org,2002:int", "tag:yaml.org,2002:timestamp")
        ]
        for first, resolvers in yaml.SafeLoader.yaml_implicit_resolvers.items()
    }

    def construct_mapping(self, node: yaml.MappingNode, deep: bool = False) -> dict[Any, Any]:
        seen: set[Hashable] = set()
        for key_node, _ in node.value:
            key = self.construct_object(key_node, deep=True)
            if not isinstance(key, Hashable):
                continue  # SafeLoader reports this itself.
            if key in seen:
                raise yaml.constructor.ConstructorError(
                    None, None, f"'{key}' appears more than once", key_node.start_mark
                )
            seen.add(key)
        return super().construct_mapping(node, deep)


_ConfigYamlLoader.add_implicit_resolver(
    "tag:yaml.org,2002:int", re.compile(r"^[-+]?(0|[1-9][0-9]*)$"), list("-+0123456789")
)


def load_config(path: Path) -> BusinessConfig:
    """Read and check one config file. Raises ConfigError if anything is wrong."""
    try:
        content = yaml.load(path.read_text(encoding="utf-8"), Loader=_ConfigYamlLoader)
    except (OSError, UnicodeDecodeError) as error:
        raise ConfigError(path, [f"Could not read the file: {error}"]) from error
    except yaml.YAMLError as error:
        raise ConfigError(path, [_describe_yaml_error(error)]) from error

    if not isinstance(content, dict):
        raise ConfigError(path, ["The file must contain named sections, such as 'business:'"])
    try:
        return BusinessConfig.model_validate(content)
    except ValidationError as error:
        raise ConfigError(path, _describe_validation_error(error)) from error


def load_configs(directory: Path) -> list[BusinessConfig]:
    """Read every config file in a folder. Each business needs its own slug."""
    paths = sorted(path for path in directory.glob("*") if path.suffix in (".yaml", ".yml"))
    if not paths:
        raise ConfigError(directory, ["No .yaml files found"])

    configs: list[BusinessConfig] = []
    path_by_slug: dict[str, Path] = {}
    for path in paths:
        config = load_config(path)
        slug = config.business.slug
        if slug in path_by_slug:
            raise ConfigError(
                path, [f"business.slug: '{slug}' is already used in {path_by_slug[slug].name}"]
            )
        path_by_slug[slug] = path
        configs.append(config)
    return configs


def _describe_yaml_error(error: yaml.YAMLError) -> str:
    mark = getattr(error, "problem_mark", None)
    where = f" on line {mark.line + 1}" if mark else ""
    return f"The file is not valid YAML{where}: {getattr(error, 'problem', None) or error}"


def _describe_validation_error(error: ValidationError) -> list[str]:
    problems: list[str] = []
    for item in error.errors(include_url=False):
        if item["type"] == "config_sections_disagree":
            problems += [f"{place}: {message}" for place, message in item["ctx"]["problems"]]
            continue
        message = FRIENDLY_MESSAGES.get(item["type"], item["msg"]).removeprefix("Value error, ")
        problems.append(f"{_describe_location(item['loc'])}: {message}")
    return problems


def _describe_location(location: tuple[int | str, ...]) -> str:
    parts = (f"[{part}]" if isinstance(part, int) else f".{part}" for part in location)
    return "".join(parts).removeprefix(".")

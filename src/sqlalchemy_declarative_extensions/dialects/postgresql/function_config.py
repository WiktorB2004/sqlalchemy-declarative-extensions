"""Function/procedure-local configuration parameters, i.e. `SET name = value`.

PostgreSQL stores these in `pg_proc.proconfig` as `name=value` strings. The value is
stored essentially as written, except that elements of list-valued settings (such as
`search_path`) are double-quoted when they are not plain identifiers.
"""

from __future__ import annotations

import re
from typing import Dict, Mapping, Sequence, Tuple, Union

ConfigValue = Union[str, int, Sequence[str]]
NormalizedConfig = Dict[str, Union[str, Tuple[str, ...]]]

#: Settings whose value is a list of elements. Mirrors `variable_is_guc_list_quote`
#: in PostgreSQL's `pg_dump`, i.e. the settings marked `GUC_LIST_QUOTE`.
LIST_SETTINGS = frozenset(
    {
        "local_preload_libraries",
        "oauth_validator_libraries",
        "output_plugin_libraries",
        "search_path",
        "session_preload_libraries",
        "shared_preload_libraries",
        "temp_tablespaces",
        "unix_socket_directories",
    }
)

_name_regex = re.compile(r"^[a-z_][a-z0-9_$]*(\.[a-z_][a-z0-9_$]*)*$")


def normalize_config(
    config: Mapping[str, ConfigValue] | None,
) -> NormalizedConfig | None:
    """Normalize declared (or already normalized) settings for comparison.

    Names are lowercased, since postgres treats them case-insensitively. Values are
    plain: a string (or number) is a single value, a sequence is a list of elements. The values
    of list-valued settings become tuples; all other values become strings.
    """
    if not config:
        return None

    result: NormalizedConfig = {}
    for raw_name, value in config.items():
        name = raw_name.lower()
        if not _name_regex.match(name):
            raise ValueError(f"Invalid configuration parameter name: {raw_name!r}")

        if name in LIST_SETTINGS:
            result[name] = _normalize_list_value(name, value)
        else:
            result[name] = _normalize_scalar_value(name, value)

    return dict(sorted(result.items()))


def _normalize_list_value(name: str, value: ConfigValue) -> tuple[str, ...]:
    if not isinstance(value, Sequence):
        return (str(value),)

    if isinstance(value, str):
        if "," in value:
            raise ValueError(
                f"`{name}` takes a list of elements: use e.g. "
                f'["pg_catalog", "pg_temp"] rather than "pg_catalog, pg_temp". '
                f"A string is treated as a single element."
            )
        return (value,)

    elements = tuple(str(element) for element in value)
    if not elements:
        raise ValueError(f'`{name}` requires at least one element; use [""] for empty.')
    return elements


def _normalize_scalar_value(name: str, value: ConfigValue) -> str:
    if isinstance(value, str):
        return value

    if not isinstance(value, Sequence):
        return str(value)

    if len(value) != 1:
        raise ValueError(f"`{name}` takes a single value, got {value!r}.")
    return str(value[0])


def config_to_sql(config: Mapping[str, ConfigValue] | None) -> list[str]:
    """Render `SET` clauses, each element as a string literal (as `pg_dump` does)."""
    normalized = normalize_config(config)
    if not normalized:
        return []

    clauses = []
    for name, value in normalized.items():
        elements = (value,) if isinstance(value, str) else value
        rendered = ", ".join(_quote_literal(e) for e in elements)
        clauses.append(f"SET {name} = {rendered}")
    return clauses


def _quote_literal(value: str) -> str:
    escaped = value.replace("'", "''")
    return f"'{escaped}'"


def parse_proconfig(proconfig: Sequence[str] | None) -> NormalizedConfig | None:
    """Parse reflected `pg_proc.proconfig` entries into normalized settings."""
    if not proconfig:
        return None

    result: dict[str, ConfigValue] = {}
    for entry in proconfig:
        name, _, value = entry.partition("=")
        name = name.lower()
        result[name] = split_list_value(value) if name in LIST_SETTINGS else value

    return normalize_config(result)


def split_list_value(value: str) -> tuple[str, ...]:
    """Split a stored list value like `"$user", public` into its elements.

    Mirrors `SplitGUCList`: elements are comma separated, surrounding whitespace is
    ignored, and double-quoted elements may contain commas and `""` escapes.
    """
    elements = []
    index = 0
    length = len(value)
    while True:
        while index < length and value[index].isspace():
            index += 1

        if index < length and value[index] == '"':
            index += 1
            parts = []
            while True:
                end = value.find('"', index)
                if end == -1:
                    raise ValueError(f"Unterminated quoted element in {value!r}")
                parts.append(value[index:end])
                index = end + 1
                if index < length and value[index] == '"':
                    parts.append('"')
                    index += 1
                    continue
                break
            elements.append("".join(parts))
        else:
            end = value.find(",", index)
            if end == -1:
                end = length
            elements.append(value[index:end].rstrip())
            index = end

        while index < length and value[index].isspace():
            index += 1

        if index >= length:
            return tuple(elements)

        if value[index] != ",":
            raise ValueError(f"Unexpected character in {value!r} at {index}")
        index += 1

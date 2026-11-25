"""Checks and builds OMOP cohort rules for the cohort builder.

This file grows over several commits. The full contract is in omop-poc-spec.md.
"""
import math
import re

from omop_domains import OMOP_DOMAINS

# fullmatch, not match: a pattern that ends with $ would also accept a name that ends
# with a new line.
SCHEMA_NAME_PATTERN = re.compile(r"[A-Za-z_][A-Za-z0-9_]{0,62}")

# These two limits must equal the limits in the frontend rule panel. There is no shared
# constant between Python and TypeScript, so a comment in each file points at the other.
MAX_RULES = 12
MAX_CONCEPT_IDS = 500

# OMOP concept IDs are 32-bit integers. A bigger number can never match a concept, and a number
# with thousands of digits makes Python's str() fail when the SQL is built.
LOWEST_CONCEPT_ID = -2_147_483_648
HIGHEST_CONCEPT_ID = 2_147_483_647

SPEC_KEYS = {"schema", "criteria"}
RULE_KEYS = {"domain", "concept_ids", "exclude", "value_min", "value_max"}

SCHEMA_NAME_MESSAGE = (
    "The schema name may use only letters, digits and underscores, "
    "and must start with a letter or underscore."
)
BAD_SHAPE_MESSAGE = "The cohort spec is not in the expected shape."
NO_RULES_MESSAGE = "Add at least one rule."
TOO_MANY_RULES_MESSAGE = f"Use at most {MAX_RULES} rules."
NO_CONCEPTS_MESSAGE = "Pick at least one item for every rule."
TOO_MANY_CONCEPTS_MESSAGE = f"Too many items picked in one rule. Use at most {MAX_CONCEPT_IDS}."
CONCEPT_NOT_WHOLE_NUMBER_MESSAGE = "Concept IDs must be whole numbers."
CONCEPT_OUT_OF_RANGE_MESSAGE = (
    f"Concept IDs must be between {LOWEST_CONCEPT_ID} and {HIGHEST_CONCEPT_ID}."
)
EXCLUDE_NOT_BOOLEAN_MESSAGE = "The Has / Does not have choice must be true or false."
VALUE_NOT_NUMBER_MESSAGE = "The lowest and highest value must be numbers."
VALUE_WRONG_DOMAIN_MESSAGE = "A value range applies to measurements only."
VALUE_BACKWARDS_MESSAGE = "The lowest value must not be higher than the highest value."


class OmopSpecError(ValueError):
    """A cohort spec is wrong. The message is plain text that is safe to show the user."""


def check_schema_name(schema):
    """Return the schema name if it is safe to put in SQL. Raise OmopSpecError if not."""
    if not isinstance(schema, str) or not SCHEMA_NAME_PATTERN.fullmatch(schema):
        raise OmopSpecError(SCHEMA_NAME_MESSAGE)
    return schema


def parse_spec(spec):
    """Check a cohort spec and return a clean copy. Raise OmopSpecError if it is wrong.

    The clean copy has the keys "schema" and "criteria". Every rule in "criteria" has the
    keys "domain", "concept_ids" and "exclude" (false when the caller left it out).
    """
    if not isinstance(spec, dict):
        raise OmopSpecError(BAD_SHAPE_MESSAGE)
    _check_no_unexpected_keys(spec, SPEC_KEYS)

    schema = check_schema_name(spec.get("schema"))

    rules = spec.get("criteria", [])
    if not isinstance(rules, list):
        raise OmopSpecError(BAD_SHAPE_MESSAGE)
    if len(rules) == 0:
        raise OmopSpecError(NO_RULES_MESSAGE)
    if len(rules) > MAX_RULES:
        raise OmopSpecError(TOO_MANY_RULES_MESSAGE)

    return {"schema": schema, "criteria": [_parse_one_rule(rule) for rule in rules]}


def _parse_one_rule(rule):
    """Check one rule and return a clean copy of it."""
    if not isinstance(rule, dict):
        raise OmopSpecError(BAD_SHAPE_MESSAGE)
    _check_no_unexpected_keys(rule, RULE_KEYS)

    domain = rule.get("domain")
    check_domain_name(domain)

    concept_ids = rule.get("concept_ids")
    _check_concept_ids(concept_ids)
    _check_one_item_where_values_apply(domain, concept_ids)

    exclude = rule.get("exclude", False)
    _check_exclude_flag(exclude)

    value_min = _check_value_bound(rule.get("value_min"))
    value_max = _check_value_bound(rule.get("value_max"))
    _check_value_range(domain, value_min, value_max)

    return {
        "domain": domain,
        "concept_ids": list(concept_ids),
        "exclude": exclude,
        "value_min": value_min,
        "value_max": value_max,
    }


def _check_no_unexpected_keys(data, allowed_keys):
    """Raise OmopSpecError for the first key (in alphabetical order) that is not allowed."""
    for key in sorted(data, key=str):
        if key not in allowed_keys:
            raise OmopSpecError(f"Unexpected field: {key}.")


def check_domain_name(domain):
    """Raise OmopSpecError unless the domain is one of the names in OMOP_DOMAINS."""
    if not isinstance(domain, str) or domain not in OMOP_DOMAINS:
        raise OmopSpecError(_build_unknown_domain_message())


def _build_unknown_domain_message():
    """Return the unknown-domain message, listing the domains that are allowed right now."""
    return "Choose a valid OMOP domain. Current valid choices: " + ", ".join(OMOP_DOMAINS) + "."


def _check_concept_ids(concept_ids):
    """Raise OmopSpecError unless concept_ids is 1 to MAX_CONCEPT_IDS whole numbers in range."""
    if concept_ids is None or concept_ids == []:
        raise OmopSpecError(NO_CONCEPTS_MESSAGE)
    if not isinstance(concept_ids, list):
        raise OmopSpecError(BAD_SHAPE_MESSAGE)
    if len(concept_ids) > MAX_CONCEPT_IDS:
        raise OmopSpecError(TOO_MANY_CONCEPTS_MESSAGE)
    for concept_id in concept_ids:
        # type() is int, not isinstance: True and False are ints in Python, and must not pass.
        if type(concept_id) is not int:
            raise OmopSpecError(CONCEPT_NOT_WHOLE_NUMBER_MESSAGE)
        if not LOWEST_CONCEPT_ID <= concept_id <= HIGHEST_CONCEPT_ID:
            raise OmopSpecError(CONCEPT_OUT_OF_RANGE_MESSAGE)


def _check_value_bound(bound):
    """Return None, or the bound as a float. Raise OmopSpecError unless it is a finite number."""
    if bound is None:
        return None
    # type() is checked, not isinstance: True and False are ints in Python, and must not pass.
    if type(bound) not in (int, float):
        raise OmopSpecError(VALUE_NOT_NUMBER_MESSAGE)
    try:
        bound_as_float = float(bound)
    except OverflowError as error:  # an integer too large for a float
        raise OmopSpecError(VALUE_NOT_NUMBER_MESSAGE) from error
    if not math.isfinite(bound_as_float):
        raise OmopSpecError(VALUE_NOT_NUMBER_MESSAGE)
    return bound_as_float


def _check_one_item_where_values_apply(domain, concept_ids):
    """Raise OmopSpecError unless a rule on a domain with a value column holds exactly one item.

    Numbers of different measurements (a temperature and an antibody level) cannot be put in
    one range, so each measurement gets its own rule.
    """
    if "value_column" in OMOP_DOMAINS[domain] and len(concept_ids) != 1:
        raise OmopSpecError(f"A {domain} rule can hold only one item.")


def _check_value_range(domain, value_min, value_max):
    """Raise OmopSpecError if a value range is set where it cannot be used, or is backwards."""
    if value_min is None and value_max is None:
        return
    if "value_column" not in OMOP_DOMAINS[domain]:
        raise OmopSpecError(VALUE_WRONG_DOMAIN_MESSAGE)
    if value_min is not None and value_max is not None and value_min > value_max:
        raise OmopSpecError(VALUE_BACKWARDS_MESSAGE)


def _check_exclude_flag(exclude):
    """Raise OmopSpecError unless exclude is exactly True or False."""
    if type(exclude) is not bool:
        raise OmopSpecError(EXCLUDE_NOT_BOOLEAN_MESSAGE)


# ---- building the person list SQL ----


def build_person_list_sql(spec):
    """Return a SELECT that lists one row per person who passes every rule in the spec.

    The spec is checked with parse_spec first, so SQL is never built from unchecked input.
    The SQL is plain text with no bound parameters, because the app saves it to disk and runs
    it again after a restart. Concept IDs are written as integers that parse_spec has checked.
    """
    clean_spec = parse_spec(spec)
    schema = quote_name(clean_spec["schema"])
    rules = clean_spec["criteria"]
    rule_clauses = [_build_rule_clause(schema, rule) for rule in rules]

    summary_selects = []
    summary_joins = []
    for rule_number, rule in enumerate(rules, start=1):
        if rule["exclude"]:
            continue
        items, first_date = get_summary_column_names(rule_number)
        summary_selects.append(
            f"       r{rule_number}.items AS {items}, r{rule_number}.first_date AS {first_date}"
        )
        summary_joins.append(_build_summary_join(schema, rule, rule_number))

    select_lines = [
        "       p.person_id AS _rowid",
        "       p.person_id",
        f"       {_build_concept_name_lookup(schema, 'gender_concept_id')} AS gender",
        f"       {_build_concept_name_lookup(schema, 'race_concept_id')} AS race",
        f"       {_build_concept_name_lookup(schema, 'ethnicity_concept_id')} AS ethnicity",
        "       p.year_of_birth",
        *summary_selects,
    ]
    return (
        "SELECT " + ",\n".join(select_lines).lstrip() + "\n"
        f'FROM {schema}."person" p\n'
        + "".join(summary_joins)
        + "WHERE "
        + "\n  AND ".join(rule_clauses)
    )


def build_exported_sql(spec):
    """Return the person list SQL with a header that says in words what the rules are.

    The header is SQL comments, so the text runs as it is in a notebook or a SQL client.
    Every value in it passed parse_spec (allow-listed domain, integers, finite numbers), so
    nothing in it can end a comment line.
    """
    clean_spec = parse_spec(spec)
    header_lines = ["-- People who match every rule below. Made by Cohort Explorer."]
    for rule_number, rule in enumerate(clean_spec["criteria"], start=1):
        header_lines.append(f"-- Rule {rule_number}: {_describe_rule_in_words(rule)}")
    header_lines += [
        "-- Filters set in the Explorer grid are not included.",
        "-- One row per person. _rowid repeats person_id.",
    ]
    return "\n".join(header_lines) + "\n" + build_person_list_sql(clean_spec) + ";\n"


def _describe_rule_in_words(rule):
    """Return a rule as one line, for example: Has measurement, concept IDs 4200001, result from 5.0 to 7.0"""
    words = "Does not have" if rule["exclude"] else "Has"
    ids = ", ".join(str(concept_id) for concept_id in rule["concept_ids"])
    line = f"{words} {rule['domain']}, concept IDs {ids}"
    value_min, value_max = rule["value_min"], rule["value_max"]
    if value_min is not None and value_max is not None:
        return f"{line}, result from {value_min} to {value_max}"
    if value_min is not None:
        return f"{line}, result of at least {value_min}"
    if value_max is not None:
        return f"{line}, result of at most {value_max}"
    return line


def get_summary_column_names(rule_number):
    """Return the two summary column names of a "Has" rule: items and first date."""
    return (
        f"rule{rule_number}_items",
        f"rule{rule_number}_first_date",
    )


def quote_name(name):
    """Put double quotes around a schema, table or column name.

    Raise ValueError for a name that cannot be quoted safely. This is a mistake in the code
    that called it, not a mistake by the user: the user's input is checked earlier.
    """
    if not isinstance(name, str) or name == "" or '"' in name or "\x00" in name:
        raise ValueError(f"Cannot quote an unsafe name: {name!r}")
    return f'"{name}"'


def _build_rule_clause(quoted_schema, rule):
    """Return the WHERE clause for one rule: EXISTS for "Has", NOT EXISTS for "Does not have"."""
    domain = OMOP_DOMAINS[rule["domain"]]
    event_table = quote_name(domain["table"])
    concept_column = quote_name(domain["concept_column"])
    concept_ids = ", ".join(str(concept_id) for concept_id in rule["concept_ids"])
    keyword = "NOT EXISTS" if rule["exclude"] else "EXISTS"
    return (
        f"{keyword} (SELECT 1 FROM {quoted_schema}.{event_table} e "
        f"WHERE e.person_id = p.person_id AND e.{concept_column} IN ({concept_ids})"
        f"{_build_value_range_conditions(rule)})"
    )


def _build_value_range_conditions(rule):
    """Return " AND e.<value> >= <low> AND e.<value> <= <high>", or "" when the rule has no range.

    The numbers are floats that parse_spec has checked to be finite, so repr() is safe SQL text.
    A row with no number never matches, because NULL is neither >= nor <= anything.
    """
    if not has_value_range(rule):
        return ""
    value_column = quote_name(OMOP_DOMAINS[rule["domain"]]["value_column"])
    conditions = ""
    if rule["value_min"] is not None:
        conditions += f" AND e.{value_column} >= {rule['value_min']!r}"
    if rule["value_max"] is not None:
        conditions += f" AND e.{value_column} <= {rule['value_max']!r}"
    return conditions


def has_value_range(rule):
    """Say whether a clean rule has a lowest value, a highest value, or both."""
    return rule["value_min"] is not None or rule["value_max"] is not None


def _build_summary_join(quoted_schema, rule, rule_number):
    """Return a LEFT JOIN LATERAL that summarizes one person's records for a "Has" rule.

    The aggregate always returns exactly one row, so the join never repeats a person.
    """
    domain = OMOP_DOMAINS[rule["domain"]]
    event_table = quote_name(domain["table"])
    concept_column = quote_name(domain["concept_column"])
    date_column = quote_name(domain["date_column"])
    concept_ids = ", ".join(str(concept_id) for concept_id in rule["concept_ids"])
    return (
        "LEFT JOIN LATERAL (\n"
        "    SELECT string_agg(DISTINCT c.concept_name, '; ' ORDER BY c.concept_name) AS items,\n"
        f"           CAST(min(e.{date_column}) AS text) AS first_date\n"
        f"    FROM {quoted_schema}.{event_table} e\n"
        f'    JOIN {quoted_schema}."concept" c ON c.concept_id = e.{concept_column}\n'
        f"    WHERE e.person_id = p.person_id AND e.{concept_column} IN ({concept_ids})"
        f"{_build_value_range_conditions(rule)}\n"
        f") r{rule_number} ON true\n"
    )


def _build_concept_name_lookup(quoted_schema, person_column):
    """Return a sub-select that turns a person's concept code into its name.

    It gives an empty value (NULL) when the code has no row in "concept", so the person
    is kept in the list.
    """
    return (
        f'(SELECT c.concept_name FROM {quoted_schema}."concept" c '
        f"WHERE c.concept_id = p.{person_column})"
    )

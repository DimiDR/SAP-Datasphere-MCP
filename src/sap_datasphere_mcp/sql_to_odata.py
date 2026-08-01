"""Translate the SQL subset `execute_query` accepts into OData query parameters.

The relational consumption endpoint is OData over **one** entity. It is not a SQL
engine: there is no join, no GROUP BY, no aggregate. Everything this module cannot
translate faithfully raises `UnsupportedSQLError` instead of being dropped.

That is the whole point. The previous translation extracted the first table name,
string-replaced `" = "` with `" eq "` and ignored the rest of the statement, so a
query with GROUP BY came back as ungrouped raw rows - a wrong answer that looked
like a right one. A clear error is worth more than a plausible lie.

Supported:  SELECT <cols|*> FROM <table> [alias] [WHERE ...] [ORDER BY ...] [LIMIT n]
WHERE:      = <> != < <= > >= , AND OR NOT, IS [NOT] NULL, parentheses,
            numeric and single-quoted string literals
"""
import re
from dataclasses import dataclass, field
from typing import Dict, List, Optional


class UnsupportedSQLError(Exception):
    """Raised when the statement cannot be represented as an OData query."""

    def __init__(self, what: str, instead: str):
        self.what = what
        self.instead = instead
        super().__init__(f"{what} {instead}")


@dataclass
class Translation:
    table: str
    params: Dict[str, object] = field(default_factory=dict)
    notes: List[str] = field(default_factory=list)


# Constructs with no OData equivalent on a single entity. Order matters only for
# which message the caller sees first; each names the tool that can do the job.
_REJECT = [
    (r'\bUNION\b|\bINTERSECT\b|\bEXCEPT\b',
     "Set operations (UNION/INTERSECT/EXCEPT) are not supported.",
     "Query each entity separately and combine the results yourself."),
    (r'\b(?:INNER|LEFT|RIGHT|FULL|CROSS)\s+JOIN\b|\bJOIN\b',
     "JOINs are not supported - the relational endpoint reads one entity.",
     "Read both entities with query_relational_entity and join them locally, "
     "or model the join into a Datasphere view and query that."),
    (r'\bGROUP\s+BY\b',
     "GROUP BY is not supported.",
     "Use query_analytical_data on an analytic model - a plain $select of "
     "dimensions plus measures already aggregates."),
    (r'\bHAVING\b',
     "HAVING is not supported.",
     "Use query_analytical_data on an analytic model and filter the result."),
    (r'\bOVER\s*\(',
     "Window functions are not supported.",
     "Model the calculation into a Datasphere view and query that."),
    (r'\bDISTINCT\b',
     "DISTINCT is not supported.",
     "Select the column and deduplicate the result yourself, or use "
     "analyze_column_distribution."),
]

_AGGREGATES = r'\b(?:COUNT|SUM|AVG|MIN|MAX|STDDEV|VARIANCE|MEDIAN)\s*\('

_COMPARISON = {
    "=": "eq", "<>": "ne", "!=": "ne",
    "<": "lt", "<=": "le", ">": "gt", ">=": "ge",
}

_LOGICAL = {"AND": "and", "OR": "or", "NOT": "not"}

# identifier | number | 'string' | operator | paren
_TOKEN = re.compile(r"""
    (?P<string>'(?:[^']|'')*')
  | (?P<number>-?\d+(?:\.\d+)?)
  | (?P<ident>[A-Za-z_][A-Za-z_0-9]*(?:\.[A-Za-z_][A-Za-z_0-9]*)?)
  | (?P<op><=|>=|<>|!=|=|<|>)
  | (?P<paren>[()])
  | (?P<ws>\s+)
""", re.VERBOSE)


def _reject_unsupported(sql: str) -> None:
    for pattern, what, instead in _REJECT:
        if re.search(pattern, sql, re.IGNORECASE):
            raise UnsupportedSQLError(what, instead)


def _split_top_level(text: str) -> List[str]:
    """Split on commas that are not inside parentheses or quotes."""
    parts, depth, current, in_string = [], 0, [], False
    for ch in text:
        if ch == "'":
            in_string = not in_string
        if not in_string:
            if ch == "(":
                depth += 1
            elif ch == ")":
                depth -= 1
            elif ch == "," and depth == 0:
                parts.append("".join(current).strip())
                current = []
                continue
        current.append(ch)
    parts.append("".join(current).strip())
    return [p for p in parts if p]


def _parse_select_list(select_clause: str, alias: Optional[str], table: str) -> Optional[str]:
    """Return the $select value, or None for `SELECT *`."""
    select_clause = select_clause.strip()
    if select_clause == "*":
        return None

    if re.search(_AGGREGATES, select_clause, re.IGNORECASE):
        raise UnsupportedSQLError(
            "Aggregate functions (COUNT/SUM/AVG/...) are not supported.",
            "Use query_analytical_data on an analytic model, which aggregates its "
            "measures, or aggregate the returned rows yourself.")

    columns = []
    known_prefixes = {p.upper() for p in (alias, table) if p}
    for item in _split_top_level(select_clause):
        if re.search(r'\bAS\b', item, re.IGNORECASE):
            raise UnsupportedSQLError(
                f"Column aliases are not supported ({item!r}).",
                "Select the plain column and rename it on your side.")
        if any(c in item for c in "()+-*/|"):
            raise UnsupportedSQLError(
                f"Expressions in the select list are not supported ({item!r}).",
                "Select plain columns, or model the expression into a view.")
        if "." in item:
            prefix, _, column = item.partition(".")
            if prefix.upper() not in known_prefixes:
                raise UnsupportedSQLError(
                    f"Unknown table qualifier {prefix!r} in {item!r}.",
                    "Only columns of the single queried entity can be selected.")
            item = column
        if not re.fullmatch(r'[A-Za-z_][A-Za-z_0-9]*', item):
            raise UnsupportedSQLError(
                f"{item!r} is not a plain column name.",
                "Select plain columns only.")
        columns.append(item)
    return ",".join(columns)


def _translate_where(where_clause: str) -> str:
    """Translate a WHERE clause into an OData $filter, token by token.

    Rebuilding from tokens rather than string-replacing is what keeps `<`, `>=`,
    `<>` and `IS NULL` from silently reaching the server as invalid OData.
    """
    out: List[str] = []
    position = 0
    pending_is = False
    pending_not = False

    while position < len(where_clause):
        match = _TOKEN.match(where_clause, position)
        if not match:
            remainder = where_clause[position:].strip()
            raise UnsupportedSQLError(
                f"Cannot translate {remainder!r} in the WHERE clause.",
                "Supported: = <> != < <= > >= , AND/OR/NOT, IS [NOT] NULL, "
                "parentheses, numbers and 'quoted strings'.")
        position = match.end()
        kind = match.lastgroup
        text = match.group()

        if kind == "ws":
            continue
        if kind == "op":
            out.append(_COMPARISON[text])
            continue
        if kind in ("string", "number", "paren"):
            out.append(text)
            continue

        # identifier: keyword or column
        upper = text.upper()
        if upper == "IS":
            pending_is = True
            continue
        if upper == "NOT" and pending_is:
            pending_not = True
            continue
        if upper == "NULL" and pending_is:
            out.append("ne" if pending_not else "eq")
            out.append("null")
            pending_is = pending_not = False
            continue
        if pending_is:
            raise UnsupportedSQLError(
                f"Expected NULL after IS, found {text!r}.",
                "Only IS NULL and IS NOT NULL are supported.")
        if upper in _LOGICAL:
            out.append(_LOGICAL[upper])
            continue
        if upper in ("LIKE", "IN", "BETWEEN", "EXISTS", "ANY", "ALL", "SOME"):
            raise UnsupportedSQLError(
                f"{upper} is not supported in WHERE.",
                "Use =, <>, <, <=, >, >= combined with AND/OR, or filter the "
                "returned rows yourself.")
        # an identifier followed by "(" is a function call, not a column
        if where_clause[position:].lstrip().startswith("("):
            raise UnsupportedSQLError(
                f"Function call {text}(...) is not supported in WHERE.",
                "Compare plain columns, or model the expression into a view.")
        if "." in text:
            text = text.split(".", 1)[1]
        out.append(text)

    if pending_is:
        raise UnsupportedSQLError(
            "WHERE clause ends after IS.", "Only IS NULL and IS NOT NULL are supported.")
    return " ".join(out)


def translate(sql_query: str, limit: int = 100, max_rows: int = 1000) -> Translation:
    """Translate a single-entity SELECT into (table, OData params).

    Raises UnsupportedSQLError for anything OData cannot express faithfully.
    """
    sql = sql_query.strip().rstrip(";").strip()

    if not re.match(r'^\s*SELECT\b', sql, re.IGNORECASE):
        raise UnsupportedSQLError(
            "Only SELECT statements can be executed.",
            "This tool is read-only.")

    # a second SELECT means a subquery or a set operation
    if len(re.findall(r'\bSELECT\b', sql, re.IGNORECASE)) > 1:
        raise UnsupportedSQLError(
            "Subqueries are not supported.",
            "Run the inner query first and use its result, or model it into a view.")

    _reject_unsupported(sql)

    from_match = re.search(
        r'\bFROM\s+(?:(?P<schema>\w+)\.)?(?P<table>\w+)'
        r'(?:\s+(?:AS\s+)?(?P<alias>(?!WHERE\b|ORDER\b|LIMIT\b|GROUP\b|HAVING\b)\w+))?',
        sql, re.IGNORECASE)
    if not from_match:
        raise UnsupportedSQLError(
            "Could not find a table name.",
            "Expected: SELECT ... FROM <table> ... - use search_tables() to find one.")

    table = from_match.group("table")
    alias = from_match.group("alias")

    # `FROM a, b` is an implicit join
    tail = sql[from_match.end():].lstrip()
    if tail.startswith(","):
        raise UnsupportedSQLError(
            "Querying more than one table is not supported.",
            "Read each entity separately and join the results locally.")

    params: Dict[str, object] = {}
    notes: List[str] = []

    select_clause = re.search(r'^\s*SELECT\s+(.*?)\s+FROM\b', sql, re.IGNORECASE | re.DOTALL)
    if select_clause:
        selected = _parse_select_list(select_clause.group(1), alias, table)
        if selected:
            params["$select"] = selected

    where_match = re.search(
        r'\bWHERE\s+(.*?)(?:\bORDER\s+BY\b|\bLIMIT\b|$)', sql, re.IGNORECASE | re.DOTALL)
    if where_match:
        params["$filter"] = _translate_where(where_match.group(1).strip())

    order_match = re.search(
        r'\bORDER\s+BY\s+(.*?)(?:\bLIMIT\b|$)', sql, re.IGNORECASE | re.DOTALL)
    if order_match:
        terms = []
        for item in _split_top_level(order_match.group(1).strip()):
            parts = item.split()
            column = parts[0]
            if "." in column:
                column = column.split(".", 1)[1]
            if not re.fullmatch(r'[A-Za-z_][A-Za-z_0-9]*', column):
                raise UnsupportedSQLError(
                    f"Cannot sort by {item!r}.", "ORDER BY accepts plain columns only.")
            direction = parts[1].lower() if len(parts) > 1 else ""
            if direction and direction not in ("asc", "desc"):
                raise UnsupportedSQLError(
                    f"Unknown sort direction {parts[1]!r}.", "Use ASC or DESC.")
            terms.append(f"{column} {direction}".strip())
        params["$orderby"] = ",".join(terms)

    top = min(limit, max_rows)
    limit_match = re.search(r'\bLIMIT\s+(\d+)', sql, re.IGNORECASE)
    if limit_match:
        sql_limit = int(limit_match.group(1))
        if sql_limit < top:
            top = sql_limit
        elif sql_limit > top:
            notes.append(
                f"LIMIT {sql_limit} in the statement was capped to {top} by the "
                f"limit parameter.")
    params["$top"] = top

    return Translation(table=table, params=params, notes=notes)

"""Tests for the SQL -> OData translation used by execute_query.

The point of the module is that nothing is silently dropped, so most of these are
rejection tests: every construct OData cannot express on a single entity has to
raise, not quietly return the wrong rows.
"""
import pytest

from sap_datasphere_mcp import sql_to_odata
from sap_datasphere_mcp.sql_to_odata import UnsupportedSQLError, translate


class TestSupported:
    def test_select_star(self):
        t = translate("SELECT * FROM T1_AV_CUSTOMER_DIM")
        assert t.table == "T1_AV_CUSTOMER_DIM"
        assert "$select" not in t.params
        assert t.params["$top"] == 100

    def test_column_list(self):
        t = translate("SELECT KUNNR, CITY FROM AV_CUSTOMER_DIM")
        assert t.params["$select"] == "KUNNR,CITY"

    def test_alias_prefix_is_stripped(self):
        t = translate("SELECT F.KUNNR, F.CITY FROM AV_CUSTOMER_DIM F")
        assert t.table == "AV_CUSTOMER_DIM"
        assert t.params["$select"] == "KUNNR,CITY"

    def test_table_qualifier_is_stripped(self):
        t = translate("SELECT AV_CUSTOMER_DIM.KUNNR FROM AV_CUSTOMER_DIM")
        assert t.params["$select"] == "KUNNR"

    def test_schema_prefix_in_from(self):
        t = translate("SELECT * FROM DIMITRITEST.AV_CUSTOMER_DIM")
        assert t.table == "AV_CUSTOMER_DIM"

    @pytest.mark.parametrize("sql_op,odata_op", [
        ("=", "eq"), ("<>", "ne"), ("!=", "ne"),
        ("<", "lt"), ("<=", "le"), (">", "gt"), (">=", "ge"),
    ])
    def test_comparison_operators(self, sql_op, odata_op):
        t = translate(f"SELECT * FROM T WHERE NETWR {sql_op} 1000")
        assert t.params["$filter"] == f"NETWR {odata_op} 1000"

    def test_string_literal_and_and(self):
        t = translate("SELECT * FROM T WHERE COUNTRY = 'DE' AND CITY = 'Kiel'")
        assert t.params["$filter"] == "COUNTRY eq 'DE' and CITY eq 'Kiel'"

    def test_or_and_parentheses(self):
        t = translate("SELECT * FROM T WHERE (A = 1 OR B = 2) AND C = 3")
        assert t.params["$filter"] == "( A eq 1 or B eq 2 ) and C eq 3"

    def test_is_null(self):
        t = translate("SELECT * FROM T WHERE REGION IS NULL")
        assert t.params["$filter"] == "REGION eq null"

    def test_is_not_null(self):
        t = translate("SELECT * FROM T WHERE REGION IS NOT NULL")
        assert t.params["$filter"] == "REGION ne null"

    def test_negative_number(self):
        t = translate("SELECT * FROM T WHERE DELTA >= -5.5")
        assert t.params["$filter"] == "DELTA ge -5.5"

    def test_order_by_default_direction(self):
        t = translate("SELECT * FROM T ORDER BY CITY")
        assert t.params["$orderby"] == "CITY"

    def test_order_by_multiple_with_direction(self):
        t = translate("SELECT * FROM T ORDER BY COUNTRY ASC, NETWR DESC")
        assert t.params["$orderby"] == "COUNTRY asc,NETWR desc"

    def test_limit_in_statement_is_honoured(self):
        # the old implementation ignored LIMIT entirely and returned `limit` rows
        t = translate("SELECT * FROM T LIMIT 5", limit=100)
        assert t.params["$top"] == 5

    def test_limit_parameter_caps_statement_limit(self):
        t = translate("SELECT * FROM T LIMIT 900", limit=10)
        assert t.params["$top"] == 10
        assert t.notes and "capped" in t.notes[0]

    def test_max_rows_cap(self):
        t = translate("SELECT * FROM T", limit=99999)
        assert t.params["$top"] == 1000

    def test_trailing_semicolon_and_case_insensitivity(self):
        t = translate("select kunnr from av_customer_dim where country = 'DE';")
        assert t.table == "av_customer_dim"
        assert t.params["$filter"] == "country eq 'DE'"

    def test_where_order_and_limit_together(self):
        t = translate(
            "SELECT KUNNR, CITY FROM D WHERE COUNTRY = 'DE' ORDER BY CITY DESC LIMIT 7")
        assert t.params == {
            "$select": "KUNNR,CITY",
            "$filter": "COUNTRY eq 'DE'",
            "$orderby": "CITY desc",
            "$top": 7,
        }


class TestRejected:
    """Each of these previously produced a wrong answer or a confusing 403."""

    def test_join(self):
        with pytest.raises(UnsupportedSQLError) as e:
            translate("SELECT * FROM A JOIN B ON A.ID = B.ID")
        assert "JOIN" in e.value.what
        assert "query_relational_entity" in e.value.instead

    def test_left_join(self):
        with pytest.raises(UnsupportedSQLError):
            translate("SELECT * FROM A LEFT JOIN B ON A.ID = B.ID")

    def test_group_by_is_not_silently_dropped(self):
        # the old code returned ungrouped raw rows here - a wrong answer that
        # looked like a right one
        with pytest.raises(UnsupportedSQLError) as e:
            translate("SELECT COUNTRY, X FROM T GROUP BY COUNTRY")
        assert "query_analytical_data" in e.value.instead

    def test_having(self):
        with pytest.raises(UnsupportedSQLError):
            translate("SELECT A FROM T GROUP BY A HAVING COUNT(A) > 1")

    @pytest.mark.parametrize("fn", ["COUNT(*)", "SUM(NETWR)", "AVG(X)", "MIN(X)", "MAX(X)"])
    def test_aggregates(self, fn):
        with pytest.raises(UnsupportedSQLError) as e:
            translate(f"SELECT {fn} FROM T")
        assert "query_analytical_data" in e.value.instead

    def test_column_alias(self):
        with pytest.raises(UnsupportedSQLError) as e:
            translate("SELECT NETWR AS TOTAL FROM T")
        assert "alias" in e.value.what.lower()

    def test_expression_in_select(self):
        with pytest.raises(UnsupportedSQLError):
            translate("SELECT NETWR * 2 FROM T")

    def test_distinct(self):
        with pytest.raises(UnsupportedSQLError):
            translate("SELECT DISTINCT COUNTRY FROM T")

    def test_union(self):
        with pytest.raises(UnsupportedSQLError):
            translate("SELECT A FROM T UNION SELECT A FROM U")

    def test_subquery(self):
        with pytest.raises(UnsupportedSQLError) as e:
            translate("SELECT A FROM T WHERE A IN (SELECT B FROM U)")
        assert "Subqueries" in e.value.what

    def test_window_function(self):
        with pytest.raises(UnsupportedSQLError):
            translate("SELECT SUM(X) OVER (PARTITION BY Y) FROM T")

    def test_implicit_join_via_comma(self):
        with pytest.raises(UnsupportedSQLError) as e:
            translate("SELECT * FROM A, B")
        assert "more than one table" in e.value.what

    @pytest.mark.parametrize("clause", [
        "NAME LIKE 'A%'", "ID IN (1, 2)", "X BETWEEN 1 AND 5",
    ])
    def test_unsupported_where_operators(self, clause):
        with pytest.raises(UnsupportedSQLError) as e:
            translate(f"SELECT * FROM T WHERE {clause}")
        assert e.value.instead

    def test_function_call_in_where(self):
        with pytest.raises(UnsupportedSQLError):
            translate("SELECT * FROM T WHERE UPPER(NAME) = 'X'")

    def test_non_select_statement(self):
        with pytest.raises(UnsupportedSQLError) as e:
            translate("DELETE FROM T")
        assert "read-only" in e.value.instead

    def test_missing_from(self):
        with pytest.raises(UnsupportedSQLError) as e:
            translate("SELECT 1")
        assert "table name" in e.value.what

    def test_unknown_table_qualifier(self):
        with pytest.raises(UnsupportedSQLError) as e:
            translate("SELECT other.KUNNR FROM AV_CUSTOMER_DIM D")
        assert "qualifier" in e.value.what

    def test_order_by_expression(self):
        with pytest.raises(UnsupportedSQLError):
            translate("SELECT * FROM T ORDER BY LENGTH(CITY)")

    def test_bad_sort_direction(self):
        with pytest.raises(UnsupportedSQLError) as e:
            translate("SELECT * FROM T ORDER BY CITY UPWARDS")
        assert "sort direction" in e.value.what

    def test_dangling_is(self):
        with pytest.raises(UnsupportedSQLError):
            translate("SELECT * FROM T WHERE A IS")


class TestErrorShape:
    def test_error_names_what_and_instead(self):
        with pytest.raises(UnsupportedSQLError) as e:
            translate("SELECT * FROM A JOIN B ON A.ID = B.ID")
        assert e.value.what and e.value.instead
        assert str(e.value) == f"{e.value.what} {e.value.instead}"

    def test_module_exports_error_type(self):
        assert issubclass(sql_to_odata.UnsupportedSQLError, Exception)

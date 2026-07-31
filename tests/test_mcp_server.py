"""
Tests for the MCP protocol surface: resources, prompts and the tool registry.

This file used to be a print-only smoke script that pytest collected because
its function was named test_*. It asserted nothing, and it had been failing for
some time: it called `await server.list_resources()()`. Those are registration
decorators - `server.list_resources()` returns a decorator expecting the
handler function, so calling it with no argument raises TypeError. The handlers
are module-level functions, so the tests below call them directly.

Everything runs in mock mode. These assertions are about the protocol surface,
which must hold with or without a tenant.
"""

import json

import pytest

from sap_datasphere_mcp import server as srv


@pytest.fixture(autouse=True)
def mock_mode():
    """Keep the protocol tests off the tenant and deterministic."""
    original = srv.DATASPHERE_CONFIG["use_mock_data"]
    srv.DATASPHERE_CONFIG["use_mock_data"] = True
    yield
    srv.DATASPHERE_CONFIG["use_mock_data"] = original


# ---------------------------------------------------------------------------
# Server identity
# ---------------------------------------------------------------------------


@pytest.mark.unit
def test_server_name_is_stable():
    """Clients address the server by this name; renaming it breaks their config."""
    assert srv.server.name == "sap-datasphere-mcp"


# ---------------------------------------------------------------------------
# Resources
# ---------------------------------------------------------------------------


@pytest.mark.unit
async def test_resources_are_well_formed():
    resources = await srv.handle_list_resources()

    assert resources, "no resources advertised"
    uris = [str(r.uri) for r in resources]
    assert len(uris) == len(set(uris)), f"duplicate resource URIs: {uris}"

    for resource in resources:
        assert resource.name, f"{resource.uri} has no name"
        assert str(resource.uri).startswith("datasphere://")


@pytest.mark.unit
async def test_every_advertised_resource_can_be_read():
    """An advertised resource that cannot be read is a broken promise to the
    client, and nothing else in the suite would notice."""
    for resource in await srv.handle_list_resources():
        payload = await srv.handle_read_resource(str(resource.uri))
        assert isinstance(payload, str) and payload.strip(), f"{resource.uri} returned nothing"
        json.loads(payload)  # must be valid JSON, not a prose error


# ---------------------------------------------------------------------------
# Prompts
# ---------------------------------------------------------------------------


@pytest.mark.unit
async def test_every_prompt_can_be_rendered():
    prompts = await srv.handle_list_prompts()
    assert prompts, "no prompts advertised"

    for prompt in prompts:
        assert prompt.description, f"prompt {prompt.name} has no description"
        # Supply every declared argument, so a template gap shows up as a failure
        # here rather than as a KeyError in front of a user.
        arguments = {arg.name: "DIMITRITEST" for arg in (prompt.arguments or [])}
        result = await srv.handle_get_prompt(prompt.name, arguments)
        assert result.messages, f"prompt {prompt.name} rendered no messages"


# ---------------------------------------------------------------------------
# Tool registry
# ---------------------------------------------------------------------------


@pytest.mark.unit
async def test_tools_are_uniquely_named_and_described():
    tools = await srv.handle_list_tools()

    assert tools, "no tools advertised"
    names = [t.name for t in tools]
    assert len(names) == len(set(names)), "duplicate tool names"

    for tool in tools:
        assert tool.description, f"{tool.name} has no description"


@pytest.mark.unit
async def test_tool_schemas_are_internally_consistent():
    """A required parameter that is not in properties makes clients reject the
    call before it ever reaches the server."""
    problems = []
    for tool in await srv.handle_list_tools():
        schema = tool.inputSchema
        if schema.get("type") != "object":
            problems.append(f"{tool.name}: inputSchema type is {schema.get('type')!r}")
            continue
        properties = schema.get("properties", {})
        for required in schema.get("required", []):
            if required not in properties:
                problems.append(f"{tool.name}: required '{required}' is not declared in properties")

    assert not problems, "\n".join(problems)


@pytest.mark.unit
async def test_a_read_only_tool_answers():
    result = await srv.handle_call_tool("list_spaces", {})

    assert result and result[0].text.strip()


@pytest.mark.unit
async def test_unknown_tool_is_reported_not_raised():
    """The transport turns an exception into a protocol error with no guidance;
    a text answer can at least say what went wrong."""
    result = await srv.handle_call_tool("no_such_tool_exists", {})

    assert result
    assert "no_such_tool_exists" in result[0].text or "unknown" in result[0].text.lower()

# Extending the Runtime Agent

This guide covers tools used by the **Python agent at runtime**. They are
separate from VS Code/Copilot MCP settings: the Claude process will not inherit
servers configured in `.vscode/mcp.json` or Copilot's user profile. Runtime
servers must be registered in `ClaudeAgentOptions` in `app/agent.py`.

The default runtime boundary remains `WebSearch` and `WebFetch`. Add other
capabilities only for a concrete use case, with a narrow permission list and
tests. Adding an integration here does not enable it until the options are
updated.

## 1. In-process Python tool

Use an SDK tool for small operations that belong in this app. The server runs
inside the Python process; no separate MCP executable or HTTP service is
needed. This example adds a deterministic, read-only calculation tool.

Create a module such as `app/agent_tools.py`:

```python
from typing import Any

from claude_agent_sdk import ToolAnnotations, create_sdk_mcp_server, tool


@tool(
    "sum_numbers",
    "Add a list of numbers and return the total",
    {"values": list[float]},
    annotations=ToolAnnotations(readOnlyHint=True, openWorldHint=False),
)
async def sum_numbers(args: dict[str, Any]) -> dict[str, Any]:
    total = sum(args["values"])
    return {"content": [{"type": "text", "text": str(total)}]}


PROJECT_TOOLS = create_sdk_mcp_server(
    name="project_tools",
    version="1.0.0",
    tools=[sum_numbers],
)
```

In `_claude_text_chunks` in `app/agent.py`, import the server and register it
in the existing `ClaudeAgentOptions` construction:

```python
from app.agent_tools import PROJECT_TOOLS

options = ClaudeAgentOptions(
    model=_configured_claude_model(),
    cli_path=_configured_claude_cli_path(),
    tools=_claude_allowed_tools(),
    mcp_servers={"project_tools": PROJECT_TOOLS},
    allowed_tools=[
        *_claude_allowed_tools(),
        "mcp__project_tools__sum_numbers",
    ],
    max_turns=MAX_AGENT_TURNS,
    include_partial_messages=True,
    permission_mode="default",
)
```

The MCP tool's permission name is `mcp__<server-key>__<tool-name>`. Keep the
server key and tool name stable, and add only the tools this agent should call.
`tools` limits Claude Code's built-in tools; it does not remove MCP tools.
`allowed_tools` auto-approves only the listed tools. Do not use a wildcard unless
all tools on that server are intended to be auto-approved.

## 2. External MCP server

Use an external MCP server when a capability already has a suitable service or
needs a separate process. The Python SDK accepts local stdio servers and remote
HTTP/SSE servers. This configuration belongs in the app, not in VS Code MCP
settings.

Example configuration helper (put this in `app/agent_extensions.py` or adapt
it in `app/agent.py`):

```python
import os
from typing import Any


def configured_mcp_servers() -> dict[str, Any]:
    servers: dict[str, Any] = {}

    if os.getenv("ENABLE_BEADS_MCP", "").lower() in {"1", "true", "yes", "on"}:
        servers["beads"] = {
            "type": "stdio",
            "command": os.getenv("BEADS_MCP_COMMAND", "beads-mcp"),
            "args": [],
            "env": {
                "BEADS_REQUIRE_CONTEXT": "1",
                "PYTHON_DOTENV_DISABLED": "true",
            },
        }

    service_url = os.getenv("PROJECT_MCP_URL")
    if service_url:
        servers["project_service"] = {
            "type": "http",
            "url": service_url,
        }

    return servers
```

Then pass `mcp_servers=configured_mcp_servers()` to `ClaudeAgentOptions` and
add the exact MCP tool names that should be auto-approved to `allowed_tools`.
Discover tool names from the MCP server or its documentation; don't guess them.
For Beads, set the `context` tool to the intended repository before writes, and
initialize that repository's Beads database separately. The VS Code Beads server
configuration does not configure the Python agent.

Keep URLs, tokens, and other credentials out of source control. Load secrets
from environment variables or a proper secret store, validate external tool
inputs, use timeouts, and return only the minimum data Claude needs. An MCP
server is executable code with the permissions of its process; review its
publisher and capabilities before connecting it.

## 3. Programmatic subagent

Use a subagent for a focused task that benefits from a separate context, such as
read-only research or review. Define it with `AgentDefinition`, then expose the
built-in `Agent` tool in both the built-in tool list and the approval list.

```python
from claude_agent_sdk import AgentDefinition


WEB_RESEARCHER = AgentDefinition(
    description="Researches a web question using approved web tools",
    prompt=(
        "Research the assigned question. Prefer primary sources, report links, "
        "and distinguish verified facts from uncertainty. Do not modify files."
    ),
    tools=_claude_allowed_tools(),
    model="haiku",
    maxTurns=2,
)
```

In `_claude_text_chunks`, add `Agent` to the built-in tool list and the
auto-approval list, then wire the definition into the options:

```python
agent_tools = [*_claude_allowed_tools(), "Agent"]
options = ClaudeAgentOptions(
    model=_configured_claude_model(),
    cli_path=_configured_claude_cli_path(),
    tools=agent_tools,
    allowed_tools=agent_tools,
    agents={"web_researcher": WEB_RESEARCHER},
    max_turns=MAX_AGENT_TURNS,
    permission_mode="default",
)
```

The main agent can invoke the named subagent when its description matches, or
the prompt can explicitly request it. Give each subagent only the tools it
needs. Subagents make additional model calls and use the same account/provider
limits; cap their turns and delegation depth/concurrency for your workload.

## 4. Keep the stream contract and tests

The current stream adapter converts assistant text deltas to `token` events and
emits one final `usage` event. Tool calls run within Claude's turn and are not
currently shown as separate console progress events. If users need that
visibility, deliberately add a sanitized `status` event and preserve the SSE
contract in `app/server.py` and `app/console.py`.

For every extension, add offline tests for the handler, tool registration,
permission list, input validation, and failure behavior. Avoid live-provider
tests unless explicitly requested; `uv run agent-evals` makes real requests
and consumes quota. Never log prompts, responses, raw tool arguments/results,
credentials, or raw provider errors.

## References

- [Claude Agent SDK: custom tools](https://code.claude.com/docs/en/agent-sdk/custom-tools)
- [Claude Agent SDK: MCP servers](https://code.claude.com/docs/en/agent-sdk/mcp)
- [Claude Agent SDK: subagents](https://code.claude.com/docs/en/agent-sdk/subagents)

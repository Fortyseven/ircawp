"""Registers and runs the tools available to the agent."""

from typing import Dict, Any
from .tools import get_all_tools
from .tools.ToolBase import ToolResult


class ToolManager:
    """Manages tool initialization, execution, and schema generation."""

    def __init__(self, agent, console, media_backend=None):
        """
        Args:
            agent: The Agent, passed to tools that need their own LLM calls
            console: Rich console for logging
            media_backend: Image generation client, or None if disabled
        """
        self.agent = agent
        self.console = console
        self.media_backend = media_backend
        self.available_tools: Dict[str, Any] = {}

    def initialize(self) -> None:
        """Instantiate and register every discovered tool."""
        all_tools = get_all_tools()
        self.console.log("[white on cyan]Initializing tools with schema validation...")

        for tool_name, tool_factory in all_tools.items():
            try:
                requires = getattr(tool_factory, "_requires", None)
                if requires and not requires(self.agent, self.media_backend):
                    self.console.log(f"- Skipped tool, not configured: {tool_name}")
                    continue

                # Instantiate tool with access to the agent and media backend
                # Works for both class-based and decorator-based tools
                tool_instance = tool_factory(
                    agent=self.agent,
                    media_backend=self.media_backend,
                    console=self.console,
                )
                self.available_tools[tool_name] = tool_instance

                # Validate schema
                schema = tool_instance.get_schema()
                if self._validate_schema(schema, tool_name):
                    self.console.log(f"- [green on cyan]Registered tool: {tool_name}")
                else:
                    self.console.log(
                        f"- [yellow on cyan]Registered tool (schema warnings): {tool_name}"
                    )

            except Exception as e:
                self.console.log(
                    f"[red on cyan]Failed to initialize tool {tool_name}: {e}"
                )
        # Log capability matrix if tools have expertise areas defined
        if self.available_tools:
            matrix = self.get_capability_matrix()
            if matrix:
                self.console.log(matrix)

    def get_tool_schemas(self) -> list:
        """
        Get OpenAI function schemas for all available tools.

        Returns:
            List of tool schemas in OpenAI format
        """
        schemas = []
        for tool_name, tool in self.available_tools.items():
            schema = tool.get_schema()

            # Validate schema quality
            if not self._validate_schema(schema, tool_name):
                self.console.log(
                    f"[yellow on cyan]Warning: Schema issues detected for {tool_name}"
                )

            schemas.append(schema)
        return schemas

    def _validate_schema(self, schema: dict, tool_name: str) -> bool:
        """
        Validate tool schema for quality and completeness.

        Args:
            schema: The schema dict to validate
            tool_name: Name of the tool (for logging)

        Returns:
            True if schema passes validation
        """
        try:
            func_schema = schema.get("function", {})

            # Check for empty description
            desc = func_schema.get("description", "").strip()
            if not desc or len(desc) < 10:
                self.console.log(
                    f"[yellow on cyan]  - {tool_name}: Description is too short or empty"
                )
                return False

            # Check for parameters
            params = func_schema.get("parameters", {})
            props = params.get("properties", {})

            # Warn if no parameters (might be intentional, but worth noting)
            if not props:
                self.console.log(
                    f"[yellow on cyan]  - {tool_name}: No parameters defined (may be intentional)"
                )

            # Check parameter descriptions
            for param_name, param_def in props.items():
                param_desc = param_def.get("description", "").strip()
                if not param_desc:
                    self.console.log(
                        f"[yellow on cyan]  - {tool_name}.{param_name}: Missing parameter description"
                    )
                    return False

            return True
        except Exception as e:
            self.console.log(
                f"[red on cyan]  - Error validating {tool_name} schema: {e}"
            )
            return False

    def execute_tool(
        self, tool_name: str, arguments: dict, user_id: str = ""
    ) -> ToolResult:
        """
        Execute a tool and return its result.

        Args:
            tool_name: Name of the tool to execute
            arguments: Arguments to pass to the tool
            user_id: Stable ID of the user being answered

        Returns:
            ToolResult containing the execution result
        """
        if tool_name not in self.available_tools:
            return ToolResult(text=f"Error: Tool '{tool_name}' not found")

        tool = self.available_tools[tool_name]
        try:
            if tool.wants_user_id:
                # Ours wins over anything the model put there
                arguments = {**arguments, "user_id": user_id}
            result = tool.execute(**arguments)
            return result
        except Exception as e:
            # The error text is arbitrary, so it can't be parsed as markup
            self.console.log(f"Error executing tool {tool_name}: {e}", markup=False)
            return ToolResult(text=f"Error executing tool: {str(e)}")

    def get_capability_matrix(self) -> str:
        """
        Generate a tool capability matrix showing expertise areas for all tools.

        Returns:
            Formatted string describing which tools have expertise in which areas
        """
        # Collect all expertise areas and tools
        area_to_tools = {}
        tool_expertise = {}

        for tool_name, tool in self.available_tools.items():
            expertise_areas = (
                tool.get_expertise_areas()
                if hasattr(tool, "get_expertise_areas")
                else []
            )
            tool_expertise[tool_name] = expertise_areas

            for area in expertise_areas:
                if area not in area_to_tools:
                    area_to_tools[area] = []
                area_to_tools[area].append(tool_name)

        # Build formatted output
        if not area_to_tools:
            return ""

        matrix = "\nTool Expertise Matrix:\n"
        matrix += "─" * 60 + "\n"

        for area in sorted(area_to_tools.keys()):
            tools = area_to_tools[area]
            matrix += f"  {area:.<40} {', '.join(tools)}\n"

        matrix += "─" * 60 + "\n"

        return matrix

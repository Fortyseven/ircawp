# Tool Calling System

The tool calling system allows LLMs to extend their capabilities by calling external functions, APIs, or data sources during inference.

## Architecture

### Structure

```
app/agent/tools/
├── __init__.py           # Tool discovery and registration
├── ToolBase.py           # Base class for all tools
└── example/              # Example tool implementation
    ├── __init__.py
    └── tool.py
```

### Components

#### ToolBase
Base class that all tools must inherit from. Provides:
- Access to the agent (for extra LLM calls)
- Access to the media backend (for image generation)
- Console for logging
- Abstract `execute()` method for tool logic
- `get_schema()` method for OpenAI function calling schema

#### ToolResult
Data class for tool execution results containing:
- `text`: String content to return to the LLM
- `images`: List of image paths (local files or URLs) to include in the response

## Creating a New Tool

### 1. Create Tool Directory

Create a new subdirectory under `app/agent/tools/`:

```bash
mkdir -p app/agent/tools/my_tool
```

### 2. Implement Tool Class

Create `tool.py` in your tool directory:

```python
from ..ToolBase import ToolBase, ToolResult
from typing import Any, Dict


class MyTool(ToolBase):
    """Description of what your tool does."""

    name = "my_tool"
    description = "A clear description for the LLM to understand when to use this tool"

    def execute(self, **kwargs) -> ToolResult:
        """
        Execute your tool logic.

        Args:
            param1: Description of parameter 1
            param2: Description of parameter 2

        Returns:
            ToolResult with text and/or images
        """
        param1 = kwargs.get("param1", "default")
        param2 = kwargs.get("param2", 0)

        self.log(f"Executing with param1={param1}, param2={param2}")

        # Your tool logic here
        result_text = f"Processed {param1} with value {param2}"
        result_images = []  # Optional: list of image paths

        return ToolResult(text=result_text, images=result_images)

    def get_schema(self) -> Dict[str, Any]:
        """Define the OpenAI function schema for this tool."""
        return {
            "type": "function",
            "function": {
                "name": self.name,
                "description": self.description,
                "parameters": {
                    "type": "object",
                    "properties": {
                        "param1": {
                            "type": "string",
                            "description": "Description of parameter 1"
                        },
                        "param2": {
                            "type": "number",
                            "description": "Description of parameter 2"
                        }
                    },
                    "required": ["param1"]  # List required parameters
                }
            }
        }
```

### 3. Add __init__.py

Create `__init__.py` in your tool directory:

```python
"""My tool submodule."""
```

### 4. Tool Auto-Discovery

Tools are automatically discovered on import. No registration needed!

### Optional requirements and the asking user

With the `@tool` decorator:

```python
@tool(
    name="my_tool",
    description="...",
    # Checked at startup; the model isn't offered the tool if this is false
    requires=lambda agent, media_backend: media_backend is not None,
)
def my_tool(text: str, media_backend=None, user_id: str = "") -> str:
    # user_id is supplied by the bot, never by the model
```

## Disabling a Tool

Prefix its directory name with `_`, or move it to `_disabled/`.

## Tool Capabilities

### Accessing Backend Services

Tools have access to:

```python
self.agent           # The agent - self.agent.complete() makes one LLM call
self.media_backend   # Media generation backend - create images
self.console         # Rich console for logging
```

Example using the agent:

```python
def execute(self, **kwargs):
    # Make an additional LLM call
    summary = self.agent.complete("Summarize this: " + kwargs.get("text"))
    return ToolResult(text=summary)
```

### Returning Images

Tools can return images by providing file paths:

```python
def execute(self, **kwargs):
    # Generate or locate an image
    image_path = "/path/to/generated/image.png"

    return ToolResult(
        text="Here's the image you requested",
        images=[image_path]
    )
```

The first image is posted with the reply.

### Error Handling

Tool execution errors are caught and returned as error messages to the LLM:

```python
def execute(self, **kwargs):
    try:
        # Your logic here
        result = do_something()
        return ToolResult(text=str(result))
    except Exception as e:
        # Error automatically logged and returned to LLM
        raise
```

## How It Works

The agent offers every registered tool to the model. When the model calls one, the tool runs and its
text goes back to the model, which can call more tools or answer. Long results are truncated. Images
go to the user, not the model. See [docs/ARCHITECTURE.md](../../../docs/ARCHITECTURE.md#the-agent).

## Best Practices

1. **Clear Descriptions**: Write detailed descriptions in `get_schema()` so the LLM knows when to use your tool
2. **Parameter Validation**: Validate parameters in `execute()` and provide sensible defaults
3. **Logging**: Use `self.log()` to track tool execution for debugging
4. **Error Messages**: Return helpful error messages in ToolResult when things go wrong
5. **Untrusted Arguments**: Never pass arguments to a shell or `eval`; see `app/lib/safe_exec.py`
6. **Test Independently**: Test tool logic separately before integrating with LLM

## Example: Weather Tool

```python
from ..ToolBase import ToolBase, ToolResult
import requests


class WeatherTool(ToolBase):
    name = "get_weather"
    description = "Get current weather for a location"

    def execute(self, **kwargs) -> ToolResult:
        location = kwargs.get("location")
        if not location:
            return ToolResult(text="Error: location parameter required")

        self.log(f"Fetching weather for {location}")

        # Call weather API (example)
        # response = requests.get(f"https://api.weather.com/?q={location}")
        # data = response.json()

        # Mock result
        weather_text = f"The weather in {location} is sunny, 72°F"

        return ToolResult(text=weather_text)

    def get_schema(self):
        return {
            "type": "function",
            "function": {
                "name": self.name,
                "description": self.description,
                "parameters": {
                    "type": "object",
                    "properties": {
                        "location": {
                            "type": "string",
                            "description": "City name or zip code"
                        }
                    },
                    "required": ["location"]
                }
            }
        }
```

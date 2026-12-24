"""Generates an image, sharing `/img`'s prompt refinement and `--redo` state."""

from ..ToolBase import ToolResult, tool


@tool(
    name="create_image",
    description=(
        "Draw a picture for the user. Only use it when the user asks for a picture, "
        "drawing, photo or other image. The image is attached to your reply "
        "automatically. Make at most one per reply."
    ),
    expertise_areas=["images", "art"],
    requires=lambda agent, media_backend: media_backend is not None,
)
def create_image(description: str, agent=None, media_backend=None) -> ToolResult:
    """
    Draw a picture.

    Args:
        description: What the picture should show, including any style the user asked for
    """
    # Imported here because plugins import app.agent
    from app.plugins._img_utils.single import doSingleImage

    message, path, _, _ = doSingleImage(description, [], agent, media_backend, {})
    if not path:
        return ToolResult(text=f"Error: {message or 'no image was produced'}")
    return ToolResult(
        text="The image was created and will be attached to your reply. "
        "Don't include a link or placeholder for it.",
        images=[path],
    )

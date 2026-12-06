"""
Bot plugin that upscales an attached image through the media-server's upscaler
backend (POST /images/upscales). Follows /img's argument-parsing conventions,
but the upscaler takes no prompt — just one image, a factor, and a creativity
level.
"""

from typing import Any

from PIL import Image

from app.backends.Ircawp_Backend import Ircawp_Backend
from app.media_backends.MediaBackend import MediaBackend
from app.lib.args import (
    parse_arguments as generic_parse_arguments,
    help_arguments,
    has_invalid_argument,
)
from ._img_utils.single import getLastGeneratedMedia
from .__PluginBase import PluginBase


# Temporary pin: the media-server has no per-media-kind default for upscaler
# backends yet, and reusing `imagegen.backend` (an image backend) is rejected
# with a 400. Drop this and pass model=None once the media-server resolves an
# upscale default the way it does for images.
UPSCALE_BACKEND_ID = "kandinskyimagesr"

# The upscaler only ships these factors; anything else is a 400 from the server.
VALID_SCALES = (1, 2, 4)
DEFAULT_SCALE = 2

# Longest edge accepted on an input image. Larger uploads are rejected outright
# rather than downscaled: resampling would throw away the detail the user is
# asking us to bring back. Enforcing it on the input also keeps every allowed
# factor under the server's 8192px output cap (1280 * 4 = 5120).
MAX_INPUT_EDGE = 1280

# Named presets over the API's 0 (faithful) – 8 (more generated detail) scale.
CREATIVITY_ALIASES = {"none": 0, "low": 4, "high": 8}
DEFAULT_CREATIVITY = CREATIVITY_ALIASES["high"]

MAX_CREATIVITY = 8


ARG_SPECS = {
    "scale": {
        "names": ["--scale"],
        "description": f"Upscale factor: {', '.join(map(str, VALID_SCALES))} "
        f"(1 enhances at native size). Default {DEFAULT_SCALE}",
        "type": str,
    },
    "creativity": {
        "names": ["--creativity"],
        "description": "Generated detail: none (0), low (4), high (8), or an "
        f"integer 0-{MAX_CREATIVITY}. Default high",
        "type": str,
    },
    "last": {
        "names": ["--last"],
        "description": "Upscale the most recently generated image instead of an attachment",
        "type": bool,
    },
    "help": {
        "names": ["--help", "-h"],
        "description": "Show this help message",
        "type": bool,
    },
}


def _resolve_scale(raw: Any) -> int:
    """Normalize a --scale value ("4", "x4", "4x", 4) to an allowed factor.

    Raises ValueError with a user-facing message for anything the upscaler can't
    do, so the caller can echo it straight back to the user.
    """
    if raw is True:  # bare `--scale` with no value attached
        raise ValueError("--scale needs a factor: 1, 2 or 4")

    text = str(raw).strip().lower().strip("x")  # tolerates "2", "x2", "2x"
    if not text.isdigit() or int(text) not in VALID_SCALES:
        allowed = ", ".join(map(str, VALID_SCALES))
        raise ValueError(f"--scale must be one of {allowed} (got '{raw}')")

    return int(text)


def _resolve_creativity(raw: Any) -> int:
    """Normalize a --creativity value ("low", "7") to an integer in 0-8.

    Accepts the named presets (none/low/high) as aliases for the API's numeric
    scale. Raises ValueError for anything outside 0-8 or unrecognized.
    """
    if raw is True:  # bare `--creativity` with no value attached
        raise ValueError("--creativity needs a level: none, low, high, or 0-8")

    text = str(raw).strip().lower()
    if text in CREATIVITY_ALIASES:
        return CREATIVITY_ALIASES[text]

    try:
        level = int(text)
    except ValueError:
        level = None

    if level is None or not 0 <= level <= MAX_CREATIVITY:
        raise ValueError(
            "--creativity must be none, low, high, or an integer 0-"
            f"{MAX_CREATIVITY} (got '{raw}')"
        )

    return level


def _resolve_input_image(
    config: dict, media: list, backend: Ircawp_Backend
) -> tuple[str | None, str | None]:
    """Pick the single image to upscale.

    The upscaler takes exactly one image, so no-attachment and multi-attachment
    both need an explicit answer. Returns (image_path, error) with exactly one
    of the two set.
    """
    if config.get("last", False):
        previous = getLastGeneratedMedia()
        if not previous:
            return None, "No previously generated image to upscale. Run `/img` first."
        backend.console.log(
            "[cyan on black] /upscale --last: using last generated image"
        )
        return previous[0], None

    if not media:
        return (
            None,
            "Attach one image to upscale, or use `/upscale --last` to upscale the "
            "most recent generated image. `/upscale --help` for options.",
        )

    if len(media) > 1:
        return None, f"Upscaling takes exactly one image ({len(media)} attached)."

    return media[0], None


def _input_resolution_error(image_path: str) -> str | None:
    """Return an error message if the input's longest edge exceeds MAX_INPUT_EDGE.

    Returns None when the image is acceptable. An image we cannot open also
    returns None on purpose: that case is left to the media-server, which
    reports "Input is not a readable image" more accurately than we can.
    """
    try:
        with Image.open(image_path) as img:
            width, height = img.size
    except Exception:
        return None

    if max(width, height) <= MAX_INPUT_EDGE:
        return None

    return (
        f"That image is {width}x{height}px — the longest edge has to be "
        f"{MAX_INPUT_EDGE}px or less. I'm not going to downscale it first, "
        f"since that's the detail you're asking me to restore. "
        f"Resize it and attach it again."
    )


def upscale(
    prompt: str,
    media: list,
    backend: Ircawp_Backend,
    media_backend: MediaBackend = None,
) -> tuple[str, str, bool, dict]:
    """Upscale an attached image and return the result as outgoing media."""
    if media_backend is None:
        backend.console.log(
            "[red] /upscale requested but no media server is configured"
        )
        return (
            "Upscaling is not available — no media server is configured on this instance.",
            "",
            False,
            {},
        )

    if has_invalid_argument(prompt, ARG_SPECS):
        backend.console.log(
            "[yellow on black] Detected command-line style arguments in prompt"
        )
        return help_arguments(ARG_SPECS), "", False, {}

    prompt, config, parse_error = generic_parse_arguments(prompt, ARG_SPECS)
    if parse_error:
        return parse_error, "", False, {}

    if config.get("help", False):
        return help_arguments(ARG_SPECS), "", False, {}

    try:
        scale = _resolve_scale(config.get("scale", DEFAULT_SCALE))
        creativity = _resolve_creativity(config.get("creativity", DEFAULT_CREATIVITY))
    except ValueError as e:
        return str(e), "", False, {}

    image_path, error = _resolve_input_image(config, media, backend)
    if error:
        return error, "", False, {}

    resolution_error = _input_resolution_error(image_path)
    if resolution_error:
        backend.console.log(f"[yellow on black] {resolution_error}")
        return resolution_error, "", False, {}

    if prompt:
        backend.console.log("[yellow on black] /upscale takes no prompt; ignoring text")

    backend.console.log(
        f"[green] /upscale {scale}x, creativity {creativity} "
        f"via {media_backend.backend_id} / {UPSCALE_BACKEND_ID}"
    )

    image_path = media_backend.upscale(
        image_path=image_path,
        upscale_factor=scale,
        creativity=creativity,
        model=UPSCALE_BACKEND_ID,
    )

    return (
        "",
        image_path,
        False,
        {
            "upscale_factor": scale,
            "creativity": creativity,
            "upscale_backend": UPSCALE_BACKEND_ID,
        },
    )


plugin = PluginBase(
    name="Image Upscaler",
    description="Upscale or enhance an attached image.",
    triggers=["upscale"],
    system_prompt="",
    emoji_prefix="",
    msg_empty_query="No image provided",
    prompt_required=False,
    media_required=False,
    msg_exception_prefix="UPSCALING PROBLEMS",
    main=upscale,
    use_imagegen=False,
)

"""HTTP client for the ircawp media-server.

Replaces direct backend instantiation with HTTP calls to the media-server.
Maintains the same execute() signature so all plugin call-sites remain unchanged.

Uses the OpenAI-compatible JSON API (POST /images/generations,
POST /images/edits, POST /images/upscales).
"""

import base64
import tempfile
from pathlib import Path

import requests
import urllib3

CONNECT_TIMEOUT = 10
# The server holds a request open for the whole job, model load included.
DEFAULT_REQUEST_TIMEOUT = 900

# Image types the media-server accepts as inline base64 input. Anything else
# falls back to PNG, which the server sniffs anyway.
MIME_BY_EXT = {
    ".png": "image/png",
    ".jpg": "image/jpeg",
    ".jpeg": "image/jpeg",
    ".webp": "image/webp",
}


def image_data_url(path: str) -> str | None:
    """Encode a local image file as a base64 data URL, or None if not a file.

    The media-server rejects external URLs, so every input image has to be
    inlined before it can be posted.
    """
    file_path = Path(path)
    if not file_path.is_file():
        return None

    with open(file_path, "rb") as handle:
        image_b64 = base64.b64encode(handle.read()).decode("ascii")

    mime = MIME_BY_EXT.get(file_path.suffix.lower(), "image/png")
    return f"data:{mime};base64,{image_b64}"


class MediaBackend:
    """HTTP client wrapper for the media-server image generation API."""

    def __init__(
        self,
        server_url: str,
        backend_id: str | None = None,
        edits_backend_id: str | None = None,
        request_timeout: float = DEFAULT_REQUEST_TIMEOUT,
    ):
        """
        Args:
            server_url: Base URL of the media-server (e.g. "http://localhost:8100")
            backend_id: Default backend to use (e.g. "flux2klein")
            edits_backend_id: Optional backend for /images/edits. When set,
                edits use this model instead of backend_id; when None, both
                generations and edits use backend_id.
            request_timeout: Seconds to wait for a job before giving up.
        """
        self.server_url = server_url.rstrip("/")
        self.backend_id = backend_id
        self.edits_backend_id = edits_backend_id or backend_id
        self.request_timeout = request_timeout
        self.last_imagegen_prompt = None

    def execute(
        self,
        prompt: str,
        config: dict = {},
        batch_id=None,
        media=[],
        agent=None,
    ) -> tuple[str, str]:
        """Execute image generation via the media-server.

        Args:
            prompt: Final prompt (refinement should already be done by caller)
            config: Generation config (aspect, scale, remaster, etc.)
            batch_id: Optional batch index for multi-image generation
            media: List of local file paths to input images
            agent: Agent (kept for signature compatibility, not used)

        Returns:
            tuple[str, str]: (local_image_path, final_prompt)
        """
        has_media = len(media) > 0

        # Build JSON body
        body = {
            "prompt": prompt,
            "model": self.backend_id,
            "verbose": True,  # bot-originated requests log full prompts
        }

        # Map config to OpenAI-style params
        if "width" in config and "height" in config:
            body["size"] = f"{config['width']}x{config['height']}"
        elif "aspect" in config:
            # Convert aspect ratio to a size string if max_output_size is provided
            max_size = config.get("max_output_size", 1024)
            aspect = config["aspect"]
            if isinstance(aspect, str) and ":" in aspect:
                parts = aspect.split(":")
                if len(parts) == 2:
                    try:
                        aspect = float(parts[0]) / float(parts[1])
                    except ValueError:
                        aspect = 1.5
            elif isinstance(aspect, (int, float)):
                pass
            else:
                try:
                    aspect = float(aspect)
                except (ValueError, TypeError):
                    aspect = 1.5

            if aspect >= 1.0:
                w, h = max_size, int(max_size / aspect)
            else:
                w, h = int(max_size * aspect), max_size
            body["size"] = f"{w}x{h}"

        if config.get("remaster"):
            body["quality"] = "high"

        # If there are input media, use /images/edits
        if has_media:
            url = f"{self.server_url}/images/edits"
            if self.edits_backend_id:
                body["model"] = self.edits_backend_id
            # Server expects a list of {"image_url": ...} objects, not bare strings
            body["images"] = [
                {"image_url": data_url}
                for data_url in (image_data_url(path) for path in media)
                if data_url is not None
            ]
        else:
            url = f"{self.server_url}/images/generations"

        suffix = f".{batch_id}.png" if batch_id is not None else ".png"
        local_path, revised_prompt = self._post_image_request(url, body, suffix)

        # Get final prompt from revised_prompt if available
        final_prompt = revised_prompt or prompt
        self.last_imagegen_prompt = final_prompt

        return local_path, final_prompt

    def upscale(
        self,
        image_path: str,
        upscale_factor: int | None = None,
        creativity: int | None = None,
        model: str | None = None,
    ) -> str:
        """Upscale or enhance one image via POST /images/upscales (no prompt).

        Args:
            image_path: Local path to the input image
            upscale_factor: 1 (enhance at native size), 2 or 4; None = server default
            creativity: 0 (faithful to input) - 8 (more generated detail);
                None = server default
            model: Upscaler backend id; None = let the server pick its default

        Returns:
            str: Local path to the upscaled image
        """
        data_url = image_data_url(image_path)
        if data_url is None:
            raise RuntimeError(f"Input image not found: {image_path}")

        body: dict = {
            "image": {"image_url": data_url},
            "verbose": True,  # bot-originated requests log full details
        }
        if model:
            body["model"] = model
        if upscale_factor is not None:
            body["upscale_factor"] = upscale_factor
        if creativity is not None:
            body["creativity"] = creativity

        local_path, _ = self._post_image_request(
            f"{self.server_url}/images/upscales", body
        )
        return local_path

    def _post_image_request(
        self, url: str, body: dict, suffix: str = ".png"
    ) -> tuple[str, str | None]:
        """POST a request that returns an image and save the result to a temp file.

        Shared by every image route: same response envelope, same temp-file
        naming, and the same mapping of server errors onto RuntimeError.

        Returns:
            tuple[str, str | None]: (local_image_path, revised_prompt or None)
        """
        # Disable SSL verification for self-signed / private CA certs.
        # Safe for private/home setups; for production, trust the CA instead.
        urllib3.disable_warnings(urllib3.exceptions.InsecureRequestWarning)

        try:
            response = requests.post(
                url,
                json=body,
                verify=False,
                timeout=(CONNECT_TIMEOUT, self.request_timeout),
            )
            response.raise_for_status()

            # Extract the first image from the response
            data = response.json().get("data", [])
            if not data:
                raise ValueError("No image data in response")

            image_bytes = base64.b64decode(data[0].get("b64_json", ""))

            local_path = tempfile.NamedTemporaryFile(
                suffix=suffix, delete=False, dir="/tmp"
            ).name
            with open(local_path, "wb") as handle:
                handle.write(image_bytes)

            return local_path, data[0].get("revised_prompt")

        except requests.exceptions.HTTPError as e:
            raise RuntimeError(_http_error_message(e)) from e
        except requests.exceptions.RequestException as e:
            raise RuntimeError(f"Media server request failed: {e}") from e


def _http_error_message(error: requests.exceptions.HTTPError) -> str:
    """Build a readable message from a failed request, surfacing the server's detail."""
    response = error.response
    if response is None:
        return f"Media server error: {error}"

    try:
        detail = response.json().get("detail")
    except Exception:
        detail = response.text[:200] if hasattr(response, "text") else str(error)

    return f"Media server error ({response.status_code}): {detail}"

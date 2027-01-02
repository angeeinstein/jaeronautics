"""Images in the Markdown people write -- legal texts, team rules, mailings.

Kept: pictures may be wanted one day. But an image is fetched by every reader's browser, with
their session, as soon as the page opens: one pointing at the portal itself could make it do
something in each reader's name (``![x](/forum/logout)`` signed everybody out). So an image may
only come from the portal's static files or from another site; any other address on the portal
-- relative, protocol-relative or absolute -- is shown as its text instead.
"""
import re
from urllib.parse import unquote, urlsplit

# A host name as written plainly: what a browser would rewrite -- percent-encoding, full-width
# or other non-ASCII letters, a login in front, brackets -- is not accepted at all.
_PLAIN_HOST = re.compile(r"[A-Za-z0-9.-]+(:[0-9]{1,5})?")

#: Where on the portal an image may come from: files that do nothing when fetched.
ALLOWED_OWN_PATHS = ("/static/",)


def _own_host():
    from ..security_utils import get_public_base_url

    try:
        return (urlsplit(get_public_base_url()).hostname or "").lower().rstrip(".")
    except Exception:  # noqa: BLE001 -- no app context: every absolute address counts as elsewhere
        return ""


def image_allowed(src):
    """Whether an image address may be fetched by a reader's browser."""
    src = (src or "").strip()
    if not src:
        return False
    if "\\" in src:
        return False
    try:
        parts = urlsplit(src)
    except ValueError:
        return False
    if parts.scheme in ("http", "https") and parts.hostname:
        if not _PLAIN_HOST.fullmatch(parts.netloc or ""):
            return False  # it could be the portal, written so it does not look like it
        own = _own_host()
        host = parts.hostname.lower().rstrip(".")
        if not own:
            return False  # which site is ours is not known here: none counts as another
        if host != own:
            if any(label.startswith("xn--") for label in host.split(".")) and not own.startswith("xn--"):
                # An encoded name (as the renderer writes non-ASCII ones) could read as ours.
                return False
            return True  # another site: it cannot act in the reader's name here
        path = parts.path or "/"
    elif parts.scheme or parts.netloc or src.startswith("//"):
        return False  # data:, javascript:, protocol-relative and the like
    elif not parts.path.startswith("/"):
        return False  # relative to the page it is on: that is wherever the text is shown
    else:
        path = parts.path
    # As a browser reads it: %2e%2e is "..". No dot segments, nothing left encoded.
    decoded = unquote(path)
    if "%" in decoded or any(segment in (".", "..") for segment in decoded.split("/")):
        return False
    return any(decoded.startswith(prefix) for prefix in ALLOWED_OWN_PATHS)


def _guard(state):
    for block in state.tokens:
        for token in block.children or ():
            if token.type == "image" and not image_allowed(token.attrGet("src")):
                # Shown as its text: what it says stays, nothing is fetched.
                token.type, token.tag, token.attrs = "text", "", {}
                token.content = token.content or ""
                token.children = None


def guard_images(markdown):
    """Register the image check on a MarkdownIt renderer; returns it."""
    markdown.core.ruler.push("guard_images", _guard)
    return markdown

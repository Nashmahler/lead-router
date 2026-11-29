"""Domain normalization and the Clay website mismatch check."""
import re


def normalize_domain(value):
    """'https://www.Figma.com/' -> 'figma.com'. Returns None for empty input."""
    if value is None:
        return None
    text = str(value).strip().lower()
    if not text:
        return None
    text = re.sub(r"^[a-z][a-z0-9+.-]*://", "", text)  # scheme
    text = re.split(r"[/?#]", text, maxsplit=1)[0]     # path, query, fragment
    text = text.rsplit("@", 1)[-1]                     # user@ prefix
    text = text.split(":", 1)[0]                       # port
    text = text.rstrip(".")
    if text.startswith("www."):
        text = text[4:]
    return text or None


def website_mismatch(requested_domain, clay_website):
    """Return a review note if Clay's website differs from the requested domain, else None.

    Flag only: some mismatches are real (notion.so redirects to notion.com).
    """
    requested = normalize_domain(requested_domain)
    website = normalize_domain(clay_website)
    if website is None:
        return f"Clay returned no website for {requested}"
    if website != requested:
        return f"Clay website {website} doesn't match {requested}"
    return None

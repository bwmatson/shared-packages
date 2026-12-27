"""HTML formatting and link extraction."""

from urllib.parse import urljoin

_SKIP_HREF_PREFIXES = ("#", "javascript:", "mailto:", "tel:")


def prettify_html(content: str) -> str:
    """Pretty-print an HTML document, returning it unchanged if it can't be parsed.
    Only for HTML: the parser accepts other text and corrupts it. Needs `file-save`."""
    import lxml.html

    try:
        tree = lxml.html.fromstring(content)
        return lxml.html.tostring(tree, pretty_print=True, encoding="unicode")
    except Exception:
        return content


def extract_links(html: str, base_url: str) -> list[str]:
    """Absolute <a href> links in document order, without duplicates."""
    from selectolax.lexbor import LexborHTMLParser

    tree = LexborHTMLParser(html)
    seen: set[str] = set()
    links: list[str] = []
    for node in tree.css("a[href]"):
        href = (node.attributes.get("href") or "").strip()
        if not href or href.startswith(_SKIP_HREF_PREFIXES):
            continue
        absolute = urljoin(base_url, href)
        if absolute not in seen:
            seen.add(absolute)
            links.append(absolute)
    return links

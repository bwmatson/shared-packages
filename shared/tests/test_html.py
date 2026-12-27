from shared.html import extract_links


def test_extract_links_resolves_dedupes_and_skips_non_navigable_hrefs():
    html = """
    <a href="/a">first</a>
    <a href="/a">duplicate of first</a>
    <a href="https://other.example.com/b">absolute, different host</a>
    <a href="#section">fragment</a>
    <a href="javascript:void(0)">js</a>
    <a href="mailto:someone@example.com">mail</a>
    <a href="tel:+15555555555">tel</a>
    <a href="">empty</a>
    <a>no href at all</a>
    """

    assert extract_links(html, "https://example.com/page") == [
        "https://example.com/a",
        "https://other.example.com/b",
    ]

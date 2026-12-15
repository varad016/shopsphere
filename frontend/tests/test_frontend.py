from html.parser import HTMLParser
from pathlib import Path
import re

FRONTEND_DIR = Path(__file__).resolve().parents[1]

EXPECTED_HTML_PAGES = (
    "index.html",
    "product.html",
    "cart.html",
    "checkout.html",
    "order.html",
    "orders.html",
    "login.html",
)


class _StrictHtmlInspector(HTMLParser):
    def __init__(self) -> None:
        super().__init__()
        self.inline_scripts: list[str] = []
        self.inline_event_attrs: list[str] = []
        self.external_urls: list[str] = []
        self.local_assets: list[str] = []
        self._in_script = False
        self._script_buf: list[str] = []

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        attr_map = dict(attrs)
        for name, val in attrs:
            if name.lower().startswith("on"):
                self.inline_event_attrs.append(f"{tag}[{name}]")
            if name.lower() in ("src", "href") and val:
                if val.startswith(("http://", "https://", "//")):
                    self.external_urls.append(val)
                elif val.startswith(("/css/", "/js/", "/assets/")):
                    self.local_assets.append(val)
        if tag.lower() == "script":
            self._in_script = True
            self._script_buf = []
            if "src" not in attr_map:
                self.inline_scripts.append("<script without src>")

    def handle_data(self, data: str) -> None:
        if self._in_script and data.strip():
            self._script_buf.append(data.strip())

    def handle_endtag(self, tag: str) -> None:
        if tag.lower() == "script" and self._in_script:
            if self._script_buf:
                self.inline_scripts.append(" ".join(self._script_buf))
            self._in_script = False
            self._script_buf = []


def test_all_pages_exist_without_inline_scripts_or_external_urls() -> None:
    for page_name in EXPECTED_HTML_PAGES:
        html_path = FRONTEND_DIR / page_name
        assert html_path.is_file(), f"Missing {page_name}"
        inspector = _StrictHtmlInspector()
        inspector.feed(html_path.read_text(encoding="utf-8"))

        assert inspector.inline_scripts == [], f"Inline scripts in {page_name}: {inspector.inline_scripts}"
        assert inspector.inline_event_attrs == [], f"Inline event attrs in {page_name}"
        assert inspector.external_urls == [], f"External URLs in {page_name}: {inspector.external_urls}"
        for asset in inspector.local_assets:
            assert (FRONTEND_DIR / asset.lstrip("/")).is_file(), f"Missing asset {asset} referenced by {page_name}"


def test_js_uses_textcontent_not_innerhtml_and_relative_api_paths() -> None:
    js_files = sorted((FRONTEND_DIR / "js").glob("*.js"))
    assert len(js_files) >= 9

    forbidden_dom_sinks = re.compile(r"\b(innerHTML|outerHTML|insertAdjacentHTML|document\.write)\b")
    external_url = re.compile(r"https?://")

    for js_file in js_files:
        text = js_file.read_text(encoding="utf-8")
        assert not forbidden_dom_sinks.search(text), f"Forbidden DOM sink in {js_file.name}"
        assert not external_url.search(text), f"External URL in {js_file.name}"

    api_text = (FRONTEND_DIR / "js" / "api.js").read_text(encoding="utf-8")
    assert 'path.startsWith("/api/")' in api_text

    checkout_text = (FRONTEND_DIR / "js" / "checkout.js").read_text(encoding="utf-8")
    assert "Idempotency-Key" in checkout_text
    assert 'order.status === "CONFIRMED"' in checkout_text
    assert 'order.status === "PENDING"' in checkout_text
    assert "failure_reason" in checkout_text

    order_text = (FRONTEND_DIR / "js" / "order.js").read_text(encoding="utf-8")
    assert 'order.status === "PENDING"' in order_text
    assert "setTimeout" in order_text


def test_nginx_template_routing_gzip_health_and_security_headers() -> None:
    tpl = (FRONTEND_DIR / "nginx.conf.template").read_text(encoding="utf-8")

    assert "http://${CATALOG_UPSTREAM}" in tpl
    assert "http://${ORDER_UPSTREAM}" in tpl
    for route in ("/api/auth", "/api/products", "/api/cart", "/api/orders", "/healthz"):
        assert f"location {route}" in tpl or f"location = {route}" in tpl

    # Inventory must never be exposed
    assert "inventory" not in tpl.lower()
    assert "location /internal/" in tpl
    assert "return 404;" in tpl

    # Gzip and security headers (no unsafe-inline)
    assert "gzip on;" in tpl
    assert "Content-Security-Policy" in tpl
    assert "script-src 'self'" in tpl
    assert "unsafe-inline" not in tpl
    assert "X-Content-Type-Options" in tpl
    assert "X-Frame-Options" in tpl

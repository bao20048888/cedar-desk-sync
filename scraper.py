import logging
import re
import time
from dataclasses import dataclass
from hashlib import sha256
from html import escape
from pathlib import Path
from typing import Iterator
from urllib.parse import unquote, urlparse

import httpx
from bs4 import BeautifulSoup
from markdownify import MarkdownConverter


SUPPORT_HOST = "support.optisigns.com"
ARTICLES_URL = f"https://{SUPPORT_HOST}/api/v2/help_center/en-us/articles.json"
NOISE = "nav, footer, script, style, noscript, [role=navigation], .ad, .ads, .advertisement"
LOG = logging.getLogger(__name__)


class ArticleMarkdown(MarkdownConverter):
    def convert_a(self, el, text, parent_tags):
        link = super().convert_a(el, text, parent_tags)
        anchor = el.get("name") or el.get("id")
        return f'<a id="{escape(anchor, quote=True)}"></a>{link}' if anchor else link

    def convert_pre(self, el, text, parent_tags):
        code = el.find("code", recursive=False) or el
        language = next(
            (label[9:] for label in code.get("class", []) if label.startswith("language-")),
            "",
        )
        content = el.get_text().strip("\n")
        longest = max((len(run) for run in re.findall(r"`+", content)), default=0)
        fence = "`" * max(3, longest + 1)
        return f"\n\n{fence}{language}\n{content}\n{fence}\n\n"


@dataclass(frozen=True)
class Article:
    id: str
    url: str
    title: str
    body: str

    @property
    def header(self) -> str:
        return f"# {self.title}\n\nArticle URL: {self.url}\n\n"

    @property
    def markdown(self) -> str:
        return self.header + self.body + "\n"

    @property
    def digest(self) -> str:
        return sha256(self.markdown.encode("utf-8")).hexdigest()

    @property
    def filename(self) -> str:
        path = unquote(urlparse(self.url).path).rstrip("/")
        slug = path.rsplit("/", 1)[-1].removeprefix(f"{self.id}-")
        slug = re.sub(r"[^a-z0-9]+", "-", slug.lower()).strip("-")[:80]
        return f"{self.id}-{slug}.md" if slug and slug != self.id else f"{self.id}.md"


def clean_article(item: dict) -> Article:
    soup = BeautifulSoup(item["body"] or "", "html.parser")
    for element in soup.select(NOISE):
        element.decompose()

    converter = ArticleMarkdown(heading_style="ATX", bullets="-", wrap=False)
    body = converter.convert_soup(soup).strip()
    return Article(str(item["id"]), item["html_url"], " ".join(item["title"].split()), body)


def fetch_page(client: httpx.Client, url: str, params: dict | None) -> dict:
    for attempt in range(4):
        try:
            response = client.get(url, params=params)
            response.raise_for_status()
            return response.json()
        except (httpx.TransportError, httpx.HTTPStatusError) as error:
            if isinstance(error, httpx.HTTPStatusError):
                status = error.response.status_code
                if status not in (429, 500, 502, 503, 504):
                    raise
                retry_after = error.response.headers.get("Retry-After", "")
            else:
                retry_after = ""
            if attempt == 3:
                raise
            time.sleep(int(retry_after) if retry_after.isdecimal() else 2**attempt)


def scrape_articles(client: httpx.Client) -> Iterator[Article]:
    url = ARTICLES_URL
    params = {"page[size]": 30, "sort_by": "created_at", "sort_order": "desc"}
    seen_urls = set()
    seen_ids = set()
    while url:
        parsed = urlparse(url)
        if parsed.scheme != "https" or parsed.netloc != SUPPORT_HOST or url in seen_urls:
            raise ValueError(f"Invalid Zendesk pagination URL: {url}")
        seen_urls.add(url)
        page = fetch_page(client, url, params)
        for item in page["articles"]:
            article = clean_article(item)
            if not article.body:
                LOG.warning("Ignoring article %s with an empty body", article.id)
            elif article.id not in seen_ids:
                seen_ids.add(article.id)
                yield article

        url = page["links"]["next"] if page["meta"]["has_more"] else None
        if page["meta"]["has_more"] and not url:
            raise ValueError("Zendesk indicated more articles without a next page URL")
        params = None


def save_articles(articles: list[Article], output: Path) -> None:
    output.mkdir(parents=True, exist_ok=True)
    for article in articles:
        (output / article.filename).write_text(article.markdown, encoding="utf-8", newline="\n")

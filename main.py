import argparse
import logging
import os
from pathlib import Path

import httpx
from dotenv import load_dotenv
from google import genai
from google.genai import errors, types

from scraper import save_articles, scrape_articles


LOG = logging.getLogger(__name__)


def main() -> int:
    parser = argparse.ArgumentParser(description="Refresh the support knowledge base once.")
    parser.add_argument("--scrape-only", action="store_true", help="Save Markdown without Gemini.")
    parser.add_argument("--output", type=Path, default=Path("articles"), help="Markdown output folder.")
    args = parser.parse_args()

    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    logging.getLogger("httpx").setLevel(logging.WARNING)
    logging.getLogger("httpx2").setLevel(logging.WARNING)
    load_dotenv()
    api_key = os.getenv("GEMINI_API_KEY") or os.getenv("API_KEY")
    if not args.scrape_only and not api_key:
        parser.error("set GEMINI_API_KEY or API_KEY in the environment, or use --scrape-only")

    try:
        with httpx.Client(timeout=35) as source:
            articles = list(scrape_articles(source))
        if len(articles) < 30:
            raise ValueError(f"Expected at least 30 usable articles, got {len(articles)}")
        save_articles(articles, args.output)
        LOG.info("scraped=%d markdown_files=%d", len(articles), len(articles))
        if args.scrape_only:
            return 0

        from vector_sync import get_store_name, sync_articles

        http_options = types.HttpOptions(
            timeout=45_000,
            retry_options=types.HttpRetryOptions(attempts=4, http_status_codes=[429, 500, 502, 503, 504]),
        )
        with genai.Client(api_key=api_key, http_options=http_options) as client:
            store = get_store_name(client, os.getenv("FILE_SEARCH_STORE"))
            LOG.info("file_search_store=%s", store)
            counts = sync_articles(client, store, articles)
        LOG.info(
            "added=%d updated=%d skipped=%d failed=%d uploaded_files=%d embedded_chunks=%d",
            counts["added"], counts["updated"], counts["skipped"], counts["failed"],
            counts["embedded"], counts["embedded"],
        )
        return int(bool(counts["failed"]))
    except (httpx.HTTPError, errors.APIError, OSError, ValueError, RuntimeError) as error:
        LOG.error("Sync failed: %s", error)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())

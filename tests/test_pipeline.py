import unittest
from types import SimpleNamespace
from unittest.mock import Mock

import httpx
from google.genai import types

from scraper import Article, clean_article, scrape_articles
from vector_sync import CHUNK_TOKENS, ENCODING, SOURCE, split_for_index, sync_article


SOURCE_URL = "https://support.optisigns.com/hc/en-us/articles/42-sample"


def stored(name, article, *, state=types.DocumentState.STATE_ACTIVE, digest=None):
    tags = {"source": SOURCE, "article_id": article.id, "sha256": digest or article.digest, "part": "1"}
    return types.Document(
        name=name,
        state=state,
        custom_metadata=[types.CustomMetadata(key=key, string_value=value) for key, value in tags.items()],
    )


def upload_result(name="fileSearchStores/demo/documents/file-new", error=None):
    return SimpleNamespace(
        name="fileSearchStores/demo/operations/upload", done=True, error=error,
        response=SimpleNamespace(document_name=name) if not error else None,
    )


class ScraperTests(unittest.TestCase):
    def test_clean_article_keeps_document_structure(self):
        article = clean_article({
            "id": 42, "html_url": SOURCE_URL, "title": "Sample",
            "body": '<nav>Menu</nav><h2>Steps</h2><p><a href="../related">Guide</a></p>'
                    '<p><a href="#Example">Example</a></p><p><a name="Example"></a></p>'
                    '<pre><code class="language-python">if True:\n    print("```")</code></pre>'
                    '<div class="advertisement">Ad</div>',
        })

        self.assertEqual(article.filename, "42-sample.md")
        self.assertIn(f"Article URL: {SOURCE_URL}", article.markdown)
        self.assertIn("## Steps\n\n[Guide](../related)", article.markdown)
        self.assertIn('[Example](#Example)\n\n<a id="Example"></a>', article.markdown)
        self.assertIn('````python\nif True:\n    print("```")\n````', article.markdown)
        self.assertNotIn("Menu", article.body)
        self.assertNotIn("Ad", article.body)

    def test_cursor_pagination_deduplicates_article_ids(self):
        first = {"id": 42, "html_url": SOURCE_URL, "title": "Sample", "body": "<p>One</p>"}
        second = {**first, "id": 43, "title": "Second"}

        def respond(request):
            if "page[after]" in request.url.params:
                return httpx.Response(200, json={
                    "articles": [first, second], "meta": {"has_more": False}, "links": {},
                })
            self.assertEqual(request.url.params["page[size]"], "30")
            return httpx.Response(200, json={
                "articles": [first],
                "meta": {"has_more": True},
                "links": {"next": "https://support.optisigns.com/api/v2/help_center/articles?page%5Bafter%5D=more"},
            })

        with httpx.Client(transport=httpx.MockTransport(respond)) as client:
            self.assertEqual([article.id for article in scrape_articles(client)], ["42", "43"])


class VectorSyncTests(unittest.TestCase):
    def setUp(self):
        self.client = Mock()
        self.article = Article("42", SOURCE_URL, "Sample", "An updated answer.")
        self.store = "fileSearchStores/demo"
        self.upload = self.client.file_search_stores.upload_to_file_search_store
        self.delete = self.client.file_search_stores.documents.delete

    def test_new_article_uploads_once_and_then_skips(self):
        entry = stored(f"{self.store}/documents/file-new", self.article)
        self.upload.return_value = upload_result()

        self.assertEqual(sync_article(self.client, self.store, self.article, []), ("added", 1))
        self.assertEqual(sync_article(self.client, self.store, self.article, [entry]), ("skipped", 0))
        self.upload.assert_called_once()
        config = self.upload.call_args.kwargs["config"]
        self.assertIn({"key": "sha256", "string_value": self.article.digest}, config["custom_metadata"])
        self.assertEqual(config["chunking_config"]["white_space_config"]["max_overlap_tokens"], 0)
        self.delete.assert_not_called()

    def test_update_preserves_previous_file_until_indexing_completes(self):
        old = stored(f"{self.store}/documents/file-old", self.article, digest="old-sha")
        self.upload.return_value = upload_result(error={"message": "index failed"})

        with self.assertRaisesRegex(RuntimeError, "failed"):
            sync_article(self.client, self.store, self.article, [old])
        self.delete.assert_not_called()

        self.upload.return_value = upload_result()
        self.assertEqual(sync_article(self.client, self.store, self.article, [old]), ("updated", 1))
        self.delete.assert_called_once_with(name=old.name, config={"force": True})

    def test_large_articles_keep_source_url_in_each_chunk(self):
        article = Article("42", SOURCE_URL, "Sample", "Words in a paragraph.\n\n" * 900)
        parts = split_for_index(article)
        self.assertGreater(len(parts), 1)
        self.assertTrue(all(part.startswith(article.header) for part in parts))
        self.assertTrue(all(len(ENCODING.encode_ordinary(part)) <= CHUNK_TOKENS + 1 for part in parts))
        self.assertEqual(sum(part.count("Words in a paragraph.") for part in parts), 900)

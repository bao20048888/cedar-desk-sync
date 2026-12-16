import logging
import time
from collections import Counter, defaultdict
from concurrent.futures import ThreadPoolExecutor, as_completed
from io import BytesIO
from pathlib import Path

from google import genai
from google.genai import errors, types
from tiktoken import get_encoding

from scraper import Article


LOG = logging.getLogger(__name__)
SOURCE = "support-markdown-en-us"
STORE_NAME = "Cedar Desk Knowledge Base"
CHUNK_TOKENS = 420
INDEX_CHUNK_TOKENS = 512
ENCODING = get_encoding("cl100k_base")


def split_for_index(article: Article) -> list[str]:
    """Repeat the source URL in every part so retrieved text can cite its article."""
    header = article.header
    remaining = article.body
    parts = []

    while len(ENCODING.encode_ordinary(header + remaining)) > CHUNK_TOKENS:
        low, high = 1, len(remaining)
        while low < high:
            middle = (low + high + 1) // 2
            if len(ENCODING.encode_ordinary(header + remaining[:middle])) <= CHUNK_TOKENS:
                low = middle
            else:
                high = middle - 1

        cut = low
        for separator in ("\n\n", "\n", " "):
            boundary = remaining.rfind(separator, low // 2, low)
            if boundary > 0:
                cut = boundary
                break

        parts.append(header + remaining[:cut].rstrip() + "\n")
        remaining = remaining[cut:].lstrip("\r\n ")

    parts.append(header + remaining + "\n")
    return parts


def get_store_name(client: genai.Client, configured_name: str | None) -> str:
    if configured_name:
        return configured_name

    matches = [store.name for store in client.file_search_stores.list() if store.display_name == STORE_NAME]
    if len(matches) > 1:
        raise ValueError("Multiple matching stores found. Set FILE_SEARCH_STORE to select one.")
    name = matches[0] if matches else client.file_search_stores.create(config={
        "display_name": STORE_NAME,
        "embedding_model": "models/gemini-embedding-2",
    }).name
    if not name:
        raise RuntimeError("Gemini did not return a File Search store name")
    return name


def metadata(document: types.Document) -> dict[str, str]:
    return {item.key: item.string_value for item in document.custom_metadata or [] if item.key and item.string_value}


def wait_until_active(client: genai.Client, document: types.Document) -> None:
    deadline = time.monotonic() + 180
    while document.state == types.DocumentState.STATE_PENDING and time.monotonic() < deadline:
        time.sleep(4)
        document = client.file_search_stores.documents.get(name=document.name)
    if document.state != types.DocumentState.STATE_ACTIVE:
        raise RuntimeError(f"Document {document.name} did not become active: {document.state}")


def upload_part(
    client: genai.Client, store: str, filename: str, text: str, tags: dict[str, str]
) -> types.UploadToFileSearchStoreOperation:
    with BytesIO(text.encode("utf-8")) as file:
        return client.file_search_stores.upload_to_file_search_store(
            file=file,
            file_search_store_name=store,
            config={
                "display_name": filename,
                "mime_type": "text/markdown",
                "custom_metadata": [{"key": key, "string_value": value} for key, value in tags.items()],
                "chunking_config": {
                    "white_space_config": {"max_tokens_per_chunk": INDEX_CHUNK_TOKENS, "max_overlap_tokens": 0},
                },
            },
        )


def wait_for_upload(client: genai.Client, operation: types.UploadToFileSearchStoreOperation) -> None:
    deadline = time.monotonic() + 180
    while not operation.done and time.monotonic() < deadline:
        time.sleep(4)
        operation = client.operations.get(operation)
    if not operation.done or operation.error or not operation.response or not operation.response.document_name:
        raise RuntimeError(f"Gemini indexing did not complete: {operation.error or operation.name}")


def sync_article(
    client: genai.Client, store: str, article: Article, previous: list[types.Document]
) -> tuple[str, int]:
    digest = article.digest
    parts = split_for_index(article)
    current = defaultdict(list)
    for document in previous:
        tags = metadata(document)
        if tags["sha256"] == digest:
            current[tags["part"]].append(document)

    kept = set()
    uploads = []
    for number, text in enumerate(parts, start=1):
        documents = current[str(number)]
        active = next((item for item in documents if item.state == types.DocumentState.STATE_ACTIVE), None)
        if active:
            kept.add(active.name)
            continue

        pending = next((item for item in documents if item.state == types.DocumentState.STATE_PENDING), None)
        if pending:
            wait_until_active(client, pending)
            kept.add(pending.name)
            continue

        name = article.filename if len(parts) == 1 else f"{Path(article.filename).stem}-part-{number}.md"
        operation = upload_part(
            client, store, name, text,
            {"source": SOURCE, "article_id": article.id, "sha256": digest, "part": str(number)},
        )
        uploads.append(operation)

    for operation in uploads:
        wait_for_upload(client, operation)

    # Keep the prior version searchable until every part of the replacement is indexed.
    stale = [document for document in previous if document.name not in kept]
    updated = any(metadata(document)["sha256"] != digest for document in stale)
    for document in stale:
        try:
            client.file_search_stores.documents.delete(name=document.name, config={"force": True})
        except errors.APIError as error:
            if error.code != 404:
                raise

    if updated:
        return "updated", len(uploads)
    return ("added" if uploads else "skipped"), len(uploads)


def sync_articles(client: genai.Client, store: str, articles: list[Article]) -> Counter:
    previous = defaultdict(list)
    for document in client.file_search_stores.documents.list(parent=store, config={"page_size": 20}):
        tags = metadata(document)
        if document.name and tags.get("source") == SOURCE and {"article_id", "sha256", "part"} <= tags.keys():
            previous[tags["article_id"]].append(document)

    counts = Counter()
    with ThreadPoolExecutor(max_workers=16) as pool:
        jobs = {
            pool.submit(sync_article, client, store, article, previous[article.id]): article
            for article in articles
        }
        for job in as_completed(jobs):
            article = jobs[job]
            try:
                status, uploaded = job.result()
            except Exception as error:
                counts["failed"] += 1
                LOG.error("Article %s failed: %s", article.id, error)
            else:
                counts[status] += 1
                counts["embedded"] += uploaded
                if status != "skipped":
                    LOG.info("%s article=%s uploaded_files=%d", status, article.id, uploaded)
    return counts

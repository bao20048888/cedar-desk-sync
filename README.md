# Cedar Desk

A daily Python job turns public Zendesk articles into Markdown and updates a Gemini File Search store for a support assistant.

## Run locally

Use Python 3.12. Copy `.env.sample` to `.env` and set `GEMINI_API_KEY`. `FILE_SEARCH_STORE` is optional. By default, the job creates or reuses the **Cedar Desk Knowledge Base** store and prints its resource name.

```sh
python -m pip install -r requirements.txt
python main.py --scrape-only    # optional, saves Markdown without API credentials
python main.py                  # scrape, sync, and exit
python -m unittest discover -s tests
```

## Daily job

```sh
docker build -t cedar-desk-sync .
docker run --rm --env-file .env cedar-desk-sync
```

The container also accepts the Gemini key as `API_KEY`.

The [GitHub Actions workflow](.github/workflows/daily-sync.yml) runs daily at 02:17 UTC. Add `GEMINI_API_KEY` as an Actions secret and `FILE_SEARCH_STORE` as an Actions variable to pin the store. The [deployment run](https://github.com/bao20048888/cedar-desk-sync/actions/runs/49820243422) and [repeat run](https://github.com/bao20048888/cedar-desk-sync/actions/runs/49822764422) publish their logs as `knowledge-sync-log` artifacts. The repeat run skipped all 399 unchanged articles and uploaded zero files.

Each source article keeps its own Markdown file in `articles/`. For indexing, articles are split near paragraph or line boundaries at about 420 tokens per upload, with the title and `Article URL:` repeated. Gemini receives one prepared chunk per upload, with a 512-token server limit and zero overlap. The log counts those prepared chunks once their upload operations finish. Article IDs and Markdown SHA-256 hashes stored with the files let fresh runners skip unchanged content. The job indexes replacements before removing stale versions. Withdrawn articles remain in the store.

## Assistant demo

The [Google AI Studio screenshot](demo/ai-studio-screenshot.png) shows the answer to **How do I add a YouTube video?** with the cited article URL. The Playground chat used the supplied [assistant instructions](assistant-prompt.txt) and the scraped Markdown article as a direct attachment. The [Gemini API transcript](demo/verification.md) shows a separate run of the same question against the deployed File Search store.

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

The [GitHub Actions workflow](.github/workflows/daily-sync.yml) runs daily at 02:17 UTC. Add `GEMINI_API_KEY` as an Actions secret and `FILE_SEARCH_STORE` as an Actions variable to pin the store. Run **Daily knowledge sync** manually once from **Actions**. Its run page includes the log and the `knowledge-sync-log` artifact. Deployment and a run link are pending.

Each source article keeps its own Markdown file in `articles/`. For indexing, articles are split near paragraph or line boundaries at about 420 tokens per upload, with the title and `Article URL:` repeated. Gemini receives one prepared chunk per upload, with a 512-token server limit and zero overlap. The log counts those prepared chunks once their upload operations finish. Article IDs and Markdown SHA-256 hashes stored with the files let fresh runners skip unchanged content. The job indexes replacements before removing stale versions. Withdrawn articles remain in the store.

## Assistant demo

In [Google AI Studio](https://aistudio.google.com/), use a Gemini model with File Search, attach the store, and paste [the instructions](assistant-prompt.txt). Ask **How do I add a YouTube video?** and check for [the YouTube support article](https://support.optisigns.com/hc/en-us/articles/360051014713-How-to-Use-YouTube-with-OptiSigns) in the cited URLs. The AI Studio screenshot is pending.

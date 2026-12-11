# Indian parliament questions: search, API and MCP

> **This is an experiment built on the work of [Piyush Zaware](https://github.com/pzaware19).** The original is the **[Parliament Questions Repository](https://parliament-questions.pages.dev)** ([source](https://github.com/pzaware19/parliament-questions)), where Piyush brought together, cleaned, grouped and tagged the questions and answers of both Houses. If you want to browse or search them, go there. This project only adds an API and an MCP server, so that AI agents can use them too.

Lok Sabha (Jul 2015 – Apr 2026) and Rajya Sabha (Jul 1995 – Apr 2025) questions and answers in Postgres, with hybrid vector + keyword search. No Docker, and nothing external is called at query time.

    agents / browsers → nginx (HTTPS, rate limit) → pq-api :8600 → Postgres search_questions() → embed_query() → pq-embedder :8601 (bge-m3 on CPU)

## 1. Set up the server

    git clone <this repo> ~/parliament-qs && cd ~/parliament-qs
    bash deploy/check_server.sh        # read-only
    sudo bash deploy/setup.sh          # installs to /opt/parliament-qs; safe to re-run

To update later: `git pull && sudo bash deploy/setup.sh`.

## 2. Load the data

Use `tmux`, as some steps are long. Every step can be re-run.

    sudo pq-run pipeline/01_download.py       # 1.3 GB
    sudo pq-run pipeline/02_normalise.py      # writes /opt/parliament-qs/data/questions.csv.gz and report.json
    sudo pq-run pipeline/03_load.py
    read -rs DEEPINFRA_API_KEY && export DEEPINFRA_API_KEY      # paste the key, press Enter
    sudo -E pq-run pipeline/04_embed.py check   # must say "Match"
    sudo -E pq-run pipeline/04_embed.py run     # about $4; stops at $20
    sudo pq-run pipeline/05_index.py            # uses 6 GB RAM while building (PQ_INDEX_MEM=... with sudo -E to change)
    sudo pq-run tests/run_eval.py               # search quality and speed

## 3. Put it online

Point a domain at the box. These steps assume nginx already serves ports 80 and 443. Then:

    sudo sed 's/YOUR.DOMAIN/questions.example.org/' deploy/nginx.conf | sudo tee /etc/nginx/sites-available/parliament-qs
    sudo ln -s ../sites-available/parliament-qs /etc/nginx/sites-enabled/ && sudo nginx -t && sudo systemctl reload nginx
    sudo apt install certbot python3-certbot-nginx && sudo certbot --nginx -d questions.example.org

## Use it

    claude mcp add --transport http parliament https://questions.example.org/mcp
    curl 'https://questions.example.org/search?q=metro+pune&date_from=2020-01-01'

REST docs are at `/docs`. In claude.ai, add the `/mcp` URL as a custom connector.

| MCP tool | REST |
|---|---|
| `search_questions` | `GET /search` |
| `get_question` | `GET /questions/{id}` |
| `count_questions` | `GET /stats` |
| `list_filters` | `GET /filters` |

In SQL: `SELECT * FROM search_questions('metro pune', p_house => 'LS', p_from => '2020-01-01');`

## Operating

- Logs: `journalctl -u pq-api -u pq-embedder`
- Backup: `sudo -u pq pg_dump -Fc -p PORT parliament > parliament.dump`
- If the model server is down, searches fall back to keywords and say so in `search_mode`.
- Tuning: if this Postgres is not shared with much else, `shared_buffers = 8GB` helps (needs a restart).

## Known gaps in the data

- About a third of Rajya Sabha questions, mostly 2012–2020, have no text (`has_text: false`), and no Rajya Sabha question has a PDF link.
- Text is machine-extracted from PDFs. Some Hindi is garbled (`legacy_font: true`).
- Only the first 12 chunks (about 20,000 characters) of a question are embedded. The full text is stored; keyword search covers the first 100,000 characters of the answer.

## Tests

    uv sync && tests/local_pg.sh EMPTY_DIR     # throwaway Postgres on port 55432 (macOS, Postgres.app)
    EMBEDDER_FAKE=1 uv run uvicorn app.embedder:app --port 8601 &
    export PGHOST=/tmp PGPORT=55432 PGUSER=pq PGDATABASE=parliament
    # needs data/sample: a few hundred source rows
    uv run python pipeline/02_normalise.py --sample && uv run python pipeline/03_load.py
    uv run python pipeline/04_embed.py run --provider local && PQ_INDEX_MEM=256MB uv run python pipeline/05_index.py
    PYTHONPATH=. uv run pytest tests

## Credits

**[Piyush Zaware](https://github.com/pzaware19)** created the [Parliament Questions Repository](https://parliament-questions.pages.dev), which this project is based on. The idea, the choice of sources, and the party tags, scheme tags and ministry grouping used here are all Piyush's work. Any mistakes added along the way are ours; please report them here rather than to Piyush.

The question and answer text comes from the datasets that site is built on:

- Lok Sabha: [OpenSansad Lok Sabha Q&A](https://huggingface.co/datasets/opensansad/lok-sabha-qa) by Sammit Jain, [CC BY 4.0](https://creativecommons.org/licenses/by/4.0/). Changes made here: cleaned up, split into chunks and tagged.
- Rajya Sabha: [anudit/rajyasabha-qa](https://huggingface.co/datasets/anudit/rajyasabha-qa), MIT.

The original records are published by Parliament at [sansad.in](https://sansad.in). This is an independent project, not an official Government of India or Parliament service.

## License

The code in this repository is under the [MIT License](LICENSE). That does not cover the data, which stays under its own terms, as above.

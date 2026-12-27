import json
import sys
from pathlib import Path

from app.core.config import get_settings
from app.core.search_dependencies import close_vector_store, get_vector_store, make_embedder
from app.services.ingestion.indexer import job_folder, search_job

# Measures search quality on questions you wrote yourself. The file is a JSON list:
# [{"query": "where is login handled", "file": "backend/routes/auth.js"}]


def main() -> int:
    if len(sys.argv) != 3:
        print("Usage: python -m scripts.eval_search <job_id> questions.json")
        return 2
    settings = get_settings()
    folder = job_folder(settings.workspace_dir, sys.argv[1])
    questions = json.loads(Path(sys.argv[2]).read_text(encoding="utf-8"))
    embedder, store = make_embedder(settings), get_vector_store()

    found, reciprocal = 0, 0.0
    for item in questions:
        hits = search_job(folder, item["query"], embedder, store, limit=5)
        rank = next((n for n, h in enumerate(hits, 1) if h.file_path == item["file"]), None)
        print(f"{'rank ' + str(rank) if rank else 'MISS  '}  {item['query']}")
        if rank:
            found += 1
            reciprocal += 1 / rank
    close_vector_store()
    # Recall@5: how often the right file shows up. MRR: how near the top it is.
    print(f"Recall@5 {found / len(questions):.2f}   MRR {reciprocal / len(questions):.2f}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
# RepoLens: AI Handoff Context

Use this file when starting a new conversation or sharing the project with another AI model. The detailed architecture is in `RepoLens_Project_Architecture.md`.

## Project

**RepoLens** is an AI-powered GitHub codebase assistant. A user connects a GitHub repository and asks questions about its code. The system parses and indexes source code, retrieves relevant functions/classes/files, and generates answers with verifiable file and line citations.

It is not intended to be a generic PDF chatbot. Its differentiator is code-aware understanding and multi-file reasoning.

## Main user features

### MVP
- Add a public GitHub repository URL.
- Download a repository snapshot pinned to a commit SHA.
- Filter irrelevant, generated, binary, oversized, and sensitive files.
- Parse code using Tree-sitter.
- Extract functions, methods, and classes with line numbers.
- Create code-aware chunks.
- Generate embeddings and store chunks in Qdrant.
- Ask questions using RAG and Gemini.
- Return answers with validated file paths and line ranges.
- Display indexing progress and chat history.

### Later features
- Private repositories through GitHub App/OAuth.
- Incremental re-indexing and repository versioning.
- Hybrid search (semantic + keyword/BM25), rank fusion, and reranking.
- Code relationship index for imports, callers, definitions, routes, and API flows.
- LangGraph workflows for multi-step investigation.
- Architecture visualization, debugging assistance, test suggestions, and pull-request review.

## Proposed stack

| Layer | Technology |
|---|---|
| Frontend | React, TypeScript, Vite, MUI, TanStack Query, React Router |
| Code viewer | Monaco Editor |
| Backend | Python, FastAPI, Pydantic |
| LLM | Gemini API |
| Embeddings | Gemini embedding model behind a provider abstraction |
| Code parsing | Tree-sitter |
| Vector database | Qdrant |
| Relational database | PostgreSQL, SQLAlchemy, Alembic |
| Background jobs | Simple worker initially; Redis + Celery later |
| Agent orchestration | LangGraph later |
| Packaging | Docker + Docker Compose |

Keep embedding model name and vector dimensions configurable. Changing embedding models requires re-embedding existing chunks.

## Architecture in one view

```text
React + TypeScript
        |
        v
     FastAPI
        |
        +---- Auth / authorization ---- PostgreSQL
        |
        +---- Repository service ---- GitHub archive/API
        |                                 |
        |                                 v
        |                           Indexing job
        |                                 |
        |                           Worker / queue
        |                                 |
        |                    Download -> filter -> parse
        |                       -> chunk -> embed
        |                                 |
        |                                 v
        |                              Qdrant
        |
        +---- Chat service -> RAG orchestrator
                                  |
                              Retriever
                                  |
                                Qdrant
                                  |
                           Context builder
                                  |
                                Gemini
                                  |
                        Citation validation
                                  |
                       PostgreSQL + frontend
```

## Important implementation decisions

1. Start with public repositories only.
2. Resolve and save a commit SHA for each indexed version.
3. Use safe archive extraction and restrict repository size, file count, and file size.
4. Exclude `.git`, `node_modules`, build outputs, binary files, `.env` files, keys, and likely secrets.
5. Use Tree-sitter for structural source-code chunking; avoid arbitrary character splitting as the main source-code strategy.
6. Store chunk metadata including repository ID, version ID, commit SHA, file path, language, symbol name/type, and start/end lines.
7. Use Qdrant for vector retrieval and PostgreSQL for application data.
8. Filter every vector search by authorized repository ID and active version.
9. Validate citations on the backend using trusted source IDs and metadata. Never rely on model-invented paths or line numbers.
10. Treat repository contents as untrusted data and never execute arbitrary repository code.
11. Start with dense semantic retrieval. Add keyword/BM25 hybrid search and reranking after measuring a baseline.
12. Start with ordinary Python RAG services. Add LangGraph only when multi-step workflows are needed.
13. Index repositories in background workers, not inside normal API requests.
14. Build evaluation early: Recall@5, MRR, faithfulness, citation accuracy, latency, cost, and indexing throughput.

## Implementation sequence

1. **Repository ingestion:** GitHub URL validation, archive download, safe extraction, file filtering, metadata, commit SHA.
2. **Parsing/chunking:** Tree-sitter, functions/classes/methods, line numbers, Markdown chunking.
3. **Embeddings/Qdrant:** provider interface, embeddings, collection setup, payloads, repository-filtered search.
4. **Basic RAG:** Gemini generation, grounded prompt, source IDs, citation validation.
5. **Frontend:** dashboard, add repository, indexing status, chat, source viewer.
6. **Persistence/production:** PostgreSQL, auth, chat history, background worker, versioning, Docker, deployment.
7. **Advanced:** hybrid search, code relationships, LangGraph investigation, debugging, architecture map, PR review.

## First test repository

Use the user's LifeCare Hospital Management System as the first test repository because its frontend, backend, API routes, and database flows are familiar. This makes it easier to judge whether retrieval and explanations are correct. Then test against unfamiliar public repositories.

## User learning context

The user has experience with React, MUI, MERN, C++, and DSA, and is learning Python, LangChain, and Gemini integration. Explain technical ideas in clear, beginner-friendly language. Build in small testable milestones. Avoid dumping a huge codebase or introducing advanced frameworks before the basic pipeline works.

## Reference links

- Tree-sitter: https://github.com/tree-sitter/tree-sitter
- Python Tree-sitter bindings: https://github.com/tree-sitter/py-tree-sitter
- Qdrant: https://github.com/qdrant/qdrant
- Qdrant examples: https://github.com/qdrant/examples
- LangGraph: https://github.com/langchain-ai/langgraph
- Google Gemini Cookbook: https://github.com/google-gemini/cookbook
- FastAPI: https://github.com/fastapi/fastapi
- FastAPI full-stack template: https://github.com/fastapi/full-stack-fastapi-template
- PyGithub: https://github.com/PyGithub/PyGithub
- DeepEval: https://github.com/confident-ai/deepeval
- Microsoft AI Agents for Beginners: https://github.com/microsoft/ai-agents-for-beginners
- FastAPI docs: https://fastapi.tiangolo.com/
- Qdrant docs: https://qdrant.tech/documentation/
- LangGraph docs: https://docs.langchain.com/oss/python/langgraph/overview
- Gemini embeddings: https://ai.google.dev/gemini-api/docs/embeddings
- GitHub REST API: https://docs.github.com/en/rest

## Prompt to continue in a new chat

Read this RepoLens handoff context and, when available, the full `RepoLens_Project_Architecture.md`. Treat those documents as the project requirements and design baseline. Help me implement the project incrementally, starting with Milestone 1: a safe public GitHub repository-ingestion pipeline using Python and FastAPI. First explain the design and file structure for this milestone, then implement it in small, testable steps. Keep the architecture consistent with the documents. Do not add LangGraph, multi-agent workflows, or unnecessary complexity before basic code retrieval and RAG work reliably.

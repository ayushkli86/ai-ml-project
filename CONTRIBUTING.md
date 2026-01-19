# Contributing

## Before making changes

- Check existing issues and pull requests for related work.
- For larger changes, open an issue first to agree on the scope.
- Keep changes focused. Avoid unrelated refactoring or new dependencies.

## Development setup

Follow [README.md](README.md) and install development dependencies:

```bash
pip install -r requirements-dev.txt
```

## Making a change

1. Create a branch for your change.
2. Follow the existing code style and project structure.
3. Add or update tests for behavior changes and bug fixes.
4. Update documentation when configuration, API behavior, or setup steps change.
5. Do not commit secrets, local databases, uploaded documents, model files, or generated data.

## Checks

Run the relevant checks before opening a pull request:

```bash
.venv/bin/python -m pytest -q
.venv/bin/python -m compileall -q documind migrations scripts tests
node --check frontend/app.js
git diff --check
```

If a change depends on Ollama, Redis, PostgreSQL, OCR, or reranking, include
the runtime and configuration used to test it. Do not claim those integrations
were tested if they were not.

## Pull requests

Include what changed and why, configuration or migration changes, tests run
and their results, and known limitations. Include screenshots for visible
frontend changes where useful.

Keep pull requests focused. Never include real user documents, credentials,
tokens, or production data.

# Contributing to Veyra

Thank you for your interest in contributing to Veyra.

## Ways to Contribute

- Report bugs using the Bug Report issue template.
- Propose features or improvements using the Feature Request template.
- Submit pull requests for bug fixes, documentation, tests, or new features.

## Local Development Setup

1. Fork and clone the repository.
2. Ensure Python 3.12+ and Node.js 20+ are available (or use the bundled `.python/python.exe` on Windows).
3. Install runtime dependencies:

```bash
pip install httpx python-docx
```

4. Copy `.env.example` to `.env` if you want to run the server against a live LLM API. Running the test suite does not require an API key.

## Verification Before Opening a PR

Run the unified verification gate from the repository root:

```bash
python tools/check.py
```

This checks Python syntax, JavaScript syntax, C# host compilation (when available on Windows), and the full unit test suite.

## Pull Request Guidelines

- Keep changes focused on a single topic.
- Add or update tests when changing behavior.
- Never commit `.env`, API keys, personal data, or local runtime state under `data/` or `state/`.
- Ensure all CI checks (`verify` across Windows, Ubuntu, and macOS) pass.

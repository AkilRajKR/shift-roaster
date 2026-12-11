# ShiftSync 2.0 - contributor notes
- Run: `python -m shiftsync`. Check: `ruff check . && mypy shiftsync && pytest tests -q` (GUI tests need `QT_QPA_PLATFORM=offscreen` on headless Linux; libegl1 may be required).
- Offline by design: never add network, database, telemetry or AI dependencies (tests/integration/test_offline.py enforces it).
- Layers: domain -> scheduling -> excel -> services -> ui. UI must not contain scheduling rules.
- Validator must stay independent of the solver; never import solver code into validator.py.
- Workers: use bound @Slot methods, never lambdas, for cross-thread signals (segfault otherwise).
- OR-Tools: snake_case API; keep `linearization_level = 2`.
- openpyxl write-only: set freeze panes before the first row; force string cells to type 's'.
- Docs: docs/ALGORITHM_NOTES.txt, docs/WORKFLOW.txt, README.md must be regenerated/updated on every major change.
- Agents (`services/agents.py`) and the assistant (`services/assistant.py`) are rule-based and offline, never AI: no model, no network. Agents must not run Smart Fix themselves (minutes at 10k people); they only read its cached result.

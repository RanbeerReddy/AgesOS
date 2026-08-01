# AegisOS Agent Instructions & Constraints

## Module Standards
Every new module MUST adhere to the following 12 strict requirements:

1. **Documentation:** Module-level docstrings and clear comments.
2. **Type hints:** Strict typing (`mypy --strict` compliant) for all functions, variables, and classes.
3. **Unit tests:** High coverage unit tests in the `tests/unit/` directory.
4. **Integration tests:** End-to-end or infrastructure tests in `tests/integration/` when interacting with databases or external APIs.
5. **Logging:** Structured logging for critical operations and state changes.
6. **Error handling:** Comprehensive exception handling and mapping to appropriate API responses or domain errors.
7. **Validation:** Pydantic-based schema validation for all inputs.
8. **Configuration:** Utilization of `pydantic-settings` via the global config object.
9. **Dependency injection:** Loose coupling using DI for injecting repositories, buses, and services.
10. **Async support:** Fully asynchronous I/O (`async`/`await`) for all blocking operations (DB, network, file system).
11. **Metrics:** Exposure or recording of relevant telemetry (latency, token usage, error counts).
12. **Health checks:** If a module connects to external infrastructure, it must expose or register a readiness health check.

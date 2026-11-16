Pydantic AI UI protocol fixture

pydantic-sdk7.sse was emitted on native Windows by the controlled FunctionModel
integration in backend/tests/test_agent_runtime.py, using a temporary real SQLite
workspace containing a synthetic test observation. It is test input only and is
never loaded by the application.

Producer: pydantic-ai-slim 2.68.0, pydantic-ai-harness 0.68.0,
VercelAIAdapter(sdk_version=7).
Consumer: ai 7.0.173, @ai-sdk/vue 4.0.173, Vue 3.5.45.

Regenerate producer evidence:
uv run --directory backend pytest tests/test_agent_runtime.py -q

The producer writes artifacts/agent-protocol-fixture.sse; copy that file here after
reviewing it for test-only values. Opaque IDs and timestamps legitimately change.
The frontend test checks decoded tool inputs, actual observation output, Chinese
text, and terminal status through the installed Vue SDK, rather than exact bytes.

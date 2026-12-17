# JP Ebook Reader API

The production reader sends text and selected image regions to `https://api.sknitterinstance.com/reader/api/explain`. The [VPS service](deploy/README.md) streams Japanese explanations through OpenRouter. The browser receives text deltas and a completion or error event. Book imports, offline dictionary lookups and stored Jev rankings do not depend on this API.

## Development

Use Node 20.19 or newer. In `backend/`, copy `.env.example` to `.env`, configure credentials privately, then run `node --env-file=.env src/server.js`. Vite development defaults to `http://localhost:8787`. For a separate test deployment set `VITE_READER_API_URL` to the API base without `/api/explain`. Do not put model credentials in Vite settings.

- `EXPLAIN_PROVIDER=openrouter` and `OPENROUTER_API_KEY` enable the production route. Text uses GPT-6 Luna and selected images use GPT-6.2 Sol. Override with `READER_TEXT_MODEL` and `READER_IMAGE_MODEL` for compatible models.
- If no text arrives within 2.5 seconds for text or 6.5 seconds for an image, the service tries GPT-6.1 Terra. Only retry before displaying any text. Closing a popup cancels its request.
- Without the OpenRouter setting, `OPENAI_API_KEY` and optional `OPENAI_MODEL` use the direct Responses API for compatibility with the previous service.
- Restrict `ALLOWED_ORIGINS` to the deployed reader. The API defaults to 30 calls per IP per hour and 150 total. CORS alone cannot authenticate callers. The VPS keeps the upstream port private and discards client-supplied forwarding headers.
- `GET /health` checks the server. `POST /api/explain` returns server-sent events. The `Server-Timing` inference duration measures time to the first visible delta, including any fallback. Check a real stream in addition to health.
- Run `npm test` for offline tests. The reader's `app/test/explanation_smoke.py` covers pen taps, cancellation and duplicate clicks with local fixtures.

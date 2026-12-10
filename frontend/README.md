# Ballast Control Room (frontend)

Next.js 16 (App Router, TypeScript, Tailwind v4, three.js + React Three Fiber, Recharts) UI for the Ballast API.

```bash
cp .env.example .env.local   # NEXT_PUBLIC_API_URL=http://localhost:8000
npm install
npm run dev                  # http://localhost:3000
```

| Route | View |
|---|---|
| `/` | Landing page: live 3D split-flap departure board (click a row for its trace), send-a-request kiosk, stack logos, scroll-driven route demo with real per-stop timings, tabbed control-room screenshots, stacking capability cards with measured results, the control loop's own decisions |
| `/chat` | Chat with streaming answers, citations and a per-answer inspector (claims, routing, tokens, cost). `/chat?q=...` auto-asks |
| `/documents` | Knowledge base: upload, inspect chunks and quarantined chunks, edit and re-index with an ingest report |
| `/ops` | Overview KPIs, traffic/latency/groundedness/spend charts, live quota meters, degradation ladder |
| `/ops/traces` | Trace list and waterfall drawer (`/ops/traces#<trace_id>`) |
| `/ops/costs` | Shadow billing: unit economics, token mix, breakdowns |
| `/ops/slos` | Error budgets, burn rates, SLI history |
| `/ops/prompts` | Prompt versions, canary rollouts, Bayesian analysis |
| `/ops/evals` | Tier-1 vs LLM-judge, calibration matrix, unsupported claims |
| `/ops/gaps` | Knowledge-gap clusters |
| `/ops/control` | Decision log, fault injection, degradation override, virtual API keys |

## Design system

Tokens live in `app/globals.css`: Storm Gray `#2C3540`, Pale Sky `#DCE7F0` and Sun Yellow `#FFD21F`,
Barlow and Barlow Condensed, ease-out motion curves, the HTML split-flap (`.flap`) and the scroll-driven effects. The board lives in
`components/board/`:

| File | Role |
|---|---|
| `FlapBoard3D.tsx` | R3F canvas; `FlapEngine` owns the instanced meshes, flap shader, glyph atlas and per-cell drum state |
| `FlapBoardHTML.tsx` | Real-text board: phones, reduced motion, no WebGL, keyboard users, and the poster while 3D loads |
| `DepartureBoard.tsx` | Picks 3D or HTML, polls `/api/ops/traces`, Hold board |
| `FlapText.tsx` | Split-flap lettering for KPI values, the station clock and the timetable |
| `lib/board.ts` | Board layout, drum, status mapping and the geometry shared by both boards |

See the root README's *Design system* section for the rationale.

## End-to-end tests

```bash
npm run test:e2e   # Playwright in the installed Google Chrome (channel "chrome"): no browser download
                   # includes e2e/a11y.spec.ts: an axe-core WCAG 2.1 A/AA audit of every page
```

Locally it reuses servers already running on :3000/:8000; in CI it starts both in simulated mode.

## Data

All data comes from the backend via client-side polling (`lib/api.ts` → `useApi`); chat streams over
POST server-sent events (`lib/sse.ts`). Chart colors follow a CVD-validated categorical palette; status is
always icon + label, never color alone.

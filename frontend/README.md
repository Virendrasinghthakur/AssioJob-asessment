# Frontend

React + TypeScript + Vite + TanStack Query + Tailwind CSS.

- `/` and `/ops`: the ops console (metrics, live conversation list, takeover, timeline, TMS writes, Simulate NDR).
- `/chat/:conversationId`: the customer's WhatsApp-style chat.

## Run

```
npm install
cp .env.example .env      # set VITE_API_BASE to the backend URL
npm run dev               # http://localhost:5173
npm run build             # type-check, then build into dist/
```

Set `VITE_API_BASE=mock` to see the UI on in-memory sample data with no backend (`src/mock.ts`).

## Deploy (Render static site)

Build command `npm install && npm run build`, publish directory `dist`, environment variable
`VITE_API_BASE`, and a rewrite rule from `/*` to `/index.html` so `/chat/...` links load directly.

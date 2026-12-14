---
name: nextjs
description: Next.js 15+ and App Router development for Corllenium Siege. Covers static exports (`output: 'export'`), Turbopack dev, client navigation, component architecture, dynamic imports for heavy visual libraries (three.js), and Playwright/Vitest testing. Use when creating or modifying pages, UI components, layout structures, or debugging Next.js builds.
---

# Next.js App Router & Static Export Guide

## Core Architecture Rules in Corllenium Siege

1. **Static Export Only (`output: 'export'`)**:
   - Every page under `app/` is exported as static HTML/JS into `out/` and assembled into the Passenger `public/` directory.
   - **NO** Next.js Server Actions (`'use server'`).
   - **NO** Next.js Route Handlers (`app/api/*/route.ts` are forbidden — all API routes live in `dashboard/server/` under Hono).
   - **NO** server-side `cookies()`, `headers()`, or dynamic server rendering.
   - Entity IDs and filtering must use query search parameters (`useSearchParams()`), not dynamic server params that require a Node runtime in Next.

2. **Heavy Dependencies & Dynamic Imports**:
   - `three.js` must **only** be imported dynamically via `import()` inside `dashboard/lib/universe/engine.ts`.
   - Never statically import `three.js` or 3D canvas renderers into shared components, as this bloats every page bundle.

3. **Routing and Navigation**:
   - All navigation items must be registered in `dashboard/lib/nav.ts`.
   - `lib/nav.test.ts` validates that every nav star in the Universe galaxy corresponds to an existing `app/(dash)/<route>/page.tsx`.

4. **Styling (Tailwind CSS 4)**:
   - `@apply` cannot reference custom component classes. Use shared utility selector lists.
   - Respect theme variables: `var(--foreground)`, `var(--card)`, `var(--border)`.

## Commands Reference

```bash
# In dashboard/:
npm run build          # Builds static export into out/
npm run lint           # ESLint verification
npm run typecheck      # TypeScript typecheck
npm test               # Vitest unit tests for components & lib
npm run e2e            # Playwright smoke tests against compiled bundle
```

## Adding a New Page Checklist

1. Define route in `dashboard/lib/nav.ts`.
2. Create page component at `dashboard/app/(dash)/<name>/page.tsx` marked with `'use client'`.
3. Add unit test `dashboard/app/(dash)/<name>/page.test.tsx`.
4. Run `npm test` and `npm run typecheck` to verify no dangling generated types.
5. If the phase is live, add to `LIVE_PHASES` in `dashboard/lib/phases.ts`.

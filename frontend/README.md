# Frontend

The CrashMap Data Pipeline's web app: React 19, TypeScript, Vite, Tailwind CSS 4 and TanStack Query,
with components from [derailleur](https://github.com/nickmagruder/derailleur).

Needs Node 24.15.0 or newer on the 24 line. From this folder:

| Command | What it does |
| --- | --- |
| `npm install` | Install dependencies |
| `npm run dev` | Dev server at <http://localhost:5173>; sends `/api` to the backend on port 5000 |
| `npm test` | Vitest tests |
| `npm run lint` | ESLint, zero warnings allowed |
| `npm run typecheck` | Type check; `npm run build` doesn't do this |
| `npm run knip` | Find unused files, exports and dependencies |
| `npm run build` | Production build into `dist/` |
| `npm run preview` | Serve the production build locally |

Don't edit `src/components/ui/` or `src/lib/color-mode.ts` here: they are copied from derailleur.
See the root [`README.md`](../README.md) for setup, [`ARCHITECTURE.md`](../ARCHITECTURE.md) for the
design and [`CONTRIBUTING.md`](../CONTRIBUTING.md) for the standards.

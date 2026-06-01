# Finantra — Personal Finance WebApp (PRD)

## Original Problem Statement
WebApp Keuangan Pribadi (Bahasa Indonesia) yang membantu pengguna mencapai
Financial Freedom melalui pelacakan arus kas, aset, dan kewajiban yang presisi.

## Tech Stack
- **Backend**: FastAPI + Motor (MongoDB async) + emergentintegrations (Claude Sonnet 4.5)
- **Frontend**: React 19 + react-router-dom v7 + SWR + Recharts + shadcn/ui + Tailwind
- **Database**: MongoDB (collections: transactions, assets, liabilities, goals, advisor_messages)
- **AI**: Anthropic Claude Sonnet 4.5 (`claude-sonnet-4-5-20250929`) via Emergent LLM Key

## User Persona
Single user, profesional Indonesia (SEO + Game Streamer + investor pasif) yang ingin
melacak Active vs Passive Income, mengukur Financial Freedom Index, dan merencanakan
Dana Darurat, Dana Pendidikan (2036), Dana Pensiun.

## Core Requirements (Static)
1. Cash Flow Tracker: income/expense + kategorisasi Active vs Passive Income.
2. Wealth Building Goals: Dana Darurat, Pendidikan (target tahun), Pensiun.
3. Net Worth Calculator: Aset likuid/fisik/investasi − Liabilitas real-time.
4. Financial Freedom Index (FFI) = Passive Income / Monthly Expense.
5. Net Worth Trend chart, Income vs Expense breakdown.
6. AI Financial Advisor berbahasa Indonesia dengan konteks data pengguna.

## What's Been Implemented (2026-02 / iteration 1 — MVP)
- Backend `/api/*` routes: transactions, assets, liabilities, goals (incl. PATCH),
  dashboard summary / net-worth-trend / cash-flow-monthly, AI advisor + history,
  seed / wipe endpoints, auto-seed on first boot.
- Pure calculation functions: `calculate_income_breakdown`, `calculate_net_worth`,
  `calculate_financial_freedom_index`.
- Frontend pages: Dashboard, Arus Kas (Transactions), Aset & Liabilitas, Tujuan
  Finansial (Goals + monthly contribution suggestion), AI Advisor chat.
- Design system: Cabinet Grotesk + IBM Plex Sans/Mono, organic earthy palette
  (#1E4D3B brand, #F7F6F2 bg, #C45B42 accent), no purple gradients, `rounded-sm`.
- Seed demo data: Net Worth ~Rp 314.5 jt; Active Rp 19.2 jt; Passive Rp 850 rb.
- Testing: 15/15 backend tests passing (iteration_1.json).

## Backlog / Next Tasks
### P1
- Edit existing transactions/assets/liabilities (not only add/delete).
- Export CSV/PDF report bulanan.
- Auto-link goal contributions ke transaksi.
### P2
- Multi-currency.
- Pengingat cicilan & alert FFI.
- Recurring transactions.
- Charts: asset allocation donut, income source breakdown.
- Onboarding wizard.

## File Map (key)
- `/app/backend/server.py` — single-file FastAPI app
- `/app/frontend/src/App.js` — router shell
- `/app/frontend/src/pages/{Dashboard,Transactions,NetWorth,Goals,Advisor}.jsx`
- `/app/frontend/src/components/{Sidebar,Primitives,AddTransactionDialog,Dialogs}.jsx`
- `/app/frontend/src/lib/api.js` — axios client + IDR formatters

# Projections module — implementation and delivery report

Date: 2026-12-09
Branch in use: `BASE_DEMO` (no commit, push or merge was made)

## 1. Existing architecture that was analysed

| Area | Finding |
|---|---|
| Backend | FastAPI, SQLAlchemy 2.0 typed models, one router per module under `backend/app/modules`, all mounted in `app/main.py`; startup runs `Base.metadata.create_all` plus additive `ensure_*_schema_compatibility` helpers. |
| Database | PostgreSQL in deployment, SQLite for the pytest suite (`tests/conftest.py`). Migrations are plain SQL files in `backend/migrations` (no Alembic runtime). |
| Authentication | `get_current_auth` → `CurrentAuth` with `user` and `effective_role`; `role_is_allowed` treats `software_team` as admin-equivalent. |
| Masters | `finance_clients`, `finance_projects`, `finance_project_master_profiles` (project status + Project Manager), `users`, `Budget`-free employee master. |
| BD | `ops_v701_bd_opportunities` with stage, expected value/dates, owner and `linked_project_id`. The existing BD → project link workflow is untouched. |
| Project projections (already delivered) | `ops_project_projection_versions` and `ops_working_hour_corrections` with `operations/projection_service.py`: append-only manager projection versions, actual hours from work sessions, forecasts, delivery state and the single-sheet Project Report. This module is reused, not replaced. |
| Operations | Work packages, item activities, project members (`OrthoProjectMember`) and `ProjectWorkflow` (department, operational completion timestamp). |
| Finance | `project_invoices`, `project_invoice_payments`, approved `project_expenses`. No salary data is read. |
| Frontend | React 18 + TypeScript + Vite, `react-router-dom` routes in `App.tsx`, single `Layout` with grouped sidebar, shared `apiFetch`/`downloadFile` client, openpyxl/reportlab already in the backend requirements. |
| Charting | No chart library is installed. The module draws small CSS bar/column charts, consistent with the existing lightweight visual pattern. |

The earlier "30 Project Projections requirements" are preserved: this change adds a new
`projections` package and never edits `operations/projection_*`. Confirmed projects appear in
Projections through a read-only adapter over the existing projection service.

## 2. What was implemented

* New main module **Projections** (`/projections`) with nine sections: Dashboard, Business
  projections, Project projections, Financial, Manpower, Revenue & payments, Projected vs actual,
  History, Reports & exports. Sections are hidden when the role has no access.
* Business projection registration: manual entry or link to an existing BD opportunity (client and
  BD data are reused, never duplicated), regular / free pilot / paid pilot types, fourteen
  opportunity stages mapped from the existing BD stages, financial estimates with component costs,
  winning probability with configurable stage suggestions, schedule dates, manpower rows and
  billing/payment milestones.
* Review workflow with append-only revision history: submit → PM estimation → Finance estimation →
  BD Manager review → Management review → approved. Correction, hold, lost and cancelled remain
  available. No existing project approval workflow is bypassed or replaced.
* Confirmed project linkage: transactional and idempotent. One projection per project, one project
  per projection (database unique constraints plus service checks). Confirmed opportunities leave
  the active weighted pipeline, so confirmed revenue is never counted twice.
* Project projections for confirmed projects: immutable baseline (version 1) and later revisions,
  live actuals from the existing operations service, cost-at-completion, profit, variance, risk
  flags, completion/delivery state and projected-versus-actual comparison.
* Financial, revenue/payment and manpower forecasts computed from real records (invoices,
  payments, approved expenses, project members, opportunities), with three manpower scenarios.
* Excel and PDF exports, respecting filters and role.
* Notifications for submission, correction, approval, work-order dates, overdue expected payments,
  manpower shortages, delays and cost overruns, with per-day dedupe keys.
* Configurable stage probabilities and risk thresholds (Management/Admin only).

## 3. New files

Backend:

```
backend/app/modules/projections/__init__.py
backend/app/modules/projections/models.py        # six prj_* tables
backend/app/modules/projections/calculations.py  # Decimal formulas, stages, workflow, risk rules
backend/app/modules/projections/schemas.py       # request validation
backend/app/modules/projections/service.py       # access control, CRUD, workflow, linking, forecasts
backend/app/modules/projections/analytics.py     # dashboard, financial, manpower, payments, history
backend/app/modules/projections/reporting.py     # Excel and PDF exports
backend/app/modules/projections/router.py        # /api/projections endpoints
backend/migrations/20261209_projections_module.sql
backend/migrations/20261209_projections_module_rollback.sql
backend/tests/test_projections_module.py
```

Frontend:

```
frontend/src/features/projections/api.ts
frontend/src/features/projections/ProjectionsPage.tsx
frontend/src/features/projections/projections.css
```

Documentation: this file.

## 4. Existing files modified (and why)

| File | Reason |
|---|---|
| `backend/app/main.py` | Two additive lines: import the projections models and mount the router. No existing router or middleware changed. |
| `frontend/src/App.tsx` | One import and one `/projections` route with role guards. |
| `frontend/src/components/Layout.tsx` | One navigation item and one theme mapping entry for `/projections`. |

No other existing file was changed. `operations/projection_*`, BD, Finance, operations workflows and
delivery actions are untouched.

## 5. Database tables added

| Table | Purpose |
|---|---|
| `prj_business_projections` | Business opportunity projection with financials, probability, schedule, review status and the project link (unique per BD opportunity and per project). |
| `prj_manpower_requirements` | Department/role manpower rows per opportunity. |
| `prj_billing_milestones` | Expected invoice/payment milestones (never actual invoices). |
| `prj_projection_revisions` | Append-only revision and review audit for business and project projections. |
| `prj_project_forecasts` | Confirmed project execution forecast; version 1 is the immutable baseline. |
| `prj_projection_config` | Configurable stage probabilities, risk thresholds and notification switches. |

All money columns are `NUMERIC(18,2)`, probability `NUMERIC(5,2)` with a 0–100 check, and every table
carries created/updated audit columns and indexes used by the dashboard filters.
No existing table, column or record is altered.

## 6. Migration instructions

Fast path (fresh or existing schema): start the backend. `Base.metadata.create_all` creates the new
tables; it never drops or rewrites existing tables.

Explicit SQL path (PostgreSQL):

```
psql "$DATABASE_URL" -f backend/migrations/20261209_projections_module.sql
```

Rollback (drops only the six projection tables; export data first, see the file header):

```
psql "$DATABASE_URL" -f backend/migrations/20261209_projections_module_rollback.sql
```

## 7. API endpoints (all under `/api/projections`)

| Method | Path | Access |
|---|---|---|
| GET | `/meta` | Module roles |
| GET/PUT | `/config` | Module roles / Management, Admin |
| GET | `/dashboard` | Module roles |
| GET | `/financial` | Finance, Management, Admin |
| GET | `/payments` | Finance, Management, Admin |
| GET | `/manpower` | Module roles |
| GET | `/history` | Module roles |
| POST | `/alerts/run` | Management, Finance, Admin |
| GET | `/options/clients`, `/options/bd-opportunities`, `/options/projects` | Registration / linking roles |
| GET/POST | `/opportunities` | Module roles / registration roles |
| GET/PATCH | `/opportunities/{id}` | Authorized rows only |
| PUT | `/opportunities/{id}/manpower`, `/milestones` | Editors |
| POST | `/opportunities/{id}/workflow` | Per-action role check |
| POST | `/opportunities/{id}/link-project` | BD, Management, Admin, Finance |
| GET | `/opportunities/{id}/revisions` | Row viewers |
| GET | `/projects`, `/projects/{id}` | Module roles with project scope |
| PUT | `/projects/{id}/forecast` | Assigned Project Manager, Finance, Management, Admin |
| GET | `/reports/{report_key}?format=xlsx|pdf` | Authorized report roles |

## 8. Role-based permission matrix

| Role | Register | Own pipeline | Company financial | PM estimation | Finance estimation | Review | Project forecast | Exports |
|---|---|---|---|---|---|---|---|---|
| BD employee | ✔ | own rows | ✖ | ✖ | ✖ | submit only | ✖ | own-scope reports |
| BD | ✔ | all | ✔ | ✖ | ✖ | BD Manager review | ✖ | ✔ |
| Project Manager (technical roles) | ✖ | assigned | project scope only | ✔ (own projects) | ✖ | ✖ | ✔ (own projects) | own projects |
| Finance | ✖ | all | ✔ | ✖ | ✔ | correction/hold | ✔ | financial reports |
| Management | ✔ | all | ✔ | ✔ | ✔ | Management approval | ✔ | ✔ |
| Admin / Software Team | ✔ | all | ✔ | ✔ | ✔ | all actions | ✔ | ✔ |
| Team Lead, Production, QC, QA, Employee | ✖ | ✖ | ✖ | ✖ | ✖ | ✖ | ✖ | ✖ |

Every check is enforced in the backend service and router; the frontend only hides actions.

## 9. Calculation formulas

```
Expected profit            = Expected project value − Estimated execution cost
Expected profit margin     = Expected profit ÷ Expected project value × 100   (None when value = 0)
Probability-weighted revenue = Expected project value × Winning probability ÷ 100
Probability-weighted profit  = Expected profit × Winning probability ÷ 100
Execution cost             = explicit total, otherwise the sum of the cost components
Cost at completion         = Actual cost incurred + Estimated remaining cost
Forecast final profit      = Confirmed revenue − Cost at completion
Forecast final margin      = Forecast final profit ÷ Confirmed revenue × 100
Cost variance              = Cost at completion − Approved baseline cost
Profit variance            = Forecast final profit − Approved baseline profit
Available capacity         = Total working capacity − Existing allocated capacity
Manpower shortage          = max(Required capacity − Available capacity, 0)
```

All values use `Decimal` with two-decimal rounding. A missing estimate returns `None` ("—" in the
UI), never a verified zero. Weighted profit assumes execution cost is only incurred when the
project is won; already-incurred bidding/pilot costs belong in the component costs.

Dashboard forecast scenario applies to the expected revenue, cost, profit and margin cards and to
the monthly expected profit:

* `confirmed` – confirmed projects only (pipeline revenue and cost excluded from these totals).
* `weighted` – confirmed plus pipeline at its winning probability (revenue and cost both weighted).
* `all` – confirmed plus the full pipeline value and cost.

The "Confirmed vs weighted pipeline" chart always shows both series so the comparison stays
visible, and the pipeline cards (potential value, probability-weighted revenue) are never weighted
twice. With the documented example (₹50,00,000 value, ₹32,00,000 cost, 80%) the `weighted` scenario
reports ₹40,00,000 expected revenue, ₹25,60,000 cost, ₹14,40,000 profit and 36% margin.

## 10. Tests executed

```
cd backend
.venv/Scripts/python.exe -m pytest tests/test_projections_module.py tests/test_module_route_contracts.py -q
# 11 passed
```

Covered: profit/margin/weighted formulas, zero value, negative profit, missing cost, cost-component
de-duplication, cost at completion and variances, full business workflow, probability revision,
BD-employee row isolation, cross-role permission denial (including employee and out-of-scope PM),
project linking idempotency and single-project guarantee, baseline immutability with revisions,
comparison parameters, manpower scenarios, XLSX export and PDF export.

Frontend checks:

```
cd frontend
npx tsc -b          # passed
npm run build       # passed (vite production build)
```

The existing route-contract test also passes, so no existing module route changed.

## 11. Known limitations

* Currency: aggregates use INR. Other-currency pipeline amounts are returned separately
  (`other_currency_pipeline`) and are never added without conversion; confirmed project values have
  no FX snapshot, so they are treated as INR as the existing project master does.
* Actual cost uses approved/reimbursed `project_expenses`. Vendor invoices and salary-derived
  employee cost are not included; salary data stays confidential by design.
* Expected payment milestones are forecasts. They are matched to actual invoices only by project,
  never by amount, so the receivables figures come from real invoice/payment rows.
* Manpower availability counts active employees per department and active project assignments.
  Working calendars, holidays and approved leave already used by the existing projection service
  remain authoritative for hour-level forecasts; the module's headline capacity is headcount-based.
* FD/quarter history periods filter by completion date (or project end date when the workflow
  completion timestamp is absent) because that is the only reliable completion signal.
* No chart library was added; charts are CSS-based and show the same data as the tables.
* The seniority of a project forecast revision is not restricted by workflow state: an authorised
  Project Manager can add a new forecast revision at any time, and the baseline (version 1) never
  changes.

## 12. Installation and restart

1. Apply the SQL migration (or let startup `create_all` run).
2. Rebuild the backend image / restart the API container: `docker compose up -d --build backend`.
3. Rebuild the frontend: `docker compose up -d --build frontend` (or `npm run build` for the cPanel
   bundle).
4. Open `/projections` as Management, Finance, BD or a technical Project Manager.

Rollback: run the rollback SQL, remove the two lines in `main.py`, delete
`backend/app/modules/projections`, remove the frontend feature folder and the route/nav entries,
then rebuild. Existing business data is not touched.

## 13. User workflows

**BD employee / BD**: Projections → New opportunity (or link a BD opportunity) → fill value, cost,
probability, schedule, manpower and milestones → Save draft → Submit for review.

**Project Manager**: open the submitted opportunity → Start/complete PM estimation → maintain the
project forecast baseline and revisions from Project projections. Only assigned projects are
visible.

**Finance**: complete Finance estimation, verify costs, review Financial and Revenue & payments,
close financial data after operational completion.

**BD Manager / Management**: review the pipeline, approve, request correction, hold, mark lost or
cancelled, and link the confirmed project when the work order arrives. Linking removes the
opportunity from the weighted pipeline and keeps its history.

**Management**: dashboard with 3/6/12-month, financial-year and custom filters, company and
department forecasts, manpower shortages, project risks, history and downloadable reports.

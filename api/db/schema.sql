-- Run this in the Supabase SQL editor to initialize the schema.

-- ETF slot configuration (1–5)
create table if not exists etf_config (
  slot           int primary key,
  ticker         text not null,
  last_run_date  date,
  updated_at     timestamptz default now()
);

-- Monthly price history (ETF + individual stocks)
create table if not exists price_history (
  ticker         text not null,
  date           date not null,
  monthly_return float8,
  primary key (ticker, date)
);

-- Fama-French 5 + Momentum monthly factors
create table if not exists ff_factors (
  date    date primary key,
  mkt_rf  float8,
  smb     float8,
  hml     float8,
  rmw     float8,
  cma     float8,
  mom     float8,
  rf      float8
);

-- Rolling 36-month OLS loadings per ticker
create table if not exists factor_loadings (
  ticker           text not null,
  window_end_date  date not null,
  beta_mkt         float8,
  beta_smb         float8,
  beta_hml         float8,
  beta_rmw         float8,
  beta_cma         float8,
  beta_mom         float8,
  r2               float8,
  resid_var        float8,
  primary key (ticker, window_end_date)
);

-- Completed portfolio runs (one row per slot per month)
create table if not exists portfolio_runs (
  id               bigserial primary key,
  slot             int not null,
  etf_ticker       text not null,
  run_date         date not null,
  sector_weights   jsonb,
  factor_loadings  jsonb,
  portfolio        jsonb,
  factor_rmse      float8,
  max_sector_diff  float8,
  etf_r2           float8,
  portfolio_r2     float8,
  etf_overview     jsonb,
  created_at       timestamptz default now()
);

create index if not exists idx_portfolio_runs_slot_date
  on portfolio_runs (slot, run_date desc);

create index if not exists idx_price_history_ticker_date
  on price_history (ticker, date);

create index if not exists idx_factor_loadings_ticker
  on factor_loadings (ticker, window_end_date desc);

-- Sector labels per ticker (cached so yfinance is only called once per ticker)
create table if not exists ticker_sectors (
  ticker      text primary key,
  sector      text not null default 'Unknown',
  updated_at  timestamptz default now()
);

-- Manual blog-style notes posts
create table if not exists notes_posts (
  id         bigserial primary key,
  date       date not null default current_date,
  title      text,
  content    text not null,
  created_at timestamptz default now()
);

-- Daily Live Portfolio performance tracking
create table if not exists portfolio_performance (
  id                   bigserial primary key,
  date                 date not null unique,
  live_portfolio_id    int not null,
  live_portfolio_name  text not null,
  foundational_ticker  text not null,
  portfolio_return     float8,
  sp500_return         float8,
  etf_return           float8,
  top_gainers          jsonb,
  top_losers           jsonb,
  cumulative_return    float8,
  advances             int,
  declines             int,
  unchanged            int,
  sector_data          jsonb,
  created_at           timestamptz default now()
);

-- Active Tilt portfolio runs
create table if not exists tilt_portfolio_runs (
  id                   bigserial primary key,
  run_date             date not null,
  foundational_slot    int not null,
  foundational_ticker  text not null,
  optimization_mode    text not null,
  factor_targets       jsonb,
  sector_weights       jsonb,
  factor_loadings      jsonb,
  portfolio            jsonb,
  factor_rmse          float8,
  max_sector_diff      float8,
  etf_r2               float8,
  portfolio_r2         float8,
  name                 text,
  is_saved             boolean default false,
  is_live              boolean default false,
  live_since           timestamptz,
  created_at           timestamptz default now()
);

-- Macro regime cache (single-row, refreshed daily by cron)
create table if not exists regime_cache (
  id          int primary key default 1,
  payload     jsonb not null,
  updated_at  timestamptz default now()
);

-- Pending column additions (run if upgrading an existing schema)
alter table portfolio_performance add column if not exists drifted_weights    jsonb;
alter table portfolio_performance add column if not exists voo_sector_weights jsonb;
alter table tilt_portfolio_runs add column if not exists live_since timestamptz;

-- Pipeline run status (persisted so container restarts don't lose progress)
create table if not exists pipeline_status (
  slot      int primary key,
  stage     text not null default 'idle',
  message   text not null default '',
  progress  int  not null default 0,
  updated_at timestamptz default now()
);

-- ── Model Portfolio Builder ─────────────────────────────────────────────────

-- Capital market assumptions (named sets)
create table if not exists model_cma_sets (
  id             bigserial primary key,
  name           text not null,
  description    text,
  risk_free_rate float8 not null default 0.04,
  returns        jsonb not null,     -- { "DFAC": 0.095, ... }
  volatilities   jsonb not null,     -- { "DFAC": 0.160, ... }
  correlations   jsonb not null,     -- 12x12 matrix as nested array
  is_active      boolean default false,
  created_at     timestamptz default now(),
  updated_at     timestamptz default now()
);

-- Model portfolios (target allocations)
create table if not exists model_portfolios (
  id               bigserial primary key,
  name             text not null,
  cma_set_id       bigint references model_cma_sets(id),
  target_weights   jsonb not null,       -- { "DFAC": 0.25, ... }
  constraints      jsonb,                -- optimizer constraints used
  optimizer_output jsonb,                -- frontier, marginal risk, etc.
  is_active        boolean default false,
  created_at       timestamptz default now(),
  updated_at       timestamptz default now()
);

-- ── Mandy: OCIO Competitive Intelligence Database ────────────────────────────

-- Master registry of US institutional prospects ($250M-$5B AUM)
create table if not exists mandy_institutions (
  id                text primary key,     -- canonical key e.g. 'ein:042104021', 'ppd:123', 'cik:0001234567', 'dol:123456789:001'
  name              text not null,
  normalized_name   text not null,
  segment           text not null,        -- 'endowment_foundation' | 'public_db' | 'private_db' | 'insurance'
  sub_segment       text,                 -- e.g. 'university_endowment', 'private_foundation', 'hospital_health_system', 'municipal_db', 'corporate_db', 'pc_insurer'
  ein               text,
  cik               text,
  dol_plan_num      text,
  ppd_id            text,
  city              text,
  state             text,
  website           text,
  aum_usd           double precision,     -- latest total/plan/invested assets in USD
  aum_as_of_year    int,
  opportunity_score float8 default 0,
  score_breakdown   jsonb default '[]'::jsonb,
  enrichment_status text default 'discovered', -- 'discovered' | 'filing_extracted' | 'enriched'
  source_name       text,
  source_url        text,
  raw_meta          jsonb default '{}'::jsonb,
  last_enriched_at  timestamptz,
  created_at        timestamptz default now(),
  updated_at        timestamptz default now()
);

create index if not exists idx_mandy_inst_segment_aum
  on mandy_institutions (segment, aum_usd desc);
create index if not exists idx_mandy_inst_state
  on mandy_institutions (state);
create index if not exists idx_mandy_inst_score
  on mandy_institutions (opportunity_score desc);

-- Deep competitive intelligence profile (1:1 with institution)
create table if not exists mandy_intel_profiles (
  institution_id      text primary key references mandy_institutions(id) on delete cascade,
  current_ocio        text,
  ocio_tenure_years   float8,
  ocio_source         text,
  investment_consultant text,
  consultant_tenure_years float8,
  consultant_source   text,
  custodian           text,
  incumbent_managers  jsonb default '[]'::jsonb,  -- [{name, role, asset_class, fee_usd, source}]
  asset_allocation    jsonb default '{}'::jsonb,  -- {public_equity, fixed_income, private_equity, real_assets, hedge_funds, private_credit, cash_other}
  allocation_as_of    text,
  total_fees_usd      double precision,
  estimated_fee_bps   float8,
  funded_ratio_pct    float8,                     -- DB pensions
  discount_rate_pct   float8,                     -- DB pensions
  eroa_pct            float8,                     -- DB pensions expected return
  return_1yr_pct      float8,
  return_5yr_pct      float8,
  return_10yr_pct     float8,
  spending_rate_pct   float8,                     -- Endowments & foundations
  net_inv_yield_pct   float8,                     -- Insurance general account
  active_rfp              boolean default false,
  dossier_summary         text,
  citations               jsonb default '[]'::jsonb,  -- [{field, source, url, as_of, confidence}]
  historical_filings      jsonb default '[]'::jsonb,  -- [{year, aum_usd, return_pct, funded_ratio_pct, fee_usd, fee_bps, ocio, consultant, managers, ...}]
  insights                jsonb default '[]'::jsonb,  -- [{id, category, severity, headline, detail, metric_value, peer_median, delta}]
  peer_benchmarks         jsonb default '{}'::jsonb,  -- peer cohort medians for this institution's segment
  updated_at              timestamptz default now()
);

-- Additive upgrade columns for existing mandy_intel_profiles deployments
alter table mandy_intel_profiles add column if not exists historical_filings jsonb default '[]'::jsonb;
alter table mandy_intel_profiles add column if not exists insights           jsonb default '[]'::jsonb;
alter table mandy_intel_profiles add column if not exists peer_benchmarks    jsonb default '{}'::jsonb;

-- Timestamped RFP, hire, termination, CIO change & filing events
create table if not exists mandy_mandate_events (
  id                  text primary key,           -- deterministic hash of (institution_id, event_type, headline, published_date)
  institution_id      text references mandy_institutions(id) on delete set null,
  institution_name    text,
  event_type          text not null,              -- 'rfp' | 'ocio_hire' | 'consultant_hire' | 'manager_hire' | 'termination' | 'cio_change' | 'mandate_review' | 'news'
  headline            text not null,
  snippet             text,
  source_publication  text,                       -- e.g. 'Pensions & Investments', 'Chief Investment Officer', 'IRS Form 990'
  source_url          text,
  published_date      text,
  entities_mentioned  jsonb default '[]'::jsonb,  -- matched OCIOs / consultants / managers
  mandate_size_usd    double precision,
  confidence          float8 default 0.7,
  created_at          timestamptz default now()
);

create index if not exists idx_mandy_events_inst
  on mandy_mandate_events (institution_id, published_date desc);
create index if not exists idx_mandy_events_type_date
  on mandy_mandate_events (event_type, published_date desc);

-- CIO, Treasurer, CFO & Investment Committee contacts
create table if not exists mandy_contacts (
  id                  text primary key,           -- deterministic hash of (institution_id, normalized_name, title)
  institution_id      text not null references mandy_institutions(id) on delete cascade,
  full_name           text not null,
  title               text not null,
  role_category       text,                       -- 'cio' | 'investment_staff' | 'cfo_treasurer' | 'investment_committee' | 'board_trustee'
  compensation_usd    double precision,           -- when disclosed on Form 990 Part VII
  email               text,
  linkedin_url        text,
  source_name         text,
  source_url          text,
  as_of_year          int,
  updated_at          timestamptz default now()
);

create index if not exists idx_mandy_contacts_inst
  on mandy_contacts (institution_id);

-- Multi-agent pipeline execution log
create table if not exists mandy_agent_runs (
  id                  text primary key,
  agent_name          text not null,
  stage               text not null,              -- 'scout' | 'filing' | 'web_intel' | 'synthesis' | 'market_sweep'
  status              text not null,              -- 'running' | 'completed' | 'failed'
  params              jsonb default '{}'::jsonb,
  items_processed     int default 0,
  items_upserted      int default 0,
  error_message       text,
  started_at          timestamptz default now(),
  finished_at         timestamptz
);

-- GROUPGUARD minimal persistent key/value store
-- Run this in Supabase SQL Editor.
create table if not exists public.app_data (
  key text primary key,
  value jsonb not null default '{}'::jsonb,
  updated_at timestamptz not null default now()
);

create index if not exists app_data_key_prefix_idx
  on public.app_data (key text_pattern_ops);

-- The service-role key is used only by the server. Never put it in a client app.
alter table public.app_data enable row level security;

-- Do not create public read/write policies. Server-side service role access bypasses RLS.

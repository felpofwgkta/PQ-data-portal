-- Enable RLS on public tables exposed through Supabase PostgREST.
-- Only companies is explicitly readable by anon/authenticated clients.
-- Raw/audit tables remain inaccessible through the public API until policies are added.

-- Supabase provides these roles. Local Postgres does not.
do $$
begin
  if not exists (select 1 from pg_roles where rolname = 'anon') then
    create role anon nologin;
  end if;

  if not exists (select 1 from pg_roles where rolname = 'authenticated') then
    create role authenticated nologin;
  end if;
end;
$$;

alter table public.companies enable row level security;
alter table public.dfp_raw_documents enable row level security;
alter table public.dfp_document_registry enable row level security;
alter table public.dfp_raw_lines enable row level security;

do $$
begin
  if not exists (
    select 1
    from pg_policies
    where schemaname = 'public'
      and tablename = 'companies'
      and policyname = 'public read companies'
  ) then
    create policy "public read companies"
    on public.companies
    for select
    to anon, authenticated
    using (true);
  end if;
end;
$$;

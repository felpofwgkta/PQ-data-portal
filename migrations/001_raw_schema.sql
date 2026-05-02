-- Poli Quant Data Portal - raw layer schema
-- Target: Supabase Postgres

create extension if not exists pgcrypto;

create or replace function public.set_updated_at()
returns trigger
language plpgsql
as $$
begin
  new.updated_at = now();
  return new;
end;
$$;

create or replace function public.normalize_cd_cvm(cd_cvm_text text)
returns integer
language sql
immutable
as $$
  select nullif(regexp_replace(coalesce(cd_cvm_text, ''), '[^0-9]', '', 'g'), '')::integer;
$$;

create table if not exists public.companies (
  cd_cvm integer primary key,
  cd_cvm_raw text not null unique,
  cnpj text,
  denom_social text,
  denom_comercial text,
  ticker_principal text not null,
  cluster_setorial text not null,
  subsetor text,
  data_inicio_cobertura date,
  data_fim_cobertura date,
  eh_grupo_eletrobras boolean not null default false,
  notas_societarias text,
  created_at timestamptz not null default now(),
  updated_at timestamptz not null default now(),
  constraint companies_cd_cvm_raw_digits check (cd_cvm_raw ~ '^[0-9]{6}$')
);

drop trigger if exists trg_companies_updated_at on public.companies;
create trigger trg_companies_updated_at
before update on public.companies
for each row execute function public.set_updated_at();

create table if not exists public.dfp_raw_documents (
  id uuid primary key default gen_random_uuid(),
  tipo_documento text not null,
  ano integer not null,
  arquivo_origem text not null,
  file_kind text not null,
  grupo_arquivo text,
  escopo text,
  url_zip text,
  hash_arquivo text not null,
  data_processamento timestamptz not null default now(),
  caminho_supabase_storage text,
  caminho_local text not null,
  encoding text not null default 'latin-1',
  separator text not null default ';',
  size_bytes bigint,
  rows_loaded integer,
  created_at timestamptz not null default now(),
  updated_at timestamptz not null default now(),
  constraint dfp_raw_documents_tipo_documento_check check (tipo_documento in ('DFP', 'ITR')),
  constraint dfp_raw_documents_escopo_check check (escopo is null or escopo in ('individual', 'consolidado')),
  constraint dfp_raw_documents_unique_file_hash unique (tipo_documento, ano, arquivo_origem, hash_arquivo)
);

drop trigger if exists trg_dfp_raw_documents_updated_at on public.dfp_raw_documents;
create trigger trg_dfp_raw_documents_updated_at
before update on public.dfp_raw_documents
for each row execute function public.set_updated_at();

create table if not exists public.dfp_document_registry (
  id bigserial primary key,
  documento_id uuid not null references public.dfp_raw_documents(id) on delete restrict,
  tipo_documento text not null,
  ano integer not null,
  cnpj_cia text not null,
  dt_refer date not null,
  versao integer not null,
  denom_cia text not null,
  cd_cvm integer not null references public.companies(cd_cvm),
  cd_cvm_raw text not null,
  categ_doc text,
  id_doc bigint,
  dt_receb date,
  link_doc text,
  hash_arquivo text not null,
  created_at timestamptz not null default now(),
  updated_at timestamptz not null default now(),
  constraint dfp_document_registry_tipo_documento_check check (tipo_documento in ('DFP', 'ITR')),
  constraint dfp_document_registry_cd_cvm_raw_digits check (cd_cvm_raw ~ '^[0-9]{6}$'),
  constraint dfp_document_registry_unique_doc unique (tipo_documento, cnpj_cia, dt_refer, versao, id_doc)
);

create index if not exists idx_dfp_document_registry_company_period
on public.dfp_document_registry (cd_cvm, tipo_documento, dt_refer, versao);

drop trigger if exists trg_dfp_document_registry_updated_at on public.dfp_document_registry;
create trigger trg_dfp_document_registry_updated_at
before update on public.dfp_document_registry
for each row execute function public.set_updated_at();

create table if not exists public.dfp_raw_lines (
  id bigserial primary key,
  documento_id uuid not null references public.dfp_raw_documents(id) on delete restrict,
  cd_cvm integer not null references public.companies(cd_cvm),
  cd_cvm_raw text not null,
  cnpj_cia text not null,
  denom_cia text not null,
  dt_refer date not null,
  versao integer not null,
  tipo_documento text not null,
  escopo text not null,
  grupo_dfp text not null,
  moeda text,
  escala_moeda_original text,
  ordem_exerc text not null,
  dt_ini_exerc date,
  dt_fim_exerc date,
  dt_ini_exerc_key date generated always as (coalesce(dt_ini_exerc, date '0001-01-01')) stored,
  dt_fim_exerc_key date generated always as (coalesce(dt_fim_exerc, date '0001-01-01')) stored,
  cd_conta text not null,
  ds_conta text,
  st_conta_fixa text,
  vl_conta_original numeric,
  vl_conta_normalizado numeric generated always as (
    case
      when upper(coalesce(escala_moeda_original, '')) = 'MIL' then vl_conta_original * 1000
      else vl_conta_original
    end
  ) stored,
  is_latest_version boolean not null default false,
  created_at timestamptz not null default now(),
  updated_at timestamptz not null default now(),
  constraint dfp_raw_lines_tipo_documento_check check (tipo_documento in ('DFP', 'ITR')),
  constraint dfp_raw_lines_escopo_check check (escopo in ('individual', 'consolidado')),
  constraint dfp_raw_lines_grupo_check check (grupo_dfp in ('BPA', 'BPP', 'DRE', 'DFC_MI')),
  constraint dfp_raw_lines_cd_cvm_raw_digits check (cd_cvm_raw ~ '^[0-9]{6}$'),
  constraint dfp_raw_lines_unique_line unique (
    tipo_documento,
    cd_cvm,
    dt_refer,
    versao,
    grupo_dfp,
    escopo,
    cd_conta,
    ordem_exerc,
    dt_ini_exerc_key,
    dt_fim_exerc_key
  )
);

create index if not exists idx_dfp_raw_lines_company_statement
on public.dfp_raw_lines (cd_cvm, dt_refer, grupo_dfp, escopo);

create index if not exists idx_dfp_raw_lines_latest
on public.dfp_raw_lines (cd_cvm, tipo_documento, dt_refer, grupo_dfp, escopo, is_latest_version);

drop trigger if exists trg_dfp_raw_lines_updated_at on public.dfp_raw_lines;
create trigger trg_dfp_raw_lines_updated_at
before update on public.dfp_raw_lines
for each row execute function public.set_updated_at();

create table if not exists public.account_mapping (
  id serial primary key,
  cd_conta_cvm text not null,
  grupo_dfp text not null,
  cluster_aplicavel text not null default 'geral',
  conta_padronizada text not null,
  sinal integer not null default 1,
  notas text,
  created_at timestamptz not null default now(),
  updated_at timestamptz not null default now(),
  constraint account_mapping_grupo_check check (grupo_dfp in ('BPA', 'BPP', 'DRE', 'DFC_MI')),
  constraint account_mapping_sinal_check check (sinal in (-1, 1)),
  constraint account_mapping_unique_mapping unique (cd_conta_cvm, grupo_dfp, cluster_aplicavel, conta_padronizada)
);

drop trigger if exists trg_account_mapping_updated_at on public.account_mapping;
create trigger trg_account_mapping_updated_at
before update on public.account_mapping
for each row execute function public.set_updated_at();

create or replace procedure public.recompute_dfp_raw_latest_versions()
language sql
as $$
  with ranked as (
    select
      id,
      row_number() over (
        partition by cd_cvm, dt_refer, tipo_documento, grupo_dfp, escopo, cd_conta, ordem_exerc,
          dt_ini_exerc_key, dt_fim_exerc_key
        order by versao desc, id desc
      ) = 1 as should_be_latest
    from public.dfp_raw_lines
  )
  update public.dfp_raw_lines target
  set is_latest_version = ranked.should_be_latest
  from ranked
  where target.id = ranked.id
    and target.is_latest_version is distinct from ranked.should_be_latest;
$$;

create or replace view public.dfp_harmonized as
select
  lines.cd_cvm,
  companies.ticker_principal,
  companies.cluster_setorial,
  lines.dt_refer,
  lines.versao,
  lines.tipo_documento,
  lines.escopo,
  lines.grupo_dfp,
  lines.ordem_exerc,
  lines.dt_ini_exerc,
  lines.dt_fim_exerc,
  mapping.cluster_aplicavel,
  mapping.conta_padronizada,
  mapping.sinal,
  lines.cd_conta,
  lines.ds_conta,
  lines.vl_conta_normalizado * mapping.sinal as vl_conta_harmonizado,
  lines.documento_id
from public.dfp_raw_lines lines
join public.companies companies
  on companies.cd_cvm = lines.cd_cvm
join public.account_mapping mapping
  on mapping.cd_conta_cvm = lines.cd_conta
 and mapping.grupo_dfp = lines.grupo_dfp
 and mapping.cluster_aplicavel in ('geral', companies.cluster_setorial)
where lines.is_latest_version;

from __future__ import annotations

import argparse
import csv
import hashlib
import os
import re
from pathlib import Path
from typing import Iterable


INCLUDED_STATUSES = {"document_registry", "included_mvp"}
STATEMENT_STATUS = "included_mvp"
REGISTRY_STATUS = "document_registry"


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Ingest CVM document registry and MVP raw statement lines into Postgres."
    )
    parser.add_argument("--manifest", default="manifests/discovery_manifest.csv")
    parser.add_argument("--companies", default="manifests/company_scope_resolved.csv")
    parser.add_argument("--database-url", default=os.getenv("SUPABASE_DB_URL") or os.getenv("DATABASE_URL"))
    parser.add_argument("--dry-run", action="store_true", help="Scan and count rows without writing to Postgres.")
    parser.add_argument("--batch-size", type=int, default=5000)
    parser.add_argument("--max-files", type=int, help="Limit files for validation runs.")
    parser.add_argument("--document-types", nargs="*", choices=["DFP", "ITR"], default=["DFP", "ITR"])
    parser.add_argument("--groups", nargs="*", choices=["BPA", "BPP", "DRE", "DFC_MI"], default=["BPA", "BPP", "DRE", "DFC_MI"])
    parser.add_argument("--skip-registry", action="store_true")
    parser.add_argument("--skip-statements", action="store_true")
    parser.add_argument("--skip-latest-recompute", action="store_true")
    parser.add_argument(
        "--latest-recompute-mode",
        choices=["chunked", "procedure"],
        default="chunked",
        help="Use chunked Python-side recompute by default to avoid large temporary files on Supabase.",
    )
    parser.add_argument(
        "--resume",
        action="store_true",
        help="Skip files already registered with the same hash and a non-null rows_loaded value.",
    )
    return parser.parse_args()


def require_psycopg():
    try:
        import psycopg  # type: ignore
    except ImportError as exc:
        raise SystemExit(
            "psycopg is required for database ingestion. Install requirements or run with --dry-run."
        ) from exc
    return psycopg


def normalize_cd_cvm(value: str | None) -> tuple[str, int | None]:
    digits = re.sub(r"\D", "", value or "")
    if not digits:
        return "", None
    return digits.zfill(6), int(digits)


def nullable(value: str | None) -> str | None:
    if value is None:
        return None
    stripped = value.strip()
    return stripped or None


def nullable_int(value: str | None) -> int | None:
    stripped = nullable(value)
    return int(stripped) if stripped is not None else None


def truthy(value: str | None) -> bool:
    return (value or "").strip().lower() in {"true", "1", "yes", "y"}


def canonical_zip_url(tipo_documento: str, ano: int) -> str:
    lower = tipo_documento.lower()
    upper = tipo_documento.upper()
    return f"https://dados.cvm.gov.br/dados/CIA_ABERTA/DOC/{upper}/DADOS/{lower}_cia_aberta_{ano}.zip"


def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def read_selected_companies(path: Path) -> list[dict[str, str]]:
    if not path.exists():
        raise SystemExit(f"Resolved company file not found: {path}. Run scripts/resolve_company_scope.py first.")
    companies: list[dict[str, str]] = []
    with path.open("r", encoding="utf-8", newline="") as handle:
        for row in csv.DictReader(handle):
            if row.get("selected") == "true" and row.get("cd_cvm"):
                companies.append(row)
    if not companies:
        raise SystemExit(f"No selected companies found in {path}")
    return companies


def read_manifest(path: Path, document_types: set[str], groups: set[str]) -> list[dict[str, str]]:
    rows: list[dict[str, str]] = []
    with path.open("r", encoding="utf-8", newline="") as handle:
        for row in csv.DictReader(handle):
            if row["mvp_status"] not in INCLUDED_STATUSES:
                continue
            if row["document_type"] not in document_types:
                continue
            if row["mvp_status"] == STATEMENT_STATUS and row["statement_group"] not in groups:
                continue
            rows.append(row)
    return sorted(rows, key=lambda item: (item["mvp_status"] != REGISTRY_STATUS, item["document_type"], item["year"], item["file_name"]))


def batched(items: list[tuple], batch_size: int) -> Iterable[list[tuple]]:
    for start in range(0, len(items), batch_size):
        yield items[start : start + batch_size]


def upsert_companies(conn, companies: list[dict[str, str]]) -> None:
    sql = """
        insert into public.companies (
          cd_cvm, cd_cvm_raw, cnpj, denom_social, denom_comercial,
          ticker_principal, cluster_setorial, subsetor, data_inicio_cobertura,
          data_fim_cobertura, eh_grupo_eletrobras, notas_societarias
        )
        values (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
        on conflict (cd_cvm) do update set
          cd_cvm_raw = excluded.cd_cvm_raw,
          cnpj = excluded.cnpj,
          denom_social = excluded.denom_social,
          denom_comercial = excluded.denom_comercial,
          ticker_principal = excluded.ticker_principal,
          cluster_setorial = excluded.cluster_setorial,
          subsetor = excluded.subsetor,
          data_inicio_cobertura = excluded.data_inicio_cobertura,
          data_fim_cobertura = excluded.data_fim_cobertura,
          eh_grupo_eletrobras = excluded.eh_grupo_eletrobras,
          notas_societarias = excluded.notas_societarias
    """
    values = []
    for row in companies:
        cd_cvm_raw, cd_cvm_int = normalize_cd_cvm(row["cd_cvm_raw"])
        values.append(
            (
                cd_cvm_int,
                cd_cvm_raw,
                nullable(row.get("cnpj")),
                nullable(row.get("denom_mais_recente")) or nullable(row.get("denom_mais_frequente")),
                nullable(row.get("company_label")),
                nullable(row.get("ticker_principal")),
                nullable(row.get("cluster_setorial")),
                nullable(row.get("subsetor")),
                nullable(row.get("data_inicio_cobertura")),
                nullable(row.get("data_fim_cobertura")),
                truthy(row.get("eh_grupo_eletrobras")),
                nullable(row.get("notas_societarias")),
            )
        )
    with conn.cursor() as cur:
        cur.executemany(sql, values)


def upsert_raw_document(conn, manifest_row: dict[str, str], file_hash: str, size_bytes: int) -> str:
    escopo = {"con": "consolidado", "ind": "individual", "": None}[manifest_row["scope"]]
    sql = """
        insert into public.dfp_raw_documents (
          tipo_documento, ano, arquivo_origem, file_kind, grupo_arquivo, escopo,
          url_zip, hash_arquivo, caminho_local, encoding, separator, size_bytes
        )
        values (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
        on conflict on constraint dfp_raw_documents_unique_file_hash do update set
          file_kind = excluded.file_kind,
          grupo_arquivo = excluded.grupo_arquivo,
          escopo = excluded.escopo,
          url_zip = excluded.url_zip,
          caminho_local = excluded.caminho_local,
          encoding = excluded.encoding,
          separator = excluded.separator,
          size_bytes = excluded.size_bytes,
          data_processamento = now()
        returning id
    """
    params = (
        manifest_row["document_type"],
        int(manifest_row["year"]),
        manifest_row["file_name"],
        manifest_row["file_kind"],
        manifest_row["statement_group"],
        escopo,
        canonical_zip_url(manifest_row["document_type"], int(manifest_row["year"])),
        file_hash,
        str(Path(manifest_row["path"]).resolve()),
        manifest_row["encoding"],
        manifest_row["separator"],
        size_bytes,
    )
    with conn.cursor() as cur:
        cur.execute(sql, params)
        return str(cur.fetchone()[0])


def update_document_rows(conn, document_id: str, rows_loaded: int) -> None:
    with conn.cursor() as cur:
        cur.execute(
            "update public.dfp_raw_documents set rows_loaded = %s where id = %s",
            (rows_loaded, document_id),
        )


def already_loaded(conn, manifest_row: dict[str, str], file_hash: str) -> bool:
    sql = """
        select 1
        from public.dfp_raw_documents
        where tipo_documento = %s
          and ano = %s
          and arquivo_origem = %s
          and hash_arquivo = %s
          and rows_loaded is not null
        limit 1
    """
    with conn.cursor() as cur:
        cur.execute(
            sql,
            (
                manifest_row["document_type"],
                int(manifest_row["year"]),
                manifest_row["file_name"],
                file_hash,
            ),
        )
        return cur.fetchone() is not None


def upsert_registry_batch(conn, rows: list[tuple]) -> None:
    sql = """
        insert into public.dfp_document_registry (
          documento_id, tipo_documento, ano, cnpj_cia, dt_refer, versao,
          denom_cia, cd_cvm, cd_cvm_raw, categ_doc, id_doc, dt_receb,
          link_doc, hash_arquivo
        )
        values (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
        on conflict on constraint dfp_document_registry_unique_doc do update set
          documento_id = excluded.documento_id,
          ano = excluded.ano,
          denom_cia = excluded.denom_cia,
          cd_cvm = excluded.cd_cvm,
          cd_cvm_raw = excluded.cd_cvm_raw,
          categ_doc = excluded.categ_doc,
          dt_receb = excluded.dt_receb,
          link_doc = excluded.link_doc,
          hash_arquivo = excluded.hash_arquivo
    """
    with conn.cursor() as cur:
        cur.executemany(sql, rows)


def upsert_raw_lines_batch(conn, rows: list[tuple]) -> None:
    sql = """
        insert into public.dfp_raw_lines (
          documento_id, cd_cvm, cd_cvm_raw, cnpj_cia, denom_cia, dt_refer,
          versao, tipo_documento, escopo, grupo_dfp, moeda, escala_moeda_original,
          ordem_exerc, dt_ini_exerc, dt_fim_exerc, cd_conta, ds_conta,
          st_conta_fixa, vl_conta_original
        )
        values (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
        on conflict on constraint dfp_raw_lines_unique_line do update set
          documento_id = excluded.documento_id,
          cd_cvm_raw = excluded.cd_cvm_raw,
          cnpj_cia = excluded.cnpj_cia,
          denom_cia = excluded.denom_cia,
          moeda = excluded.moeda,
          escala_moeda_original = excluded.escala_moeda_original,
          dt_ini_exerc = excluded.dt_ini_exerc,
          dt_fim_exerc = excluded.dt_fim_exerc,
          ds_conta = excluded.ds_conta,
          st_conta_fixa = excluded.st_conta_fixa,
          vl_conta_original = excluded.vl_conta_original
    """
    with conn.cursor() as cur:
        cur.executemany(sql, rows)


def process_registry_file(
    conn,
    manifest_row: dict[str, str],
    company_raw_codes: set[str],
    file_hash: str,
    document_id: str | None,
    batch_size: int,
    dry_run: bool,
) -> int:
    matched = 0
    batch: list[tuple] = []
    path = Path(manifest_row["path"])
    with path.open("r", encoding="latin-1", newline="") as handle:
        for row in csv.DictReader(handle, delimiter=";"):
            cd_cvm_raw, cd_cvm_int = normalize_cd_cvm(row.get("CD_CVM"))
            if cd_cvm_raw not in company_raw_codes or cd_cvm_int is None:
                continue
            matched += 1
            if dry_run:
                continue
            batch.append(
                (
                    document_id,
                    manifest_row["document_type"],
                    int(manifest_row["year"]),
                    row["CNPJ_CIA"],
                    row["DT_REFER"],
                    int(row["VERSAO"]),
                    row["DENOM_CIA"],
                    cd_cvm_int,
                    cd_cvm_raw,
                    nullable(row.get("CATEG_DOC")),
                    nullable_int(row.get("ID_DOC")),
                    nullable(row.get("DT_RECEB")),
                    nullable(row.get("LINK_DOC")),
                    file_hash,
                )
            )
            if len(batch) >= batch_size:
                upsert_registry_batch(conn, batch)
                batch.clear()
    if batch:
        upsert_registry_batch(conn, batch)
    return matched


def process_statement_file(
    conn,
    manifest_row: dict[str, str],
    company_raw_codes: set[str],
    document_id: str | None,
    batch_size: int,
    dry_run: bool,
) -> int:
    matched = 0
    batch: list[tuple] = []
    path = Path(manifest_row["path"])
    escopo = {"con": "consolidado", "ind": "individual"}[manifest_row["scope"]]
    with path.open("r", encoding="latin-1", newline="") as handle:
        for row in csv.DictReader(handle, delimiter=";"):
            cd_cvm_raw, cd_cvm_int = normalize_cd_cvm(row.get("CD_CVM"))
            if cd_cvm_raw not in company_raw_codes or cd_cvm_int is None:
                continue
            matched += 1
            if dry_run:
                continue
            batch.append(
                (
                    document_id,
                    cd_cvm_int,
                    cd_cvm_raw,
                    row["CNPJ_CIA"],
                    row["DENOM_CIA"],
                    row["DT_REFER"],
                    int(row["VERSAO"]),
                    manifest_row["document_type"],
                    escopo,
                    manifest_row["statement_group"],
                    nullable(row.get("MOEDA")),
                    nullable(row.get("ESCALA_MOEDA")),
                    row["ORDEM_EXERC"],
                    nullable(row.get("DT_INI_EXERC")),
                    nullable(row.get("DT_FIM_EXERC")),
                    row["CD_CONTA"],
                    nullable(row.get("DS_CONTA")),
                    nullable(row.get("ST_CONTA_FIXA")),
                    nullable(row.get("VL_CONTA")),
                )
            )
            if len(batch) >= batch_size:
                upsert_raw_lines_batch(conn, batch)
                batch.clear()
    if batch:
        upsert_raw_lines_batch(conn, batch)
    return matched


def recompute_latest_versions_chunked(conn) -> int:
    combos_sql = """
        select distinct cd_cvm, tipo_documento, grupo_dfp, escopo
        from public.dfp_raw_lines
        order by cd_cvm, tipo_documento, grupo_dfp, escopo
    """
    reset_sql = """
        update public.dfp_raw_lines
        set is_latest_version = false
        where cd_cvm = %s
          and tipo_documento = %s
          and grupo_dfp = %s
          and escopo = %s
          and is_latest_version
    """
    mark_sql = """
        with ranked as (
          select
            id,
            row_number() over (
              partition by dt_refer, cd_conta, ordem_exerc, dt_ini_exerc_key, dt_fim_exerc_key
              order by versao desc, id desc
            ) = 1 as should_be_latest
          from public.dfp_raw_lines
          where cd_cvm = %s
            and tipo_documento = %s
            and grupo_dfp = %s
            and escopo = %s
        )
        update public.dfp_raw_lines target
        set is_latest_version = true
        from ranked
        where target.id = ranked.id
          and ranked.should_be_latest
          and not target.is_latest_version
    """
    with conn.cursor() as cur:
        cur.execute(combos_sql)
        combos = cur.fetchall()

    for index, combo in enumerate(combos, start=1):
        with conn.cursor() as cur:
            cur.execute(reset_sql, combo)
            cur.execute(mark_sql, combo)
        conn.commit()
        print(
            "latest_recompute_chunk="
            f"{index}/{len(combos)} cd_cvm={combo[0]} tipo={combo[1]} grupo={combo[2]} escopo={combo[3]}"
        )
    return len(combos)


def main() -> None:
    args = parse_args()
    companies = read_selected_companies(Path(args.companies))
    company_raw_codes = {normalize_cd_cvm(row["cd_cvm_raw"])[0] for row in companies}
    manifest_rows = read_manifest(Path(args.manifest), set(args.document_types), set(args.groups))

    if args.skip_registry:
        manifest_rows = [row for row in manifest_rows if row["mvp_status"] != REGISTRY_STATUS]
    if args.skip_statements:
        manifest_rows = [row for row in manifest_rows if row["mvp_status"] != STATEMENT_STATUS]
    if args.max_files:
        manifest_rows = manifest_rows[: args.max_files]

    conn = None
    if not args.dry_run:
        if not args.database_url:
            raise SystemExit("Set SUPABASE_DB_URL or DATABASE_URL, or run with --dry-run.")
        psycopg = require_psycopg()
        conn = psycopg.connect(args.database_url)
        upsert_companies(conn, companies)
        conn.commit()

    total_matched = 0
    processed_files = 0
    skipped_files = 0
    try:
        for manifest_row in manifest_rows:
            path = Path(manifest_row["path"])
            file_hash = sha256_file(path)
            document_id = None
            if args.resume and not args.dry_run and already_loaded(conn, manifest_row, file_hash):
                skipped_files += 1
                print(f"{manifest_row['file_name']}: skipped_already_loaded=true")
                continue
            if not args.dry_run:
                document_id = upsert_raw_document(conn, manifest_row, file_hash, path.stat().st_size)

            if manifest_row["mvp_status"] == REGISTRY_STATUS:
                matched = process_registry_file(
                    conn, manifest_row, company_raw_codes, file_hash, document_id, args.batch_size, args.dry_run
                )
            else:
                matched = process_statement_file(
                    conn, manifest_row, company_raw_codes, document_id, args.batch_size, args.dry_run
                )

            if not args.dry_run:
                update_document_rows(conn, document_id, matched)
                conn.commit()

            processed_files += 1
            total_matched += matched
            print(f"{manifest_row['file_name']}: matched_rows={matched}")

        if not args.dry_run and not args.skip_latest_recompute:
            if args.latest_recompute_mode == "procedure":
                with conn.cursor() as cur:
                    cur.execute("call public.recompute_dfp_raw_latest_versions()")
                conn.commit()
            else:
                recompute_latest_versions_chunked(conn)
    except Exception:
        if conn is not None:
            conn.rollback()
        raise
    finally:
        if conn is not None:
            conn.close()

    print(f"processed_files={processed_files}")
    print(f"skipped_files={skipped_files}")
    print(f"matched_rows={total_matched}")
    print(f"selected_companies={len(company_raw_codes)}")
    print(f"dry_run={str(args.dry_run).lower()}")


if __name__ == "__main__":
    main()

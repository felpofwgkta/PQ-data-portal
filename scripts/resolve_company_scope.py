from __future__ import annotations

import argparse
import csv
import re
import unicodedata
from collections import Counter, defaultdict
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path


def normalize_text(value: str) -> str:
    ascii_text = unicodedata.normalize("NFKD", value or "").encode("ascii", "ignore").decode("ascii")
    return re.sub(r"[^a-z0-9]+", " ", ascii_text.lower()).strip()


def normalize_cd_cvm(value: str | None) -> tuple[str, int | None]:
    digits = re.sub(r"\D", "", value or "")
    if not digits:
        return "", None
    return digits.zfill(6), int(digits)


@dataclass(frozen=True)
class ScopeCompany:
    scope_id: str
    ticker_principal: str
    company_label: str
    match_terms: list[str]
    cd_cvm_hint_raw: str
    cd_cvm_hint: int | None
    cluster_setorial: str
    subsetor: str
    eh_grupo_eletrobras: bool
    include_core: bool
    notas_societarias: str


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Resolve MVP company scope against CVM document registry files."
    )
    parser.add_argument("--scope", default="config/company_scope.csv")
    parser.add_argument("--manifest", default="manifests/discovery_manifest.csv")
    parser.add_argument("--output-candidates", default="manifests/company_candidates.csv")
    parser.add_argument("--output-resolved", default="manifests/company_scope_resolved.csv")
    return parser.parse_args()


def read_scope(path: Path) -> list[ScopeCompany]:
    companies: list[ScopeCompany] = []
    with path.open("r", encoding="utf-8", newline="") as handle:
        for row in csv.DictReader(handle):
            hint_raw, hint_int = normalize_cd_cvm(row.get("cd_cvm_hint"))
            terms = [
                normalize_text(term)
                for term in (row.get("match_terms") or "").split("|")
                if normalize_text(term)
            ]
            companies.append(
                ScopeCompany(
                    scope_id=row["scope_id"].strip(),
                    ticker_principal=row["ticker_principal"].strip(),
                    company_label=row["company_label"].strip(),
                    match_terms=terms,
                    cd_cvm_hint_raw=hint_raw,
                    cd_cvm_hint=hint_int,
                    cluster_setorial=row["cluster_setorial"].strip(),
                    subsetor=row.get("subsetor", "").strip(),
                    eh_grupo_eletrobras=(row.get("eh_grupo_eletrobras", "").lower() == "true"),
                    include_core=(row.get("include_core", "").lower() == "true"),
                    notas_societarias=row.get("notas_societarias", "").strip(),
                )
            )
    return companies


def read_registry_paths(manifest_path: Path) -> list[tuple[Path, str, int]]:
    paths: list[tuple[Path, str, int]] = []
    with manifest_path.open("r", encoding="utf-8", newline="") as handle:
        for row in csv.DictReader(handle):
            if row["mvp_status"] != "document_registry":
                continue
            paths.append((Path(row["path"]), row["document_type"], int(row["year"])))
    return paths


def parse_date(value: str) -> datetime | None:
    if not value:
        return None
    return datetime.strptime(value, "%Y-%m-%d")


def scan_registries(
    registry_paths: list[tuple[Path, str, int]],
    companies: list[ScopeCompany],
) -> tuple[list[dict[str, object]], list[dict[str, object]]]:
    candidate_stats: dict[tuple[str, str], dict[str, object]] = {}

    for path, document_type, file_year in registry_paths:
        with path.open("r", encoding="latin-1", newline="") as handle:
            for row in csv.DictReader(handle, delimiter=";"):
                denom_norm = normalize_text(row.get("DENOM_CIA", ""))
                cd_cvm_raw, cd_cvm_int = normalize_cd_cvm(row.get("CD_CVM"))
                if not cd_cvm_raw or cd_cvm_int is None:
                    continue

                for company in companies:
                    matched_by_term = any(term in denom_norm for term in company.match_terms)
                    matched_by_hint = company.cd_cvm_hint == cd_cvm_int if company.cd_cvm_hint else False
                    if not matched_by_term and not matched_by_hint:
                        continue

                    key = (company.scope_id, cd_cvm_raw)
                    if key not in candidate_stats:
                        candidate_stats[key] = {
                            "company": company,
                            "cd_cvm_raw": cd_cvm_raw,
                            "cd_cvm": cd_cvm_int,
                            "document_rows": 0,
                            "document_types": set(),
                            "years": set(),
                            "dt_refers": [],
                            "cnpjs": Counter(),
                            "denoms": Counter(),
                            "latest_dt_refer": None,
                            "latest_denom": "",
                            "matched_by_hint": False,
                            "matched_by_term": False,
                        }

                    stats = candidate_stats[key]
                    stats["document_rows"] = int(stats["document_rows"]) + 1
                    stats["document_types"].add(document_type)
                    stats["years"].add(file_year)
                    stats["cnpjs"][row.get("CNPJ_CIA", "")] += 1
                    stats["denoms"][row.get("DENOM_CIA", "")] += 1
                    stats["matched_by_hint"] = bool(stats["matched_by_hint"]) or matched_by_hint
                    stats["matched_by_term"] = bool(stats["matched_by_term"]) or matched_by_term

                    dt_refer = parse_date(row.get("DT_REFER", ""))
                    if dt_refer:
                        stats["dt_refers"].append(dt_refer)
                        latest_dt = stats["latest_dt_refer"]
                        if latest_dt is None or dt_refer >= latest_dt:
                            stats["latest_dt_refer"] = dt_refer
                            stats["latest_denom"] = row.get("DENOM_CIA", "")

    candidates: list[dict[str, object]] = []
    by_scope: dict[str, list[dict[str, object]]] = defaultdict(list)
    for stats in candidate_stats.values():
        company: ScopeCompany = stats["company"]
        years = sorted(stats["years"])
        dates = sorted(stats["dt_refers"])
        cnpj = stats["cnpjs"].most_common(1)[0][0] if stats["cnpjs"] else ""
        common_denom = stats["denoms"].most_common(1)[0][0] if stats["denoms"] else ""
        candidate = {
            "scope_id": company.scope_id,
            "ticker_principal": company.ticker_principal,
            "company_label": company.company_label,
            "cd_cvm": stats["cd_cvm"],
            "cd_cvm_raw": stats["cd_cvm_raw"],
            "cnpj": cnpj,
            "denom_mais_frequente": common_denom,
            "denom_mais_recente": stats["latest_denom"],
            "cluster_setorial": company.cluster_setorial,
            "subsetor": company.subsetor,
            "eh_grupo_eletrobras": str(company.eh_grupo_eletrobras).lower(),
            "include_core": str(company.include_core).lower(),
            "data_inicio_cobertura": dates[0].date().isoformat() if dates else "",
            "data_fim_cobertura": dates[-1].date().isoformat() if dates else "",
            "primeiro_ano_arquivo": years[0] if years else "",
            "ultimo_ano_arquivo": years[-1] if years else "",
            "document_rows": stats["document_rows"],
            "document_types": "|".join(sorted(stats["document_types"])),
            "matched_by_hint": str(stats["matched_by_hint"]).lower(),
            "matched_by_term": str(stats["matched_by_term"]).lower(),
            "notas_societarias": company.notas_societarias,
        }
        candidates.append(candidate)
        by_scope[company.scope_id].append(candidate)

    resolved: list[dict[str, object]] = []
    for company in companies:
        scope_candidates = sorted(
            by_scope.get(company.scope_id, []),
            key=lambda item: (item["matched_by_hint"] != "true", -int(item["document_rows"])),
        )
        selected_candidates = []
        selected_reason = "no_candidate"

        hint_matches = [item for item in scope_candidates if item["matched_by_hint"] == "true"]
        if hint_matches:
            selected_candidates = hint_matches
            selected_reason = "hint_match"
        elif len(scope_candidates) == 1:
            selected_candidates = scope_candidates
            selected_reason = "unique_candidate"
        elif len(scope_candidates) > 1:
            selected_reason = "multiple_candidates_review_required"

        if selected_candidates:
            for item in selected_candidates:
                row = dict(item)
                row["selected"] = "true"
                row["selected_reason"] = selected_reason
                resolved.append(row)
        else:
            resolved.append(
                {
                    "scope_id": company.scope_id,
                    "ticker_principal": company.ticker_principal,
                    "company_label": company.company_label,
                    "cd_cvm": "",
                    "cd_cvm_raw": "",
                    "cnpj": "",
                    "denom_mais_frequente": "",
                    "denom_mais_recente": "",
                    "cluster_setorial": company.cluster_setorial,
                    "subsetor": company.subsetor,
                    "eh_grupo_eletrobras": str(company.eh_grupo_eletrobras).lower(),
                    "include_core": str(company.include_core).lower(),
                    "data_inicio_cobertura": "",
                    "data_fim_cobertura": "",
                    "primeiro_ano_arquivo": "",
                    "ultimo_ano_arquivo": "",
                    "document_rows": 0,
                    "document_types": "",
                    "matched_by_hint": "false",
                    "matched_by_term": "false",
                    "notas_societarias": company.notas_societarias,
                    "selected": "false",
                    "selected_reason": selected_reason,
                }
            )

    return sorted(candidates, key=lambda item: (item["scope_id"], str(item["cd_cvm_raw"]))), resolved


def write_csv(path: Path, rows: list[dict[str, object]]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    if not rows:
        raise ValueError(f"No rows to write: {path}")
    with path.open("w", encoding="utf-8", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=list(rows[0].keys()))
        writer.writeheader()
        writer.writerows(rows)


def main() -> None:
    args = parse_args()
    companies = read_scope(Path(args.scope))
    registry_paths = read_registry_paths(Path(args.manifest))
    candidates, resolved = scan_registries(registry_paths, companies)
    write_csv(Path(args.output_candidates), candidates)
    write_csv(Path(args.output_resolved), resolved)

    selected = sum(1 for row in resolved if row["selected"] == "true")
    unresolved = [row for row in resolved if row["selected"] != "true"]
    print(f"candidates={args.output_candidates}")
    print(f"resolved={args.output_resolved}")
    print(f"selected_companies={selected}")
    print(f"unresolved_companies={len(unresolved)}")
    if unresolved:
        unresolved_ids = ", ".join(row["scope_id"] for row in unresolved)
        print(f"unresolved_scope_ids={unresolved_ids}")


if __name__ == "__main__":
    main()

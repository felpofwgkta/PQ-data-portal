from __future__ import annotations

import argparse
import csv
import json
import re
from collections import Counter, defaultdict
from dataclasses import asdict, dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Iterable


MVP_STATEMENT_GROUPS = {"BPA", "BPP", "DRE", "DFC_MI"}
EXCLUDED_STATEMENT_GROUPS = {"DRA", "DMPL", "DVA", "DFC_MD"}
ALL_STATEMENT_GROUPS = MVP_STATEMENT_GROUPS | EXCLUDED_STATEMENT_GROUPS
DOCUMENT_REGISTRY_GROUP = "cadastro_documento"
AUXILIARY_GROUPS = {"parecer", "composicao_capital"}
RAW_ROOTS = {
    "DFP": Path("raw-data") / "dfp-csv",
    "ITR": Path("raw-data") / "itr-csv",
}


STATEMENT_RE = re.compile(
    r"^(?P<prefix>dfp|itr)_cia_aberta_"
    r"(?P<group>BPA|BPP|DRE|DRA|DFC_MD|DFC_MI|DMPL|DVA)_"
    r"(?P<scope>ind|con)_(?P<year>\d{4})\.csv$",
    re.IGNORECASE,
)
REGISTRY_RE = re.compile(
    r"^(?P<prefix>dfp|itr)_cia_aberta_(?P<year>\d{4})\.csv$",
    re.IGNORECASE,
)
AUXILIARY_RE = re.compile(
    r"^(?P<prefix>dfp|itr)_cia_aberta_"
    r"(?P<group>parecer|composicao_capital)_(?P<year>\d{4})\.csv$",
    re.IGNORECASE,
)


@dataclass
class ManifestRow:
    path: str
    file_name: str
    document_type: str
    year: int | None
    file_kind: str
    statement_group: str
    scope: str
    mvp_status: str
    encoding: str
    separator: str
    size_bytes: int
    size_mb: float
    modified_utc: str
    column_count: int
    header: str


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Build a local discovery manifest for CVM DFP/ITR CSV files."
    )
    parser.add_argument(
        "--raw-root",
        default="raw-data",
        help="Directory containing dfp-csv and itr-csv folders.",
    )
    parser.add_argument(
        "--output-dir",
        default="manifests",
        help="Directory where manifest outputs will be written.",
    )
    return parser.parse_args()


def classify_csv(path: Path) -> tuple[str, int | None, str, str, str, str]:
    name = path.name

    match = STATEMENT_RE.match(name)
    if match:
        document_type = match.group("prefix").upper()
        group = match.group("group").upper()
        scope = match.group("scope").lower()
        year = int(match.group("year"))
        status = "included_mvp" if group in MVP_STATEMENT_GROUPS else "excluded_mvp"
        return document_type, year, "statement", group, scope, status

    match = REGISTRY_RE.match(name)
    if match:
        document_type = match.group("prefix").upper()
        year = int(match.group("year"))
        return (
            document_type,
            year,
            "document_registry",
            DOCUMENT_REGISTRY_GROUP,
            "",
            "document_registry",
        )

    match = AUXILIARY_RE.match(name)
    if match:
        document_type = match.group("prefix").upper()
        group = match.group("group").lower()
        year = int(match.group("year"))
        status = "auxiliary_defer" if group == "parecer" else "auxiliary_out_of_scope"
        return document_type, year, "auxiliary", group, "", status

    return "unknown", None, "unclassified", "", "", "unclassified"


def read_header(path: Path) -> tuple[str, int]:
    with path.open("r", encoding="latin-1", newline="") as handle:
        header = handle.readline().strip("\r\n")
    column_count = len(header.split(";")) if header else 0
    return header, column_count


def iter_csv_files(raw_root: Path) -> Iterable[Path]:
    for root in RAW_ROOTS.values():
        folder = raw_root / root.name
        if not folder.exists():
            continue
        yield from sorted(folder.glob("*.csv"))


def build_manifest(raw_root: Path) -> list[ManifestRow]:
    rows: list[ManifestRow] = []
    for path in iter_csv_files(raw_root):
        stat = path.stat()
        document_type, year, file_kind, group, scope, status = classify_csv(path)
        header, column_count = read_header(path)
        modified_utc = datetime.fromtimestamp(stat.st_mtime, tz=timezone.utc).isoformat()
        rows.append(
            ManifestRow(
                path=path.as_posix(),
                file_name=path.name,
                document_type=document_type,
                year=year,
                file_kind=file_kind,
                statement_group=group,
                scope=scope,
                mvp_status=status,
                encoding="latin-1",
                separator=";",
                size_bytes=stat.st_size,
                size_mb=round(stat.st_size / 1024 / 1024, 4),
                modified_utc=modified_utc,
                column_count=column_count,
                header=header,
            )
        )
    return rows


def build_summary(rows: list[ManifestRow]) -> dict[str, object]:
    by_status = Counter(row.mvp_status for row in rows)
    by_kind = Counter(row.file_kind for row in rows)
    by_doc = Counter(row.document_type for row in rows)
    by_group_scope = Counter(
        (
            row.document_type,
            row.statement_group,
            row.scope,
            row.mvp_status,
        )
        for row in rows
    )

    years_by_doc: dict[str, list[int]] = defaultdict(list)
    for row in rows:
        if row.year is not None:
            years_by_doc[row.document_type].append(row.year)

    group_scope_rows = []
    for (document_type, group, scope, status), count in sorted(by_group_scope.items()):
        years = sorted(
            {
                row.year
                for row in rows
                if row.document_type == document_type
                and row.statement_group == group
                and row.scope == scope
                and row.mvp_status == status
                and row.year is not None
            }
        )
        sample = next(
            (
                row.file_name
                for row in rows
                if row.document_type == document_type
                and row.statement_group == group
                and row.scope == scope
                and row.mvp_status == status
            ),
            "",
        )
        group_scope_rows.append(
            {
                "document_type": document_type,
                "statement_group": group,
                "scope": scope,
                "mvp_status": status,
                "file_count": count,
                "first_year": min(years) if years else None,
                "last_year": max(years) if years else None,
                "sample_file": sample,
            }
        )

    total_size = sum(row.size_bytes for row in rows)
    return {
        "generated_at_utc": datetime.now(tz=timezone.utc).isoformat(),
        "raw_roots": {key: value.as_posix() for key, value in RAW_ROOTS.items()},
        "mvp_statement_groups": sorted(MVP_STATEMENT_GROUPS),
        "excluded_statement_groups": sorted(EXCLUDED_STATEMENT_GROUPS),
        "document_registry_group": DOCUMENT_REGISTRY_GROUP,
        "auxiliary_groups": sorted(AUXILIARY_GROUPS),
        "file_count": len(rows),
        "total_size_bytes": total_size,
        "total_size_gib": round(total_size / 1024 / 1024 / 1024, 4),
        "counts_by_status": dict(sorted(by_status.items())),
        "counts_by_kind": dict(sorted(by_kind.items())),
        "counts_by_document_type": dict(sorted(by_doc.items())),
        "years_by_document_type": {
            doc: {
                "first_year": min(years),
                "last_year": max(years),
                "years": sorted(set(years)),
            }
            for doc, years in sorted(years_by_doc.items())
            if years
        },
        "counts_by_group_scope": group_scope_rows,
    }


def write_manifest(rows: list[ManifestRow], output_dir: Path) -> Path:
    output_dir.mkdir(parents=True, exist_ok=True)
    output_path = output_dir / "discovery_manifest.csv"
    with output_path.open("w", encoding="utf-8", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=list(asdict(rows[0]).keys()))
        writer.writeheader()
        for row in rows:
            writer.writerow(asdict(row))
    return output_path


def write_summary(summary: dict[str, object], output_dir: Path) -> Path:
    output_dir.mkdir(parents=True, exist_ok=True)
    output_path = output_dir / "discovery_summary.json"
    with output_path.open("w", encoding="utf-8") as handle:
        json.dump(summary, handle, indent=2, ensure_ascii=False)
        handle.write("\n")
    return output_path


def main() -> None:
    args = parse_args()
    project_root = Path.cwd()
    raw_root = project_root / args.raw_root
    output_dir = project_root / args.output_dir

    rows = build_manifest(raw_root)
    if not rows:
        raise SystemExit(f"No CSV files found under {raw_root}")

    manifest_path = write_manifest(rows, output_dir)
    summary = build_summary(rows)
    summary_path = write_summary(summary, output_dir)

    print(f"manifest={manifest_path}")
    print(f"summary={summary_path}")
    print(f"file_count={summary['file_count']}")
    print(f"counts_by_status={summary['counts_by_status']}")


if __name__ == "__main__":
    main()

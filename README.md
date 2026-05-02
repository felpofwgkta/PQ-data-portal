# Poli Quant Data Portal

Portal de extracao estruturada de dados financeiros e operacionais de companhias listadas na B3 a partir dos Dados Abertos da CVM.

## MVP

O MVP cobre a ingestao raw auditavel de:

- DFP e ITR
- Escopos individual e consolidado
- Demonstracoes `BPA`, `BPP`, `DRE`, `DFC_MI`
- Cadastro documental CVM para versionamento, links e auditoria

Ficam fora da camada analitica inicial: `DRA`, `DMPL`, `DVA`, `DFC_MD` e `composicao_capital`. `parecer` e tratado como auxiliar adiado.

## Estrutura

```text
config/
  company_scope.csv
migrations/
  001_raw_schema.sql
scripts/
  discovery_manifest.py
  resolve_company_scope.py
  apply_migrations.py
  ingest_raw.py
```

`raw-data/` e `manifests/` nao sao versionados no GitHub. Os manifestos sao gerados localmente pelos scripts.

## Execucao

```powershell
pip install -r requirements.txt
python scripts\discovery_manifest.py
python scripts\resolve_company_scope.py
$env:DATABASE_URL="postgresql://postgres:postgres@localhost:5432/pq_data_portal"
python scripts\create_local_database.py
python scripts\apply_migrations.py
python scripts\ingest_raw.py --dry-run --max-files 4
python scripts\ingest_raw.py
```

Para retomar uma carga interrompida:

```powershell
python scripts\ingest_raw.py --resume
```

## Postgres local no Windows

O projeto usa Postgres local como banco de trabalho recomendado para desenvolvimento. Se Postgres ainda nao estiver instalado, abra um PowerShell como Administrador e execute:

```powershell
choco install postgresql --params '/Password:postgres /Port:5432' --params-global -y
```

Depois feche e reabra o terminal para garantir que `psql` e os binarios do Postgres estejam no `PATH`.

Para validar:

```powershell
$env:PGPASSWORD="postgres"
psql -U postgres -h localhost -p 5432 -c "\conninfo"
```

O Supabase continua sendo um destino remoto compativel com Postgres, mas nao e o banco principal de desenvolvimento local.

## Decisoes de modelagem

- `CD_CVM` e preservado como texto de 6 digitos em campos raw (`cd_cvm_raw`) e normalizado para inteiro (`cd_cvm`) em chaves internas.
- A ingestao raw mantem restatements e recalcula `is_latest_version`.
- A chave idempotente de linhas raw inclui `DT_INI_EXERC` e `DT_FIM_EXERC`, pois ITR DRE pode trazer valores acumulados e trimestrais para a mesma conta e periodo de referencia.
- Valores em `ESCALA_MOEDA = MIL` sao normalizados para unidades em coluna gerada no banco.

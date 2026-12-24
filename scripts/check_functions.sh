#!/usr/bin/env bash
# Runs azure/function_app.py in the real Azure Functions host against the SQL Server container, and
# checks that a timer function opens the service order it should.
set -euo pipefail
cd "$(dirname "$0")/../azure"

sql() { docker compose -f ../docker-compose.yml exec -T sqlserver /opt/mssql-tools18/bin/sqlcmd -C -S localhost -U sa -P Millwright-demo-1 -d millwright -h -1 -W -b -Q "SET NOCOUNT ON; $1"; }

python -m venv /tmp/functions && . /tmp/functions/bin/activate
pip install -q -r requirements.txt
npm install -g --silent azure-functions-core-tools@4 azurite
azurite --silent --location /tmp/azurite & # timers keep their locks in blob storage
trap 'kill $(jobs -p) 2>/dev/null || true' EXIT

export AzureWebJobsStorage='UseDevelopmentStorage=true' FUNCTIONS_WORKER_RUNTIME=python
export MILLWRIGHT_JOBS_SQLSERVER='Server=127.0.0.1;Database=millwright;Encrypt=yes;TrustServerCertificate=yes;Uid=millwright_app;Pwd=Millwright-app-1'
func start --port 7071 > /tmp/func.log 2>&1 &
for _ in $(seq 60); do curl -sf http://localhost:7071/admin/host/status > /dev/null && break; sleep 2; done

sql "UPDATE maint.Asset SET LastServicedOn = DATEADD(day, -ServiceEveryDays, SYSUTCDATETIME()) WHERE Tag = 'MOTR-01'"
curl -sf -X POST http://localhost:7071/admin/functions/preventive_orders -H 'Content-Type: application/json' -d '{}'
for _ in $(seq 30); do
  found=$(sql "SELECT COUNT(*) FROM maint.OrderView WHERE Asset = 'MOTR-01' AND Fault = 'service'" | tr -d '[:space:]')
  if [ "$found" = 1 ]; then echo "ok    the timer function opened the service order"; exit 0; fi
  sleep 1
done
tail -60 /tmp/func.log; echo "FAIL  no service order"; exit 1

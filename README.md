# remote-mcp

A remote MCP server (Python, FastMCP) that gives AI clients **read-only** access to an
allowlisted set of Supabase tables in the `erp` schema, over Streamable HTTP.

Tools: `list_tables`, `describe_table`, `query_table`.

> **Not production-ready.** The server has no authentication yet. Anyone with the URL can
> read every allowed table, and the Supabase secret key bypasses Row Level Security. Do not
> expose it publicly.

## Configuration

All settings are environment variables. Locally they come from `.env` (see `.env.example`);
on Cloud Run they are set on the service.

| Variable | Required | Kind | Description |
|---|---|---|---|
| `SUPABASE_PROJECT_REF` | yes | config | 20-letter project ref, as in `https://<ref>.supabase.co` |
| `SUPABASE_SECRET_KEY` | yes | **secret** | `sb_secret_...` key. Cloud Run reads it from Secret Manager |
| `ALLOWED_TABLES` | yes | config | Comma-separated table names. Empty means no access |
| `LOG_LEVEL` | no | config | `DEBUG`, `INFO` (default), `WARNING`, `ERROR` |
| `LOG_TIMEZONE` | no | config | IANA zone for log timestamps, e.g. `Asia/Manila`. Default `UTC` |
| `HOST` / `PORT` | no | config | Default `127.0.0.1:8000`. The container sets `0.0.0.0:8080` |

## Run locally

Needs Python 3.14+.

```bash
python3 -m venv .venv
source .venv/bin/activate
pip install -e .
cp .env.example .env      # then fill in the values
chmod 600 .env
remote-mcp                # serves http://127.0.0.1:8000/mcp
```

## Test a running server

```bash
U=http://127.0.0.1:8000/mcp     # or the Cloud Run URL + /mcp
H=(-H 'content-type: application/json' -H 'accept: application/json, text/event-stream')

curl -s $U "${H[@]}" -d '{"jsonrpc":"2.0","id":1,"method":"tools/list"}' | jq '.result.tools[].name'

curl -s $U "${H[@]}" -d '{"jsonrpc":"2.0","id":2,"method":"tools/call",
  "params":{"name":"query_table","arguments":{"table":"customers","columns":["custname"],"limit":3}}}' \
  | jq '.result.structuredContent'
```

Add it to Claude Code, then start a new conversation and check `/mcp`:

```bash
claude mcp add --transport http remote-mcp "$U"
```

`/healthz` answers locally, but **not on Cloud Run**: Cloud Run reserves URL paths ending
in `z` and returns its own 404 for them. Use the `tools/list` call above instead.

## Deploy to Cloud Run

Everything below uses `gcloud` and Docker. It is meant to be replaced by Terraform later.

Set these once per terminal. Every command below uses them.

```bash
PROJECT=<gcp-project>
REGION=us-central1
SERVICE=remote-mcp
REPO=$REGION-docker.pkg.dev/$PROJECT/remote-mcp
SA=remote-mcp-run@$PROJECT.iam.gserviceaccount.com
```

### 1. One-time setup

Run these once per project. Steps 1.3 and 1.4 read `.env` and never print the key.

**1.1 Enable the APIs**

```bash
gcloud services enable run.googleapis.com artifactregistry.googleapis.com \
  secretmanager.googleapis.com iam.googleapis.com --project $PROJECT
```

**1.2 Create the image registry (Artifact Registry) and let Docker push to it**

```bash
gcloud artifacts repositories create remote-mcp \
  --repository-format=docker --location=$REGION --project $PROJECT \
  --description="remote-mcp images"

gcloud auth configure-docker $REGION-docker.pkg.dev
```

**1.3 Store the Supabase key in Secret Manager**

```bash
grep '^SUPABASE_SECRET_KEY=' .env | cut -d= -f2- | tr -d '"\n' | \
  gcloud secrets create supabase-secret-key --replication-policy=automatic \
  --project $PROJECT --data-file=-
```

**1.4 Create the identity the service runs as, allowed to read only that secret**

```bash
gcloud iam service-accounts create remote-mcp-run \
  --display-name="remote-mcp Cloud Run" --project $PROJECT

gcloud secrets add-iam-policy-binding supabase-secret-key --project $PROJECT \
  --member=serviceAccount:$SA --role=roles/secretmanager.secretAccessor
```

If the binding fails with "service account does not exist", wait a few seconds and retry.

### 2. Build, push and deploy

Commit first: the image tag is the commit hash.

```bash
IMG=$REPO/remote-mcp:$(git rev-parse --short HEAD)

docker build --platform linux/amd64 -t $IMG .     # 1. build
docker push $IMG                                  # 2. push
```

**First deploy.** The plain config goes in a temporary file, not in git. Fill in your values:

```bash
CONFIG=$(mktemp)
cat > $CONFIG <<'EOF'
SUPABASE_PROJECT_REF: "<20-letter-ref>"
ALLOWED_TABLES: "customers,orders,ainvoices,cinvoices,tinvoices,logpart,tinvoices_latest,sync_log"
EOF

gcloud run deploy $SERVICE --image $IMG --region $REGION --project $PROJECT \
  --service-account $SA \
  --set-secrets SUPABASE_SECRET_KEY=supabase-secret-key:latest \
  --env-vars-file $CONFIG \
  --no-allow-unauthenticated --ingress all \
  --min-instances 0 --max-instances 1 --cpu 1 --memory 512Mi --port 8080

rm $CONFIG
```

The service starts **private**: every call gets `403` until you open it (see
[Turn it off and on](#turn-it-off-and-on)). The first deploy takes a minute or two.

**Later deploys.** Only the image changes, so the other settings are kept:

```bash
gcloud run deploy $SERVICE --image $IMG --region $REGION --project $PROJECT
```

**This step is always needed.** Cloud Run does not watch the registry: each revision is
pinned to the image it was deployed with, so pushing an image changes nothing until you
deploy it.

Get the endpoint for clients, and check what is running:

```bash
gcloud run services describe $SERVICE --region $REGION --project $PROJECT \
  --format='value(status.url,status.latestReadyRevisionName)'
# MCP endpoint = <that url>/mcp
```

Roll back by deploying an earlier tag (`gcloud artifacts docker tags list $REPO/remote-mcp`
lists them) or by moving traffic:

```bash
gcloud run services update-traffic $SERVICE --to-revisions=<REVISION>=100 \
  --region $REGION --project $PROJECT
```

### Change config without a new image

Each of these creates a new revision by itself. No build or push is needed.

```bash
# ALLOWED_TABLES contains commas, so use a different delimiter (^@^)
gcloud run services update $SERVICE --region $REGION --project $PROJECT \
  --update-env-vars '^@^ALLOWED_TABLES=customers,orders'

gcloud run services update $SERVICE --region $REGION --project $PROJECT \
  --update-env-vars LOG_TIMEZONE=Asia/Manila
```

### Rotate the Supabase key

```bash
grep '^SUPABASE_SECRET_KEY=' .env | cut -d= -f2- | tr -d '"\n' | \
  gcloud secrets versions add supabase-secret-key --project $PROJECT --data-file=-

# Instances read the secret when they start: force a new revision so they restart.
gcloud run services update $SERVICE --region $REGION --project $PROJECT \
  --update-labels rotated=$(date +%s)
```

## Turn it off and on

The service scales to zero when idle, so it costs nothing while unused. Its URL is
reachable only by hostname, not by scanning an IP, but anyone who has the URL can wake it
while it is open.

```bash
# on: anyone with the URL can call it (the server has no authentication yet)
gcloud run services add-iam-policy-binding $SERVICE --region $REGION --project $PROJECT \
  --member=allUsers --role=roles/run.invoker

# off: calls get 403 at Google's front end, no instance starts, nothing is deleted
gcloud run services remove-iam-policy-binding $SERVICE --region $REGION --project $PROJECT \
  --member=allUsers --role=roles/run.invoker

# delete the service only (registry, images, secret and service account stay)
gcloud run services delete $SERVICE --region $REGION --project $PROJECT
```

### Remove everything

Deletes the service, all images, the secret and its key, and the service account. To use
the server again you have to start from step 1.

```bash
gcloud run services delete $SERVICE --region $REGION --project $PROJECT
gcloud artifacts repositories delete remote-mcp --location $REGION --project $PROJECT
gcloud secrets delete supabase-secret-key --project $PROJECT
gcloud iam service-accounts delete $SA --project $PROJECT
```

## Logs

Every tool call, Supabase request and HTTP request leaves one line with an ISO 8601
timestamp and UTC offset. Argument values and query strings are not logged.

```bash
gcloud run services logs read remote-mcp --region us-central1 --project <gcp-project> --limit 50
```

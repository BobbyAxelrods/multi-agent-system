#!/usr/bin/env bash
# ─────────────────────────────────────────────────────────────────────────────
# deploy.sh — One-shot Azure resource creation + function deployment
#
# Run once to:
#   1. Create Azure resource group, storage account, queue, and Function App
#   2. Deploy the function code
#   3. Set all app settings
#
# Prerequisites:
#   - Azure CLI (az) installed and logged in: az login
#   - Azure Functions Core Tools: npm install -g azure-functions-core-tools@4
#   - Fill in all REQUIRED values below before running
# ─────────────────────────────────────────────────────────────────────────────

set -e

# ── REQUIRED — fill these in ──────────────────────────────────────────────────
RESOURCE_GROUP="rg-pdf-enrichment"
LOCATION="southeastasia"
STORAGE_ACCOUNT="stpdfenrichment$(date +%s | tail -c 5)"   # must be globally unique
FUNCTION_APP_NAME="func-pdf-enrichment-$(date +%s | tail -c 5)"
QUEUE_NAME="pdf-enrichment-jobs"

TELEGRAM_BOT_TOKEN="${TELEGRAM_BOT_TOKEN:?Set TELEGRAM_BOT_TOKEN}"
TELEGRAM_WEBHOOK_SECRET="${TELEGRAM_WEBHOOK_SECRET:?Set TELEGRAM_WEBHOOK_SECRET}"

AZURE_OPENAI_ENDPOINT="${AZURE_OPENAI_ENDPOINT:?Set AZURE_OPENAI_ENDPOINT}"
AZURE_OPENAI_API_KEY="${AZURE_OPENAI_API_KEY:?Set AZURE_OPENAI_API_KEY}"
AZURE_OPENAI_API_VERSION="${AZURE_OPENAI_API_VERSION:-2024-02-01}"
AZURE_OPENAI_DEPLOYMENT="${AZURE_OPENAI_DEPLOYMENT:-gpt-4o}"

GOOGLE_CLOUD_PROJECT="${GOOGLE_CLOUD_PROJECT:?Set GOOGLE_CLOUD_PROJECT}"
GCS_BUCKET="${GCS_BUCKET:?Set GCS_BUCKET}"
GCS_OUTPUT_PREFIX="${GCS_OUTPUT_PREFIX:-enriched}"
GCP_SA_KEY_FILE="${GCP_SA_KEY_FILE:?Set GCP_SA_KEY_FILE (path to service account JSON)}"
# ─────────────────────────────────────────────────────────────────────────────

echo "=== Step 1: Create resource group ==="
az group create --name "$RESOURCE_GROUP" --location "$LOCATION"

echo "=== Step 2: Create storage account ==="
az storage account create \
  --name "$STORAGE_ACCOUNT" \
  --resource-group "$RESOURCE_GROUP" \
  --sku Standard_LRS \
  --location "$LOCATION"

STORAGE_CONN=$(az storage account show-connection-string \
  --name "$STORAGE_ACCOUNT" \
  --resource-group "$RESOURCE_GROUP" \
  --query connectionString -o tsv)

echo "=== Step 3: Create storage queue ==="
az storage queue create \
  --name "$QUEUE_NAME" \
  --connection-string "$STORAGE_CONN"

echo "=== Step 4: Create Function App (Consumption plan) ==="
az functionapp create \
  --resource-group "$RESOURCE_GROUP" \
  --name "$FUNCTION_APP_NAME" \
  --storage-account "$STORAGE_ACCOUNT" \
  --runtime python \
  --runtime-version 3.11 \
  --functions-version 4 \
  --os-type linux \
  --consumption-plan-location "$LOCATION"

echo "=== Step 5: Set app settings ==="
GCP_SA_JSON=$(cat "$GCP_SA_KEY_FILE")

az functionapp config appsettings set \
  --name "$FUNCTION_APP_NAME" \
  --resource-group "$RESOURCE_GROUP" \
  --settings \
    "TELEGRAM_BOT_TOKEN=${TELEGRAM_BOT_TOKEN}" \
    "TELEGRAM_WEBHOOK_SECRET=${TELEGRAM_WEBHOOK_SECRET}" \
    "AZURE_STORAGE_CONNECTION_STRING=${STORAGE_CONN}" \
    "AZURE_OPENAI_ENDPOINT=${AZURE_OPENAI_ENDPOINT}" \
    "AZURE_OPENAI_API_KEY=${AZURE_OPENAI_API_KEY}" \
    "AZURE_OPENAI_API_VERSION=${AZURE_OPENAI_API_VERSION}" \
    "AZURE_OPENAI_DEPLOYMENT=${AZURE_OPENAI_DEPLOYMENT}" \
    "GOOGLE_CLOUD_PROJECT=${GOOGLE_CLOUD_PROJECT}" \
    "GOOGLE_APPLICATION_CREDENTIALS_JSON=${GCP_SA_JSON}" \
    "GCS_ENRICHMENT_OUTPUT_BUCKET=${GCS_BUCKET}" \
    "GCS_OUTPUT_PREFIX=${GCS_OUTPUT_PREFIX}" \
    "PDF_MAX_SIZE_BYTES=20971520" \
    "PDF_MAX_PAGES=50" \
    "PDF_PAGE_DPI=150"

echo "=== Step 6: Deploy function code ==="
func azure functionapp publish "$FUNCTION_APP_NAME" --python

echo ""
echo "=== Deployment complete! ==="
echo "Function App: $FUNCTION_APP_NAME"
echo ""
echo "Next: Register Telegram webhook"
echo "  FUNCTION_URL=https://${FUNCTION_APP_NAME}.azurewebsites.net/api/telegram_webhook"
echo "  BOT_TOKEN=${TELEGRAM_BOT_TOKEN}"
echo "  WEBHOOK_SECRET=${TELEGRAM_WEBHOOK_SECRET}"
echo "  FUNCTION_URL=\$FUNCTION_URL BOT_TOKEN=\$BOT_TOKEN WEBHOOK_SECRET=\$WEBHOOK_SECRET ./register_webhook.sh"

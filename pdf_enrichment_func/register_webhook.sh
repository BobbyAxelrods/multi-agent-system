#!/usr/bin/env bash
# ─────────────────────────────────────────────────────────────────────────────
# register_webhook.sh
#
# Run this ONCE after deploying the Azure Function to register your
# Telegram bot webhook URL.
#
# Usage:
#   chmod +x register_webhook.sh
#   ./register_webhook.sh
#
# Required env vars (set these before running, or fill in below):
#   BOT_TOKEN       - your Telegram bot token from @BotFather
#   WEBHOOK_SECRET  - a random 32+ char string (same as TELEGRAM_WEBHOOK_SECRET in Azure)
#   FUNCTION_URL    - your Azure Function webhook URL
# ─────────────────────────────────────────────────────────────────────────────

set -e

BOT_TOKEN="${BOT_TOKEN:?Set BOT_TOKEN env var}"
WEBHOOK_SECRET="${WEBHOOK_SECRET:?Set WEBHOOK_SECRET env var}"
FUNCTION_URL="${FUNCTION_URL:?Set FUNCTION_URL env var}"

echo "Registering Telegram webhook..."
echo "  URL:    $FUNCTION_URL"
echo "  Secret: ${WEBHOOK_SECRET:0:4}****"

RESPONSE=$(curl -s -X POST \
  "https://api.telegram.org/bot${BOT_TOKEN}/setWebhook" \
  -H "Content-Type: application/json" \
  -d "{
    \"url\": \"${FUNCTION_URL}\",
    \"allowed_updates\": [\"message\"],
    \"secret_token\": \"${WEBHOOK_SECRET}\",
    \"drop_pending_updates\": true
  }")

echo "Response: $RESPONSE"

# Verify
echo ""
echo "Verifying webhook info..."
curl -s "https://api.telegram.org/bot${BOT_TOKEN}/getWebhookInfo" | python3 -m json.tool

#!/usr/bin/env bash
set -euo pipefail

cd "$(dirname "$0")/.."
TF="terraform -chdir=infra"
DLQ=$($TF output -raw dlq_url)
QUEUE=$($TF output -raw queue_url)

case "${1:-peek}" in
  peek)
    aws sqs receive-message --queue-url "$DLQ" --max-number-of-messages 10 --visibility-timeout 30 \
      --attribute-names ApproximateReceiveCount SentTimestamp --message-attribute-names All \
      --query 'Messages[].{id:MessageId, receives:Attributes.ApproximateReceiveCount, body:Body}' --output json
    ;;
  count)
    for q in "$QUEUE" "$DLQ"; do
      printf '%s: ' "${q##*/}"
      aws sqs get-queue-attributes --queue-url "$q" \
        --attribute-names ApproximateNumberOfMessages ApproximateNumberOfMessagesNotVisible \
        --query 'Attributes' --output text
    done
    ;;
  redrive)
    arn=$(aws sqs get-queue-attributes --queue-url "$DLQ" --attribute-names QueueArn --query Attributes.QueueArn --output text)
    aws sqs start-message-move-task --source-arn "$arn"
    ;;
  purge)
    aws sqs purge-queue --queue-url "$DLQ"
    ;;
  *)
    echo "usage: $0 peek|count|redrive|purge" >&2
    exit 2
    ;;
esac

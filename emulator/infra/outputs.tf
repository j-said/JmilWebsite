output "api_url" {
  description = "Stage URL: POST /telemetry, POST /uploads, GET /sensors, GET /sensors/{id}/history"
  value       = aws_api_gateway_stage.v1.invoke_url
}

output "ingest_url" {
  value = "${aws_api_gateway_stage.v1.invoke_url}/telemetry"
}

output "api_key" {
  description = "x-api-key for POST routes: terraform output -raw api_key"
  value       = aws_api_gateway_api_key.emulator.value
  sensitive   = true
}

output "mqtt_endpoint" {
  value = data.aws_iot_endpoint.data.endpoint_address
}

output "mqtt_topic_root" {
  value = var.mqtt_topic_root
}

output "drone_certificates" {
  description = "Per-drone certificate and private key (written to drone/certs by scripts/emulator-env.sh)"
  value = {
    for d in var.drones : d => {
      certificate_pem = aws_iot_certificate.drone[d].certificate_pem
      private_key     = aws_iot_certificate.drone[d].private_key
    }
  }
  sensitive = true
}

output "queue_url" {
  value = aws_sqs_queue.telemetry.id
}

output "dlq_url" {
  value = aws_sqs_queue.telemetry_dlq.id
}

output "db_cluster_arn" {
  value = aws_rds_cluster.main.arn
}

output "db_secret_arn" {
  value = local.db_secret_arn
}

output "raw_table" {
  value = aws_dynamodb_table.raw.name
}

output "media_bucket" {
  value = aws_s3_bucket.media.bucket
}

output "processor_log_group" {
  value = aws_cloudwatch_log_group.fn["processor"].name
}

output "migration_result" {
  value = jsondecode(aws_lambda_invocation.migrate.result)
}

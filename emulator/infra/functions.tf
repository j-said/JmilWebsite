data "archive_file" "functions" {
  type        = "zip"
  source_dir  = "${path.module}/../functions"
  output_path = "${path.module}/.build/functions.zip"
  excludes    = ["tests", "tests/**", "**/__pycache__/**", "__pycache__", ".pytest_cache/**", "requirements-dev.txt"]
}

locals {
  runtime = "python3.13"

  functions = {
    processor = { handler = "processor.handler", timeout = 30, memory = 256, access = ["db", "queue", "raw_write", "media_head"], description = "SQS -> validate, process, store telemetry" }
    history   = { handler = "history.handler", timeout = 25, memory = 256, access = ["db", "raw_read", "media_read", "api"], description = "GET /sensors, GET /sensors/{id}/history" }
    uploads   = { handler = "uploads.handler", timeout = 5, memory = 128, access = ["media_write", "api"], description = "POST /uploads: presigned S3 POST for camera snapshots" }
    migrate   = { handler = "migrate.handler", timeout = 120, memory = 128, access = ["db"], description = "Applies schema.sql (invoked by Terraform)" }
  }

  raw_env   = { RAW_TABLE = aws_dynamodb_table.raw.name, RAW_TTL_DAYS = tostring(var.raw_ttl_days) }
  media_env = { MEDIA_BUCKET = aws_s3_bucket.media.bucket }

  access = {
    db = {
      env = { DB_CLUSTER_ARN = aws_rds_cluster.main.arn, DB_SECRET_ARN = local.db_secret_arn, DB_NAME = aws_rds_cluster.main.database_name }
      statements = [
        { actions = ["rds-data:ExecuteStatement", "rds-data:BatchExecuteStatement"], resources = [aws_rds_cluster.main.arn] },
        { actions = ["secretsmanager:GetSecretValue"], resources = [local.db_secret_arn] },
      ]
    }
    queue = {
      env        = {}
      statements = [{ actions = ["sqs:ReceiveMessage", "sqs:DeleteMessage", "sqs:GetQueueAttributes", "sqs:ChangeMessageVisibility"], resources = [aws_sqs_queue.telemetry.arn] }]
    }
    raw_write = {
      env        = local.raw_env
      statements = [{ actions = ["dynamodb:BatchWriteItem", "dynamodb:PutItem"], resources = [aws_dynamodb_table.raw.arn] }]
    }
    raw_read = {
      env        = local.raw_env
      statements = [{ actions = ["dynamodb:Query"], resources = [aws_dynamodb_table.raw.arn] }]
    }
    media_head = {
      env = local.media_env
      statements = [
        { actions = ["s3:GetObject"], resources = ["${aws_s3_bucket.media.arn}/camera/*"] },
        { actions = ["s3:ListBucket"], resources = [aws_s3_bucket.media.arn] }, # HeadObject returns 404 instead of 403 for a missing key
      ]
    }
    media_read = {
      env        = local.media_env
      statements = [{ actions = ["s3:GetObject"], resources = ["${aws_s3_bucket.media.arn}/camera/*"] }]
    }
    media_write = {
      env        = local.media_env
      statements = [{ actions = ["s3:PutObject"], resources = ["${aws_s3_bucket.media.arn}/camera/*"] }]
    }
    api = {
      env        = { CORS_ORIGIN = var.cors_origin }
      statements = []
    }
  }
}

data "aws_iam_policy_document" "lambda_assume" {
  statement {
    actions = ["sts:AssumeRole"]
    principals {
      type        = "Service"
      identifiers = ["lambda.amazonaws.com"]
    }
  }
}

resource "aws_iam_role" "fn" {
  for_each           = local.functions
  name               = "${var.project}-${each.key}"
  assume_role_policy = data.aws_iam_policy_document.lambda_assume.json
}

resource "aws_cloudwatch_log_group" "fn" {
  for_each          = local.functions
  name              = "/aws/lambda/${var.project}-${each.key}"
  retention_in_days = var.log_retention_days
}

data "aws_iam_policy_document" "fn" {
  for_each = local.functions

  statement {
    actions   = ["logs:CreateLogStream", "logs:PutLogEvents"]
    resources = ["${aws_cloudwatch_log_group.fn[each.key].arn}:*"]
  }

  dynamic "statement" {
    for_each = flatten([for a in each.value.access : local.access[a].statements])
    content {
      actions   = statement.value.actions
      resources = statement.value.resources
    }
  }
}

resource "aws_iam_role_policy" "fn" {
  for_each = local.functions
  name     = "${var.project}-${each.key}"
  role     = aws_iam_role.fn[each.key].id
  policy   = data.aws_iam_policy_document.fn[each.key].json
}

resource "aws_lambda_function" "fn" {
  for_each = local.functions

  function_name    = "${var.project}-${each.key}"
  description      = each.value.description
  role             = aws_iam_role.fn[each.key].arn
  runtime          = local.runtime
  architectures    = ["arm64"]
  handler          = each.value.handler
  timeout          = each.value.timeout
  memory_size      = each.value.memory
  filename         = data.archive_file.functions.output_path
  source_code_hash = data.archive_file.functions.output_base64sha256

  logging_config {
    log_format            = "JSON"
    log_group             = aws_cloudwatch_log_group.fn[each.key].name
    application_log_level = "INFO"
    system_log_level      = "WARN"
  }

  environment {
    variables = merge([for a in each.value.access : local.access[a].env]...)
  }

  depends_on = [aws_iam_role_policy.fn]
}

locals {
  processor = aws_lambda_function.fn["processor"]
  history   = aws_lambda_function.fn["history"]
  uploads   = aws_lambda_function.fn["uploads"]
  migrate   = aws_lambda_function.fn["migrate"]
}

resource "aws_lambda_event_source_mapping" "processor" {
  event_source_arn                   = aws_sqs_queue.telemetry.arn
  function_name                      = local.processor.arn
  batch_size                         = var.batch_size
  maximum_batching_window_in_seconds = var.batch_window_seconds
  function_response_types            = ["ReportBatchItemFailures"]

  scaling_config {
    maximum_concurrency = var.processor_max_concurrency
  }
}

resource "aws_lambda_invocation" "migrate" {
  function_name = local.migrate.function_name
  input         = jsonencode({ schema_sha256 = filesha256("${path.module}/../functions/schema.sql") })

  depends_on = [aws_rds_cluster_instance.main, aws_iam_role_policy.fn]
}

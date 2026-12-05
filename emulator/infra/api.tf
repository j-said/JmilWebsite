resource "aws_api_gateway_rest_api" "main" {
  name        = "${var.project}-api"
  description = "Drone telemetry ingest and history"

  endpoint_configuration {
    types = ["REGIONAL"]
  }
}

resource "aws_api_gateway_request_validator" "body" {
  rest_api_id           = aws_api_gateway_rest_api.main.id
  name                  = "body"
  validate_request_body = true
}

resource "aws_api_gateway_model" "telemetry" {
  rest_api_id  = aws_api_gateway_rest_api.main.id
  name         = "Telemetry"
  content_type = "application/json"
  schema       = file("${path.module}/schemas/telemetry.json")
}

resource "aws_api_gateway_resource" "telemetry" {
  rest_api_id = aws_api_gateway_rest_api.main.id
  parent_id   = aws_api_gateway_rest_api.main.root_resource_id
  path_part   = "telemetry"
}

resource "aws_api_gateway_method" "telemetry_post" {
  rest_api_id          = aws_api_gateway_rest_api.main.id
  resource_id          = aws_api_gateway_resource.telemetry.id
  http_method          = "POST"
  authorization        = "NONE"
  api_key_required     = true
  request_validator_id = aws_api_gateway_request_validator.body.id
  request_models       = { "application/json" = aws_api_gateway_model.telemetry.name }
}

data "aws_iam_policy_document" "apigw_assume" {
  statement {
    actions = ["sts:AssumeRole"]
    principals {
      type        = "Service"
      identifiers = ["apigateway.amazonaws.com"]
    }
  }
}

resource "aws_iam_role" "apigw_sqs" {
  name               = "${var.project}-apigw-sqs"
  assume_role_policy = data.aws_iam_policy_document.apigw_assume.json
}

resource "aws_iam_role_policy" "apigw_sqs" {
  name = "send-telemetry"
  role = aws_iam_role.apigw_sqs.id
  policy = jsonencode({
    Version   = "2012-10-17"
    Statement = [{ Effect = "Allow", Action = "sqs:SendMessage", Resource = aws_sqs_queue.telemetry.arn }]
  })
}

resource "aws_api_gateway_integration" "telemetry_sqs" {
  rest_api_id             = aws_api_gateway_rest_api.main.id
  resource_id             = aws_api_gateway_resource.telemetry.id
  http_method             = aws_api_gateway_method.telemetry_post.http_method
  type                    = "AWS"
  integration_http_method = "POST"
  uri                     = "arn:${data.aws_partition.current.partition}:apigateway:${var.region}:sqs:path/${data.aws_caller_identity.current.account_id}/${aws_sqs_queue.telemetry.name}"
  credentials             = aws_iam_role.apigw_sqs.arn
  passthrough_behavior    = "NEVER"

  request_parameters = {
    "integration.request.header.Content-Type" = "'application/x-www-form-urlencoded'"
  }

  request_templates = {
    "application/json" = join("&", [
      "Action=SendMessage",
      "MessageBody=$util.urlEncode($input.body)",
      "MessageAttribute.1.Name=transport",
      "MessageAttribute.1.Value.DataType=String",
      "MessageAttribute.1.Value.StringValue=http",
      "MessageAttribute.2.Name=sensor_type",
      "MessageAttribute.2.Value.DataType=String",
      "MessageAttribute.2.Value.StringValue=$util.urlEncode($input.path('$.sensor_type'))",
    ])
  }
}

resource "aws_api_gateway_method_response" "telemetry_202" {
  rest_api_id     = aws_api_gateway_rest_api.main.id
  resource_id     = aws_api_gateway_resource.telemetry.id
  http_method     = aws_api_gateway_method.telemetry_post.http_method
  status_code     = "202"
  response_models = { "application/json" = "Empty" }
}

resource "aws_api_gateway_method_response" "telemetry_502" {
  rest_api_id     = aws_api_gateway_rest_api.main.id
  resource_id     = aws_api_gateway_resource.telemetry.id
  http_method     = aws_api_gateway_method.telemetry_post.http_method
  status_code     = "502"
  response_models = { "application/json" = "Error" }
}

resource "aws_api_gateway_integration_response" "telemetry_202" {
  rest_api_id = aws_api_gateway_rest_api.main.id
  resource_id = aws_api_gateway_resource.telemetry.id
  http_method = aws_api_gateway_method.telemetry_post.http_method
  status_code = aws_api_gateway_method_response.telemetry_202.status_code

  response_templates = {
    "application/json" = <<-EOT
      #set($result = $input.path('$.SendMessageResponse.SendMessageResult'))
      {"message_id": "$result.MessageId", "status": "queued"}
    EOT
  }

  depends_on = [aws_api_gateway_integration.telemetry_sqs]
}

resource "aws_api_gateway_integration_response" "telemetry_502" {
  rest_api_id       = aws_api_gateway_rest_api.main.id
  resource_id       = aws_api_gateway_resource.telemetry.id
  http_method       = aws_api_gateway_method.telemetry_post.http_method
  status_code       = aws_api_gateway_method_response.telemetry_502.status_code
  selection_pattern = "[45]\\d\\d"

  response_templates = {
    "application/json" = "{\"error\": \"queue_unavailable\", \"detail\": \"the message was not queued, retry later\"}"
  }

  depends_on = [aws_api_gateway_integration.telemetry_sqs]
}

resource "aws_api_gateway_resource" "uploads" {
  rest_api_id = aws_api_gateway_rest_api.main.id
  parent_id   = aws_api_gateway_rest_api.main.root_resource_id
  path_part   = "uploads"
}

resource "aws_api_gateway_method" "uploads_post" {
  rest_api_id      = aws_api_gateway_rest_api.main.id
  resource_id      = aws_api_gateway_resource.uploads.id
  http_method      = "POST"
  authorization    = "NONE"
  api_key_required = true
}

resource "aws_api_gateway_integration" "uploads" {
  rest_api_id             = aws_api_gateway_rest_api.main.id
  resource_id             = aws_api_gateway_resource.uploads.id
  http_method             = aws_api_gateway_method.uploads_post.http_method
  type                    = "AWS_PROXY"
  integration_http_method = "POST"
  uri                     = local.uploads.invoke_arn
}

resource "aws_api_gateway_resource" "sensors" {
  rest_api_id = aws_api_gateway_rest_api.main.id
  parent_id   = aws_api_gateway_rest_api.main.root_resource_id
  path_part   = "sensors"
}

resource "aws_api_gateway_resource" "sensor" {
  rest_api_id = aws_api_gateway_rest_api.main.id
  parent_id   = aws_api_gateway_resource.sensors.id
  path_part   = "{sensor_id}"
}

resource "aws_api_gateway_resource" "history" {
  rest_api_id = aws_api_gateway_rest_api.main.id
  parent_id   = aws_api_gateway_resource.sensor.id
  path_part   = "history"
}

locals {
  read_routes = {
    sensors = { resource_id = aws_api_gateway_resource.sensors.id, params = {} }
    history = {
      resource_id = aws_api_gateway_resource.history.id
      params = {
        "method.request.path.sensor_id"     = true
        "method.request.querystring.from"   = false
        "method.request.querystring.to"     = false
        "method.request.querystring.limit"  = false
        "method.request.querystring.source" = false
      }
    }
  }
}

resource "aws_api_gateway_method" "read" {
  for_each           = local.read_routes
  rest_api_id        = aws_api_gateway_rest_api.main.id
  resource_id        = each.value.resource_id
  http_method        = "GET"
  authorization      = "NONE"
  request_parameters = each.value.params
}

resource "aws_api_gateway_integration" "read" {
  for_each                = local.read_routes
  rest_api_id             = aws_api_gateway_rest_api.main.id
  resource_id             = each.value.resource_id
  http_method             = aws_api_gateway_method.read[each.key].http_method
  type                    = "AWS_PROXY"
  integration_http_method = "POST"
  uri                     = local.history.invoke_arn
}

resource "aws_lambda_permission" "apigw" {
  for_each      = { history = local.history.function_name, uploads = local.uploads.function_name }
  statement_id  = "AllowApiGateway"
  action        = "lambda:InvokeFunction"
  function_name = each.value
  principal     = "apigateway.amazonaws.com"
  source_arn    = "${aws_api_gateway_rest_api.main.execution_arn}/*/*"
}

resource "aws_api_gateway_gateway_response" "bad_body" {
  rest_api_id   = aws_api_gateway_rest_api.main.id
  response_type = "BAD_REQUEST_BODY"
  status_code   = "400"
  response_templates = {
    "application/json" = "validation_failed: $context.error.validationErrorString"
  }
  response_parameters = {
    "gatewayresponse.header.Content-Type" = "'text/plain; charset=utf-8'"
  }
}

resource "aws_api_gateway_gateway_response" "forbidden" {
  for_each      = toset(["INVALID_API_KEY", "MISSING_AUTHENTICATION_TOKEN"])
  rest_api_id   = aws_api_gateway_rest_api.main.id
  response_type = each.value
  status_code   = "403"
  response_templates = {
    "application/json" = "{\"error\": \"forbidden\", \"detail\": $context.error.messageString}"
  }
}

resource "aws_api_gateway_gateway_response" "throttled" {
  for_each      = toset(["THROTTLED", "QUOTA_EXCEEDED"])
  rest_api_id   = aws_api_gateway_rest_api.main.id
  response_type = each.value
  status_code   = "429"
  response_templates = {
    "application/json" = "{\"error\": \"too_many_requests\", \"detail\": $context.error.messageString}"
  }
  response_parameters = {
    "gatewayresponse.header.Retry-After" = "'1'"
  }
}

resource "aws_api_gateway_deployment" "main" {
  rest_api_id = aws_api_gateway_rest_api.main.id

  triggers = {
    redeploy = sha1(jsonencode([
      aws_api_gateway_model.telemetry.schema,
      aws_api_gateway_method.telemetry_post,
      aws_api_gateway_integration.telemetry_sqs,
      aws_api_gateway_integration_response.telemetry_202,
      aws_api_gateway_integration_response.telemetry_502,
      aws_api_gateway_method.uploads_post,
      aws_api_gateway_integration.uploads,
      aws_api_gateway_method.read,
      aws_api_gateway_integration.read,
      aws_api_gateway_gateway_response.bad_body,
      aws_api_gateway_gateway_response.forbidden,
      aws_api_gateway_gateway_response.throttled,
    ]))
  }

  lifecycle {
    create_before_destroy = true
  }
}

resource "aws_api_gateway_stage" "v1" {
  rest_api_id   = aws_api_gateway_rest_api.main.id
  deployment_id = aws_api_gateway_deployment.main.id
  stage_name    = "v1"
}

resource "aws_api_gateway_method_settings" "all" {
  rest_api_id = aws_api_gateway_rest_api.main.id
  stage_name  = aws_api_gateway_stage.v1.stage_name
  method_path = "*/*"

  settings {
    metrics_enabled        = true
    throttling_rate_limit  = 1000
    throttling_burst_limit = 2000
  }
}

resource "aws_api_gateway_method_settings" "reads" {
  for_each    = toset(["sensors/GET", "sensors/{sensor_id}/history/GET"])
  rest_api_id = aws_api_gateway_rest_api.main.id
  stage_name  = aws_api_gateway_stage.v1.stage_name
  method_path = each.value

  settings {
    metrics_enabled        = true
    throttling_rate_limit  = 20
    throttling_burst_limit = 40
  }
}

resource "random_password" "api_key" {
  length  = 40
  special = false
}

resource "aws_api_gateway_api_key" "emulator" {
  name  = "${var.project}-emulator"
  value = random_password.api_key.result
}

resource "aws_api_gateway_usage_plan" "emulator" {
  name = "${var.project}-emulator"

  api_stages {
    api_id = aws_api_gateway_rest_api.main.id
    stage  = aws_api_gateway_stage.v1.stage_name
  }

  throttle_settings {
    rate_limit  = var.api_rate_limit
    burst_limit = var.api_rate_limit * 2
  }

  quota_settings {
    limit  = var.api_daily_quota
    period = "DAY"
  }
}

resource "aws_api_gateway_usage_plan_key" "emulator" {
  key_id        = aws_api_gateway_api_key.emulator.id
  key_type      = "API_KEY"
  usage_plan_id = aws_api_gateway_usage_plan.emulator.id
}

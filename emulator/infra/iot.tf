data "aws_iot_endpoint" "data" {
  endpoint_type = "iot:Data-ATS"
}

resource "aws_iot_thing" "drone" {
  for_each = toset(var.drones)
  name     = each.key
  attributes = {
    role = "telemetry-only"
  }
}

resource "aws_iot_certificate" "drone" {
  for_each = toset(var.drones)
  active   = true
}

resource "aws_iot_thing_principal_attachment" "drone" {
  for_each  = toset(var.drones)
  thing     = aws_iot_thing.drone[each.key].name
  principal = aws_iot_certificate.drone[each.key].arn
}

locals {
  iot_arn_prefix = "arn:${data.aws_partition.current.partition}:iot:${var.region}:${data.aws_caller_identity.current.account_id}"
}

resource "aws_iot_policy" "drone" {
  name = "${var.project}-drone-telemetry"
  policy = jsonencode({
    Version = "2012-10-17"
    Statement = [
      {
        Effect    = "Allow"
        Action    = "iot:Connect"
        Resource  = "${local.iot_arn_prefix}:client/$${iot:Connection.Thing.ThingName}"
        Condition = { Bool = { "iot:Connection.Thing.IsAttached" = "true" } }
      },
      {
        Effect   = "Allow"
        Action   = "iot:Publish"
        Resource = "${local.iot_arn_prefix}:topic/${var.mqtt_topic_root}/$${iot:Connection.Thing.ThingName}/telemetry"
      },
    ]
  })
}

resource "aws_iot_policy_attachment" "drone" {
  for_each = toset(var.drones)
  policy   = aws_iot_policy.drone.name
  target   = aws_iot_certificate.drone[each.key].arn
}

data "aws_iam_policy_document" "iot_assume" {
  statement {
    actions = ["sts:AssumeRole"]
    principals {
      type        = "Service"
      identifiers = ["iot.amazonaws.com"]
    }
  }
}

resource "aws_iam_role" "iot_rule" {
  name               = "${var.project}-iot-rule"
  assume_role_policy = data.aws_iam_policy_document.iot_assume.json
}

resource "aws_cloudwatch_log_group" "iot_errors" {
  name              = "/aws/iot/${var.project}-rule-errors"
  retention_in_days = var.log_retention_days
}

resource "aws_iam_role_policy" "iot_rule" {
  name = "forward-telemetry"
  role = aws_iam_role.iot_rule.id
  policy = jsonencode({
    Version = "2012-10-17"
    Statement = [
      { Effect = "Allow", Action = "sqs:SendMessage", Resource = aws_sqs_queue.telemetry.arn },
      { Effect = "Allow", Action = ["logs:CreateLogStream", "logs:PutLogEvents"], Resource = "${aws_cloudwatch_log_group.iot_errors.arn}:*" },
    ]
  })
}

resource "aws_iot_topic_rule" "telemetry" {
  name        = "${replace(var.project, "-", "_")}_telemetry"
  description = "Drone telemetry (MQTT) -> SQS"
  enabled     = true
  sql_version = "2016-03-23"
  sql         = "SELECT *, topic(3) AS mqtt_client, 'mqtt' AS transport FROM '${var.mqtt_topic_root}/+/telemetry'"

  sqs {
    queue_url  = aws_sqs_queue.telemetry.id
    role_arn   = aws_iam_role.iot_rule.arn
    use_base64 = false
  }

  error_action {
    cloudwatch_logs {
      log_group_name = aws_cloudwatch_log_group.iot_errors.name
      role_arn       = aws_iam_role.iot_rule.arn
    }
  }

  depends_on = [aws_iam_role_policy.iot_rule]
}

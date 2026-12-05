variable "project" {
  description = "Name prefix for every resource"
  type        = string
  default     = "jmil-iot"
}

variable "region" {
  type    = string
  default = "eu-central-1"
}

variable "drones" {
  description = "Drone ids: one IoT thing and certificate each (MQTT client id = thing name)"
  type        = list(string)
  default     = ["uav-01", "uav-02", "uav-03"]
}

variable "mqtt_topic_root" {
  description = "Drones publish to <root>/<drone id>/telemetry"
  type        = string
  default     = "jmil/drones"
}

variable "aurora_engine_version" {
  description = "Aurora PostgreSQL version (Data API + scale to 0 ACU need 16.3+ / 17.x)"
  type        = string
  default     = "17.9"
}

variable "aurora_max_acu" {
  type    = number
  default = 2
}

variable "aurora_auto_pause_seconds" {
  description = "Idle time before the cluster pauses at 0 ACU (no compute cost while paused)"
  type        = number
  default     = 900
}

variable "batch_size" {
  description = "Messages per processor invocation"
  type        = number
  default     = 50
}

variable "batch_window_seconds" {
  description = "How long the event source waits to fill a batch"
  type        = number
  default     = 2
}

variable "processor_max_concurrency" {
  description = "Upper bound on parallel processor invocations (protects the database)"
  type        = number
  default     = 4
}

variable "max_receive_count" {
  description = "Delivery attempts before a message moves to the DLQ"
  type        = number
  default     = 3
}

variable "raw_ttl_days" {
  description = "DynamoDB raw items expire after this many days"
  type        = number
  default     = 7
}

variable "media_expiration_days" {
  description = "Camera snapshots are deleted after this many days"
  type        = number
  default     = 7
}

variable "cors_origin" {
  description = "Access-Control-Allow-Origin for the read API (the Missions screen)"
  type        = string
  default     = "*"
}

variable "api_rate_limit" {
  description = "Steady-state requests per second for the API key"
  type        = number
  default     = 500
}

variable "api_daily_quota" {
  description = "Requests per day for the API key: keeps a runaway emulator inside the free tier"
  type        = number
  default     = 400000
}

variable "alert_email" {
  description = "Email for DLQ alerts; empty = no subscription"
  type        = string
  default     = ""
}

variable "log_retention_days" {
  type    = number
  default = 7
}

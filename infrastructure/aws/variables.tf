variable "name" {
  description = "Prefixo dos recursos."
  type        = string
  default     = "flowguard"
}

variable "region" {
  type    = string
  default = "us-east-1"
}

variable "image_uri" {
  description = "Imagem do consumidor no ECR, por digest."
  type        = string
  validation {
    condition     = can(regex("@sha256:[0-9a-f]{64}$", var.image_uri))
    error_message = "Use a imagem por digest (@sha256:...), não por tag."
  }
}

variable "database_url" {
  description = "Conexão PostgreSQL. Informe por TF_VAR_database_url; o valor fica no state, que precisa ser cifrado."
  type        = string
  sensitive   = true
}

variable "sap_mock_url" {
  description = "Endereço do SAP simulado."
  type        = string
}

variable "timeout_seconds" {
  type    = number
  default = 60
}

variable "max_receive_count" {
  description = "Entregas antes da DLQ. Precisa superar as 8 tentativas do banco, que decidem primeiro."
  type        = number
  default     = 12
  validation {
    condition     = var.max_receive_count > 8
    error_message = "Com 8 ou menos, a mensagem iria à DLQ do SQS antes de o banco esgotar as tentativas."
  }
}

variable "max_concurrency" {
  description = "Teto de execuções simultâneas: protege o SAP, o banco e a conta. O mínimo da AWS é 2."
  type        = number
  default     = 2
}

variable "alarm_topic_arns" {
  type    = list(string)
  default = []
}

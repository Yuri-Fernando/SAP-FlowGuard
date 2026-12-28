# Plano com provedor simulado: sem credencial, sem rede com a AWS e sem custo.
mock_provider "aws" {
  mock_data "aws_iam_policy_document" {
    defaults = { json = "{\"Version\":\"2012-10-17\",\"Statement\":[]}" }
  }
}

variables {
  image_uri    = "000000000000.dkr.ecr.us-east-1.amazonaws.com/flowguard@sha256:0000000000000000000000000000000000000000000000000000000000000000"
  database_url = "postgresql+psycopg://user:pass@db.invalid/flowguard"
  sap_mock_url = "https://sap.invalid"
}

run "queue_and_consumer_agree" {
  command = plan

  assert {
    condition     = aws_sqs_queue.jobs.visibility_timeout_seconds >= 6 * aws_lambda_function.consumer.timeout
    error_message = "Visibilidade menor que 6 vezes o timeout causa entrega dupla."
  }
  assert {
    condition     = contains(aws_lambda_event_source_mapping.jobs.function_response_types, "ReportBatchItemFailures")
    error_message = "Sem resposta parcial, uma falha repete o lote inteiro."
  }
  assert {
    condition     = aws_lambda_event_source_mapping.jobs.scaling_config[0].maximum_concurrency <= 5
    error_message = "Concorrência sem teto."
  }
  assert {
    condition     = aws_sqs_queue.jobs.sqs_managed_sse_enabled && aws_sqs_queue.dead.sqs_managed_sse_enabled
    error_message = "Fila sem criptografia."
  }
}

run "refuses_image_by_tag" {
  command = plan
  variables {
    image_uri = "000000000000.dkr.ecr.us-east-1.amazonaws.com/flowguard:latest"
  }
  expect_failures = [var.image_uri]
}

run "refuses_dlq_before_the_database_gives_up" {
  command = plan
  variables {
    max_receive_count = 3
  }
  expect_failures = [var.max_receive_count]
}

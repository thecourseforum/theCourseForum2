output "cloudfront_domain" {
  description = "CloudFront distribution domain name"
  value       = aws_cloudfront_distribution.main.domain_name
}

output "cloudfront_distribution_id" {
  description = "CloudFront distribution ID, for cache invalidations"
  value       = aws_cloudfront_distribution.main.id
}

output "alb_dns_name" {
  description = "Application Load Balancer DNS name"
  value       = aws_lb.main.dns_name
}

output "rds_endpoint" {
  description = "RDS PostgreSQL endpoint"
  value       = aws_db_instance.postgres.endpoint
  sensitive   = true
}

output "ecr_repository_url" {
  description = "ECR repository URL"
  value       = aws_ecr_repository.app.repository_url
}

output "ecr_repository_name" {
  description = "ECR repository name"
  value       = aws_ecr_repository.app.name
}

output "s3_bucket_name" {
  description = "S3 static files bucket name"
  value       = aws_s3_bucket.static.id
}

output "ecs_cluster_name" {
  description = "ECS cluster name"
  value       = aws_ecs_cluster.main.name
}

output "ecs_service_name" {
  description = "ECS service name"
  value       = aws_ecs_service.django.name
}

output "django_secret_key_arn" {
  description = "Django secret key ARN in Secrets Manager"
  value       = aws_secretsmanager_secret.django_secret_key.arn
  sensitive   = true
}

output "db_credentials_secret_arn" {
  description = "Database credentials secret ARN in Secrets Manager"
  value       = aws_secretsmanager_secret.db_credentials.arn
  sensitive   = true
}

output "internal_db_client_security_group_id" {
  description = "Security group internal tools attach to reach RDS"
  value       = aws_security_group.internal_db_client.id
}

output "vpc_id" {
  description = "VPC ID"
  value       = aws_vpc.main.id
}

output "cloudwatch_log_group" {
  description = "CloudWatch log group name"
  value       = aws_cloudwatch_log_group.ecs.name
}

output "task_definition_arn" {
  description = "Web task definition revision the ECS service is configured to run"
  value       = aws_ecs_task_definition.django.arn
}

output "waf_integration_url" {
  description = "WAF application integration URL the app loads challenge.js from"
  value       = one(aws_wafv2_web_acl.main[*].application_integration_url)
}

output "cognito_user_pool_id" {
  description = "Cognito User Pool ID"
  value       = aws_cognito_user_pool.main.id
}

output "cognito_user_pool_arn" {
  description = "Cognito User Pool ARN"
  value       = aws_cognito_user_pool.main.arn
}

output "cognito_app_client_id" {
  description = "Cognito App Client ID"
  value       = aws_cognito_user_pool_client.main.id
}

output "cognito_domain" {
  description = "Cognito User Pool Domain"
  value       = aws_cognito_user_pool_domain.main.domain
}

output "cognito_credentials_secret_arn" {
  description = "Cognito credentials secret ARN in Secrets Manager"
  value       = aws_secretsmanager_secret.cognito_credentials.arn
  sensitive   = true
}

output "elasticache_endpoint" {
  description = "ElastiCache Valkey primary endpoint"
  value       = aws_elasticache_replication_group.valkey.primary_endpoint_address
  sensitive   = true
}

output "elasticache_port" {
  description = "ElastiCache Valkey port"
  value       = aws_elasticache_replication_group.valkey.port
}

output "redis_url" {
  description = "Redis connection URL"
  value       = "rediss://:${random_password.redis_auth_token.result}@${aws_elasticache_replication_group.valkey.primary_endpoint_address}:${aws_elasticache_replication_group.valkey.port}"
  sensitive   = true
}

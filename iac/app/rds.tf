# Generate random password for RDS
resource "random_password" "db_password" {
  length           = 32
  special          = true
  override_special = "!#$%&*()-_=+[]{}<>:?"
}

# Generate random ID for final snapshot identifier (stays stable across applies)
resource "random_id" "db_snapshot" {
  byte_length = 4
}

# RDS Subnet Group
resource "aws_db_subnet_group" "main" {
  name       = "${local.name_prefix}-db-subnet-group"
  subnet_ids = aws_subnet.private[*].id

  tags = {
    Name = "${local.name_prefix}-db-subnet-group"
  }
}

# RDS PostgreSQL Instance
resource "aws_db_instance" "postgres" {
  identifier     = "${local.name_prefix}-postgres"
  engine         = "postgres"
  engine_version = var.rds_engine_version
  instance_class = var.rds_instance_class

  allocated_storage = var.rds_allocated_storage
  storage_type      = "gp3"
  storage_encrypted = true

  db_name  = var.db_name
  username = var.db_username
  password = random_password.db_password.result

  multi_az               = false
  publicly_accessible    = false
  db_subnet_group_name   = aws_db_subnet_group.main.name
  vpc_security_group_ids = [aws_security_group.rds.id]

  iam_database_authentication_enabled = true

  backup_retention_period   = 7
  skip_final_snapshot       = false
  final_snapshot_identifier = "${local.name_prefix}-final-snapshot-${random_id.db_snapshot.hex}"
  deletion_protection       = true
  delete_automated_backups  = false

  database_insights_mode                = local.database_insights_mode
  performance_insights_enabled          = true
  performance_insights_retention_period = local.database_insights_mode == "advanced" ? 465 : 7

  enabled_cloudwatch_logs_exports = local.rds_logs_enabled ? ["postgresql"] : []

  tags = {
    Name = "${local.name_prefix}-postgres"
  }

  depends_on = [aws_cloudwatch_log_group.rds]

  lifecycle {
    prevent_destroy = true
  }
}

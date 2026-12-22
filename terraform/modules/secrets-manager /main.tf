#Secrets Manager
resource "aws_secretsmanager_secret" "application" {
  for_each = toset([
    "catalog",
    "order",
    "inventory",
    "notification",
    "shared",
    "catalog-seed"
  ])

  name                    = "${var.project_name}/${each.key}"
  description             = "ShopSphere ${each.key} secrets"
  recovery_window_in_days = 7

  tags = {
    Name = "${var.project_name}-${each.key}"
  }
}
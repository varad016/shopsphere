#IAM Role for Order Service
resource "aws_iam_role" "order" {
  name = "${var.project_name}-order-role"

  assume_role_policy = jsonencode({
    Version = "2012-10-17"
    Statement = [
      {
        Effect = "Allow"

        Principal = {
          Service = "pods.eks.amazonaws.com"
        }

        Action = [
          "sts:AssumeRole",
          "sts:TagSession"
        ]

        Condition = {
          StringEquals = {
            "aws:RequestTag/eks-cluster-arn"            = var.cluster_arn
            "aws:RequestTag/kubernetes-namespace"       = "shopsphere"
            "aws:RequestTag/kubernetes-service-account" = "order-sa"
          }
        }
      }
    ]
  })
}

#SQS Policy for Order Service
resource "aws_iam_role_policy" "order_sqs" {
  name = "${var.project_name}-order-sqs-policy"
  role = aws_iam_role.order.id

  policy = jsonencode({
    Version = "2012-10-17"
    Statement = [
      {
        Effect   = "Allow"
        Action   = ["sqs:SendMessage"]
        Resource = var.sqs_queue_arn
      }
    ]
  })
}


#IAM Role for Notification Worker
resource "aws_iam_role" "notification" {
  name = "${var.project_name}-notification-role"

  assume_role_policy = jsonencode({
    Version = "2012-10-17"
    Statement = [
      {
        Effect = "Allow"

        Principal = {
          Service = "pods.eks.amazonaws.com"
        }

        Action = [
          "sts:AssumeRole",
          "sts:TagSession"
        ]

        Condition = {
          StringEquals = {
            "aws:RequestTag/eks-cluster-arn"            = var.cluster_arn
            "aws:RequestTag/kubernetes-namespace"       = "shopsphere"
            "aws:RequestTag/kubernetes-service-account" = "notification-sa"
          }
        }
      }
    ]
  })
}

#SQS Policy for Notification Worker
resource "aws_iam_role_policy" "notification_sqs" {
  name = "${var.project_name}-notification-sqs-policy"
  role = aws_iam_role.notification.id

  policy = jsonencode({
    Version = "2012-10-17"
    Statement = [
      {
        Effect = "Allow"

        Action = [
          "sqs:ReceiveMessage",
          "sqs:DeleteMessage",
          "sqs:GetQueueAttributes"
        ]

        Resource = var.sqs_queue_arn
      }
    ]
  })
}
#EKS Pod Identity Agent
resource "aws_eks_addon" "pod_identity" {
  cluster_name = var.cluster_name
  addon_name   = "eks-pod-identity-agent"

  depends_on = [aws_vpc_endpoint.eks_auth]
}

#Pod Identity Association for Order Service
resource "aws_eks_pod_identity_association" "order" {
  cluster_name    = var.cluster_name
  namespace       = "shopsphere"
  service_account = "order-sa"
  role_arn        = aws_iam_role.order.arn

  depends_on = [
    aws_eks_addon.pod_identity,
    aws_iam_role_policy.order_sqs
  ]
}

#Pod Identity Association for Notification Worker
resource "aws_eks_pod_identity_association" "notification" {
  cluster_name    = var.cluster_name
  namespace       = "shopsphere"
  service_account = "notification-sa"
  role_arn        = aws_iam_role.notification.arn

  depends_on = [
    aws_eks_addon.pod_identity,
    aws_iam_role_policy.notification_sqs
  ]
}
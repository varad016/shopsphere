output "vpc_id" {
  description = "ID of the VPC"
  value       = aws_vpc.main.id
}

output "vpc_cidr" {
  description = "CIDR block of the VPC"
  value       = aws_vpc.main.cidr_block
}

output "public_subnet_ids" {
  description = "IDs of public subnets"
  value = [
    aws_subnet.public1.id,
    aws_subnet.public2.id
  ]
}

output "private_subnet_ids" {
  description = "IDs of private application subnets"
  value = [
    aws_subnet.private1.id,
    aws_subnet.private2.id
  ]
}

output "database_subnet_ids" {
  description = "IDs of isolated database subnets"
  value = [
    aws_subnet.private_db1.id,
    aws_subnet.private_db2.id
  ]
}
provider "aws" {
  region = "ap-south-1"
}

#vpc
resource "aws_vpc" "demo" {
  cidr_block = "10.0.0.0/16"
  tags = {
    Name = "demo-vpc"
  }
}

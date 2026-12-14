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

#IGW
resource "aws_internet_gateway" "demo_igw" {
  vpc_id = aws_vpc.demo.id
  tags = {
    Name = "demo-igw"
  }
}
#vpc
resource "aws_vpc" "main" {
  cidr_block           = var.vpc_cidr
  enable_dns_hostnames = true
  enable_dns_support   = true
  tags = {
    Name = "${var.project_name}-vpc"
  }
}

#IGW
resource "aws_internet_gateway" "igw" {
  vpc_id = aws_vpc.main.id
  tags = {
    Name = "${var.project_name}-igw"
  }
}

#public subnet_1
resource "aws_subnet" "public1" {
  vpc_id                  = aws_vpc.main.id
  cidr_block              = var.public_subnet_cidrs[0]
  availability_zone       = var.availability_zones[0]
  map_public_ip_on_launch = true
  tags = {
    Name                     = "${var.project_name}-public-subnet-1"
    "kubernetes.io/role/elb"  = "1"
  }
}

#public subnet_2
resource "aws_subnet" "public2" {
  vpc_id                  = aws_vpc.main.id
  cidr_block              = var.public_subnet_cidrs[1]
  availability_zone       = var.availability_zones[1]
  map_public_ip_on_launch = true
  tags = {
    Name                     = "${var.project_name}-public-subnet-2"
    "kubernetes.io/role/elb"  = "1"
  }
}

#private subnet_1
resource "aws_subnet" "private1" {
  vpc_id                  = aws_vpc.main.id
  cidr_block              = var.private_subnet_cidrs[0]
  availability_zone       = var.availability_zones[0]
  map_public_ip_on_launch = false
  tags = {
    Name                              = "${var.project_name}-private-subnet-1"
    "kubernetes.io/role/internal-elb" = "1"
  }
}

#private subnet_2
resource "aws_subnet" "private2" {
  vpc_id                  = aws_vpc.main.id
  cidr_block              = var.private_subnet_cidrs[1]
  availability_zone       = var.availability_zones[1]
  map_public_ip_on_launch = false
  tags = {
    Name                              = "${var.project_name}-private-subnet-2"
    "kubernetes.io/role/internal-elb" = "1"
  }
}


#private database subnet_1
resource "aws_subnet" "private_db1" {
  vpc_id                  = aws_vpc.main.id
  cidr_block              = var.database_subnet_cidrs[0]
  availability_zone       = var.availability_zones[0]
  map_public_ip_on_launch = false
  tags = {
    Name = "${var.project_name}-private-db-subnet-1"
  }
}

#private database subnet_2
resource "aws_subnet" "private_db2" {
  vpc_id                  = aws_vpc.main.id
  cidr_block              = var.database_subnet_cidrs[1]
  availability_zone       = var.availability_zones[1]
  map_public_ip_on_launch = false
  tags = {
    Name = "${var.project_name}-private-db-subnet-2"
  }
}

#route table public
resource "aws_route_table" "public_rt" {
  vpc_id = aws_vpc.main.id

  route {
    cidr_block = "0.0.0.0/0"
    gateway_id = aws_internet_gateway.igw.id
  }

  tags = {
    Name = "${var.project_name}-public-rt"
  }
}


#association of route table with public subnet 1
resource "aws_route_table_association" "public1_asso" {
  subnet_id      = aws_subnet.public1.id
  route_table_id = aws_route_table.public_rt.id
}

#association of route table with public subnet 2
resource "aws_route_table_association" "public2_asso" {
  subnet_id      = aws_subnet.public2.id
  route_table_id = aws_route_table.public_rt.id
}

#elastic ip addr for natgateway
resource "aws_eip" "nat_eip" {
  domain = "vpc"

  tags = {
    Name = "${var.project_name}-nat-eip"
  }
}


#NAT GW
resource "aws_nat_gateway" "nat" {
  allocation_id = aws_eip.nat_eip.id
  subnet_id     = aws_subnet.public1.id #NAT is always in public sn because it need to communicate with the igw to forward traffic

  tags = {
    Name = "${var.project_name}-nat"
  }

  depends_on = [aws_internet_gateway.igw] #nat gw uses and needs the elasticIP to communicate with internet
}

#route table private
resource "aws_route_table" "private_rt" {
  vpc_id = aws_vpc.main.id

  route {
    cidr_block     = "0.0.0.0/0"
    nat_gateway_id = aws_nat_gateway.nat.id
  }

  tags = {
    Name = "${var.project_name}-private-rt"
  }
}

#association of route table with private subnet 1
resource "aws_route_table_association" "private1_asso" {
  subnet_id      = aws_subnet.private1.id
  route_table_id = aws_route_table.private_rt.id
}

#association of route table with private subnet 2
resource "aws_route_table_association" "private2_asso" {
  subnet_id      = aws_subnet.private2.id
  route_table_id = aws_route_table.private_rt.id
}

#private route table db
resource "aws_route_table" "private_db_rt" {
  vpc_id = aws_vpc.main.id

  tags = {
    Name = "${var.project_name}-private-db-rt"
  }
}

#association of DB route table with private subnet 1
resource "aws_route_table_association" "db1_assoc" {
  subnet_id      = aws_subnet.private_db1.id
  route_table_id = aws_route_table.private_db_rt.id
}

#association of DB route table with private subnet 2
resource "aws_route_table_association" "db2_assoc" {
  subnet_id      = aws_subnet.private_db2.id
  route_table_id = aws_route_table.private_db_rt.id
}
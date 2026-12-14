#vpc
resource "aws_vpc" "main" {
  cidr_block = "10.0.0.0/16"
  enable_dns_hostnames = true
  enable_dns_support   = true
  tags = {
    Name = "main-vpc"
  }
}

#IGW
resource "aws_internet_gateway" "igw" {
  vpc_id = aws_vpc.main.id
  tags = {
    Name = "igw"
  }
}

#public subnet_1
resource "aws_subnet" "public1" {
  vpc_id = aws_vpc.main.id
  cidr_block = "10.0.1.0/24"
  availability_zone = "ap-south-1a"
  map_public_ip_on_launch = true
  tags = {
    Name = "public-subnet-1"
  }
}

#public subnet_2
resource "aws_subnet" "public2" {
  vpc_id = aws_vpc.main.id
  cidr_block = "10.0.2.0/24"
  availability_zone = "ap-south-1b"
  map_public_ip_on_launch = true
  tags = {
    Name = "public-subnet-2"
  }
}

#private subnet_1
resource "aws_subnet" "private1" {
  vpc_id = aws_vpc.main.id
  cidr_block = "10.0.11.0/24"
  availability_zone = "ap-south-1a"
  tags = {
    Name = "private-subnet-1"
  }
}

#private subnet_2
resource "aws_subnet" "private2" {
  vpc_id = aws_vpc.main.id
  cidr_block = "10.0.12.0/24"
  availability_zone = "ap-south-1b"
  tags = {
    Name = "private-subnet-2"
  }
}


#private database subnet_1
resource "aws_subnet" "private_db1" {
  vpc_id = aws_vpc.main.id
  cidr_block = "10.0.21.0/24"
  availability_zone = "ap-south-1a"
  tags = {
    Name = "private-db-subnet-1"
  }
}

#private database subnet_2
resource "aws_subnet" "private_db2" {
  vpc_id = aws_vpc.main.id
  cidr_block = "10.0.22.0/24"
  availability_zone = "ap-south-1b"
  tags = {
    Name = "private-db-subnet-2"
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
    Name = "public-rt" 
    }
}


#association of route table with public subnet 1
resource "aws_route_table_association" "public1_asso" {
  subnet_id = aws_subnet.public1.id
  route_table_id = aws_route_table.public_rt.id
}

#association of route table with public subnet 2
resource "aws_route_table_association" "public2_asso" {
  subnet_id = aws_subnet.public2.id
  route_table_id = aws_route_table.public_rt.id
}

#elastic ip addr for natgateway
resource "aws_eip" "nat_eip" {
  domain = "vpc"

tags = {
  Name = "nat_eip"
}
}


#NAT GW
resource "aws_nat_gateway" "nat" {
  allocation_id = aws_eip.nat_eip.id
  subnet_id = aws_subnet.public1.id  #NAT is always in public sn because it need to communicate with the igw to forward traffic

  tags = {
    Name = "main-nat"
  }

  depends_on = [aws_internet_gateway.igw] #nat gw uses and needs the elasticIP to communicate with internet
}

#route table private
resource "aws_route_table" "private_rt" {
  vpc_id = aws_vpc.main.id

  route {
     cidr_block = "0.0.0.0/0"
     nat_gateway_id = aws_nat_gateway.nat.id
  }

  tags = { 
    Name = "private-rt" 
    }
}

#association of route table with private subnet 1
resource "aws_route_table_association" "private1_asso" {
  subnet_id = aws_subnet.private1.id
  route_table_id = aws_route_table.private_rt.id
}

#association of route table with private subnet 2
resource "aws_route_table_association" "private2_asso" {
  subnet_id = aws_subnet.private2.id
  route_table_id = aws_route_table.private_rt.id
}

#private route table db
resource "aws_route_table" "private_db_rt" {
  vpc_id = aws_vpc.main.id

  tags = {
    Name = "private-db-rt"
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

# Security Group for Public Subnet Server
resource "aws_security_group" "public_sg" {
  vpc_id = aws_vpc.main.id


  ingress {
    from_port   = 22
    to_port     = 22
    protocol    = "tcp"
    cidr_blocks = ["0.0.0.0/0"] # Open to the world
  }

  ingress {
    from_port   = 80
    to_port     = 80
    protocol    = "tcp"
    cidr_blocks = ["0.0.0.0/0"]
  }
  egress {
    from_port   = 0
    to_port     = 0
    protocol    = "-1"
    cidr_blocks = ["0.0.0.0/0"]
  }

  tags = {
    Name = "public-sg"
  }
}
# Security Group for Private Subnet Server
resource "aws_security_group" "private_sg" {
  vpc_id = aws_vpc.main.id


  ingress {
    from_port   = 3306
    to_port     = 3306
    protocol    = "tcp"
    cidr_blocks = ["10.0.1.0/24"] # Public subnet
  }


  ingress {
    from_port   = -1
    to_port     = -1
    protocol    = "icmp"
    cidr_blocks = ["10.0.1.0/24" , "10.0.2.0/24"] # Public subnet
  }


  egress {
    from_port   = 0
    to_port     = 0
    protocol    = "-1"
    cidr_blocks = ["0.0.0.0/0"]
  }


  tags = {
    Name = "private-sg"
  }
}
locals {
  region        = regex("^(.+)[a-z]$", var.availability_zone)[0]
  parameter_arn = "arn:aws:ssm:${local.region}:${data.aws_caller_identity.current.account_id}:parameter/tessera/preview/*"
  user_data = templatefile("${path.module}/user-data.sh.tftpl", {
    render_env = file("${path.module}/render-env.sh")
    bootstrap  = file("${path.module}/../preview/host/bootstrap.sh")
    pull       = file("${path.module}/../preview/host/pull.sh")
    region     = local.region
  })
  user_data_limit = 16384
  # Count UTF-8 bytes rather than Unicode characters, including any future script edits.
  user_data_bytes = length(base64encode(local.user_data)) * 3 / 4 - length(regexall("=", base64encode(local.user_data)))
}

data "aws_caller_identity" "current" {}

data "aws_vpc" "default" {
  default = true
}

data "aws_subnets" "default" {
  filter {
    name   = "vpc-id"
    values = [data.aws_vpc.default.id]
  }
  filter {
    name   = "default-for-az"
    values = ["true"]
  }
  filter {
    name   = "availability-zone"
    values = [var.availability_zone]
  }
}

data "aws_ami" "ubuntu" {
  most_recent = true
  owners      = ["099720109477"]

  filter {
    name   = "name"
    values = ["ubuntu/images/hvm-ssd-gp3/ubuntu-noble-24.04-arm64-server-*"]
  }
  filter {
    name   = "architecture"
    values = ["arm64"]
  }
  filter {
    name   = "virtualization-type"
    values = ["hvm"]
  }
}

resource "aws_security_group" "preview" {
  name_prefix = "tessera-preview-"
  description = "No inbound access; the Preview tunnel and SSM dial out."
  vpc_id      = data.aws_vpc.default.id
  ingress     = []

  egress {
    from_port        = 0
    to_port          = 0
    protocol         = "-1"
    cidr_blocks      = ["0.0.0.0/0"]
    ipv6_cidr_blocks = ["::/0"]
  }
}

resource "aws_iam_role" "preview" {
  name_prefix = "tessera-preview-"
  assume_role_policy = jsonencode({
    Version = "2012-10-17"
    Statement = [{
      Effect    = "Allow"
      Action    = "sts:AssumeRole"
      Principal = { Service = "ec2.amazonaws.com" }
    }]
  })
}

resource "aws_iam_role_policy_attachment" "ssm" {
  role       = aws_iam_role.preview.name
  policy_arn = "arn:aws:iam::aws:policy/AmazonSSMManagedInstanceCore"
}

resource "aws_iam_role_policy" "preview" {
  role = aws_iam_role.preview.id
  policy = jsonencode({
    Version = "2012-10-17"
    Statement = [
      {
        Effect   = "Allow"
        Action   = ["ssm:GetParametersByPath", "ssm:GetParameter"]
        Resource = local.parameter_arn
      },
      {
        # The SSM managed policy otherwise grants parameter reads outside this path.
        Effect      = "Deny"
        Action      = ["ssm:GetParameter", "ssm:GetParameters", "ssm:GetParametersByPath"]
        NotResource = local.parameter_arn
      },
      {
        Effect   = "Allow"
        Action   = "kms:Decrypt"
        Resource = "arn:aws:kms:${local.region}:${data.aws_caller_identity.current.account_id}:key/*"
        Condition = {
          StringEquals = { "kms:ViaService" = "ssm.${local.region}.amazonaws.com" }
        }
      },
      {
        Effect   = "Allow"
        Action   = "s3:ListBucket"
        Resource = aws_s3_bucket.backups.arn
      },
      {
        Effect   = "Allow"
        Action   = ["s3:GetObject", "s3:PutObject", "s3:DeleteObject"]
        Resource = "${aws_s3_bucket.backups.arn}/*"
      }
    ]
  })
}

resource "aws_iam_instance_profile" "preview" {
  name_prefix = "tessera-preview-"
  role        = aws_iam_role.preview.name
}

resource "aws_s3_bucket" "backups" {
  bucket_prefix = "tessera-preview-backups-"
}

resource "aws_s3_bucket_public_access_block" "backups" {
  bucket                  = aws_s3_bucket.backups.id
  block_public_acls       = true
  block_public_policy     = true
  ignore_public_acls      = true
  restrict_public_buckets = true
}

resource "aws_s3_bucket_server_side_encryption_configuration" "backups" {
  bucket = aws_s3_bucket.backups.id
  rule {
    apply_server_side_encryption_by_default {
      sse_algorithm = "AES256"
    }
  }
}

resource "aws_s3_bucket_lifecycle_configuration" "backups" {
  bucket = aws_s3_bucket.backups.id
  rule {
    id     = "abort-incomplete-uploads"
    status = "Enabled"
    filter {}
    abort_incomplete_multipart_upload {
      days_after_initiation = 7
    }
  }
}

resource "aws_instance" "preview" {
  ami                         = data.aws_ami.ubuntu.id
  instance_type               = "t4g.small"
  subnet_id                   = data.aws_subnets.default.ids[0] # Fails on a mistyped zone; one() would pass null and let AWS choose.
  associate_public_ip_address = true
  vpc_security_group_ids      = [aws_security_group.preview.id]
  iam_instance_profile        = aws_iam_instance_profile.preview.name
  # Withhold oversized data so the provider cannot print it before the precondition message.
  user_data                   = local.user_data_bytes <= local.user_data_limit ? local.user_data : null
  user_data_replace_on_change = true

  credit_specification {
    cpu_credits = "standard"
  }
  root_block_device {
    volume_type = "gp3"
    volume_size = var.root_volume_gb
    encrypted   = true
  }
  metadata_options {
    http_tokens = "required"
  }
  tags = { Name = "tessera-preview" }

  depends_on = [aws_iam_role_policy.preview, aws_iam_role_policy_attachment.ssm]

  lifecycle {
    # A stopped instance has no public IP; the provider reads that as false and would replace it, disk included.
    # A newer Ubuntu image must not replace it either; rebuild deliberately with -replace.
    ignore_changes = [associate_public_ip_address, ami]
    # A zone can have no free capacity: keep the old instance until the new one exists.
    create_before_destroy = true
    precondition {
      condition     = local.user_data_bytes <= local.user_data_limit
      error_message = "Rendered EC2 user data exceeds ${local.user_data_limit} bytes. Reduce the embedded scripts before applying."
    }
  }
}

resource "aws_budgets_budget" "preview" {
  count        = var.enable_budget ? 1 : 0
  name         = "tessera-preview-monthly"
  budget_type  = "COST"
  limit_amount = var.monthly_budget_usd
  limit_unit   = "USD"
  time_unit    = "MONTHLY"

  # Credits count as negative cost by default, which would keep a credit-funded account's alert silent.
  cost_types {
    include_credit = false
  }

  notification {
    comparison_operator        = "GREATER_THAN"
    threshold                  = 100
    threshold_type             = "PERCENTAGE"
    notification_type          = "ACTUAL"
    subscriber_email_addresses = [var.alert_email]
  }

  lifecycle {
    precondition {
      condition     = var.monthly_budget_usd != null && var.alert_email != null
      error_message = "Set monthly_budget_usd and alert_email privately in terraform.tfvars when enable_budget is true."
    }
  }
}

data "mws_compute_image" "dify" {
  image   = var.image_name
  project = var.image_project
}

resource "mws_vpc_network" "dify" {
  network         = var.network_name
  mtu             = 1500
  internet_access = true
}

resource "mws_vpc_subnet" "dify" {
  subnet  = var.subnet_name
  network = mws_vpc_network.dify.network
  cidr    = var.subnet_cidr
}

resource "mws_vpc_firewall_rule" "dify" {
  metadata = {
    display_name = "Dify: SSH, HTTP, HTTPS"
  }

  firewall_rule = "${var.network_name}-allow-web"
  network       = mws_vpc_network.dify.network

  priority  = 1000
  direction = "INGRESS"
  action    = "ALLOW"

  source = {
    spec = {
      cidrs = ["0.0.0.0/0"]
    }
  }
  destination = {
    spec = {
      cidrs = [mws_vpc_subnet.dify.cidr]
    }
  }
  proto_ports = ["TCP:22", "TCP:80", "TCP:443"]
  active      = true
}

resource "mws_vpc_external_address" "dify" {
  external_address = "${var.vm_name}-external-address"

  metadata = {
    display_name = "Dify: публичный IP"
  }
}

resource "mws_compute_virtual_machine" "dify" {
  virtual_machine = var.vm_name
  vm_type         = var.vm_type

  hardware = {
    power                     = "ON"
    graceful_shutdown_timeout = "1m 30s"
  }

  os = {
    hostname     = var.vm_name
    local_domain = "internal"
    metadata = {
      attributes = {
        user-data = local.cloud_init
      }
    }
  }

  storage = {
    disks = [
      {
        name = "boot"
        boot = true
        disk = {
          spec = {
            disk_type = var.disk_type
            size      = var.disk_size
            iops      = var.disk_iops
            source = {
              image = data.mws_compute_image.dify.metadata.id
            }
          }
        }
      }
    ]
  }

  network = {
    network_interfaces = [
      {
        name    = "${var.vm_name}-network-interface-primary"
        primary = true
        addresses = [
          {
            address = {
              spec = {
                subnet = mws_vpc_subnet.dify.metadata.id
              }
            }
            one_to_one_nat = {
              external = {
                address = {
                  ref = mws_vpc_external_address.dify.metadata.id
                }
              }
            }
          }
        ]
      }
    ]
  }
}

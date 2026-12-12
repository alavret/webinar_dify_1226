locals {
  # Скрипт install/scripts/install_dify.sh подставляется в cloud-init как есть;
  # меняются только его переменные в начале файла.
  install_script = replace(
    replace(
      replace(
        replace(
          replace(
            replace(
              file("${path.module}/../scripts/install_dify.sh"),
              "DIFY_HOST=\"dify.mydomain.ru\"",
              "DIFY_HOST=\"${mws_vpc_external_address.dify.status.ip_address}\""
            ),
            "ADMIN_EMAIL=\"admin@mydomain.ru\"",
            "ADMIN_EMAIL=\"${var.dify_admin_email}\""
          ),
          "ADMIN_PASSWORD=\"P@ssw0rd\"",
          "ADMIN_PASSWORD=\"${var.dify_admin_password}\""
        ),
        "CERT_EMAIL=\"admin@mydomain.ru\"",
        "CERT_EMAIL=\"${var.dify_admin_email}\""
      ),
      "SELF_SIGNED_CERT=\"yes\"",
      "SELF_SIGNED_CERT=\"${var.self_signed_cert ? "yes" : ""}\""
    ),
    "ENABLE_IMAP_SCENARIO=\"no\"",
    "ENABLE_IMAP_SCENARIO=\"${var.enable_imap_scenario ? "yes" : "no"}\""
  )

  cloud_init = "#cloud-config\n${yamlencode(merge(
    {
      write_files = [
        {
          path        = "/opt/install_dify.sh"
          permissions = "0755"
          content     = local.install_script
        }
      ]
      runcmd = [
        "bash /opt/install_dify.sh > /var/log/install_dify.log 2>&1"
      ]
    },
    var.ssh_public_key != "" ? {
      users = [
        "default",
        {
          name                = "ubuntu"
          groups              = ["sudo"]
          shell               = "/bin/bash"
          sudo                = "ALL=(ALL) NOPASSWD:ALL"
          ssh_authorized_keys = [var.ssh_public_key]
        }
      ]
    } : {}
  ))}"

  dify_scheme = var.self_signed_cert ? "https" : "http"
  dify_url    = "${local.dify_scheme}://${mws_vpc_external_address.dify.status.ip_address}"
}

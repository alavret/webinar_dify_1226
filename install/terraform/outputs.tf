output "vm_name" {
  description = "Имя виртуальной машины."
  value       = mws_compute_virtual_machine.dify.virtual_machine
}

output "vm_public_ip" {
  description = "Публичный IP-адрес виртуальной машины."
  value       = mws_vpc_external_address.dify.status.ip_address
}

output "dify_url" {
  description = "Адрес, по которому Dify будет доступен после установки."
  value       = local.dify_url
}

output "dify_admin_email" {
  description = "Email администратора Dify."
  value       = var.dify_admin_email
}

output "ssh_command" {
  description = "Команда подключения по SSH (если задан ssh_public_key)."
  value       = var.ssh_public_key != "" ? "ssh ubuntu@${mws_vpc_external_address.dify.status.ip_address}" : null
}

output "install_log_hint" {
  description = "Где смотреть ход установки Dify внутри ВМ."
  value       = "ssh ubuntu@${mws_vpc_external_address.dify.status.ip_address} 'sudo tail -f /var/log/install_dify.log'"
}

variable "project" {
  type        = string
  description = "Имя проекта MWS. Если не задано, используется MWS_PROJECT из окружения."
  default     = null
}

variable "zone" {
  type        = string
  description = "Зона доступности, в которой создаётся ВМ."
  default     = "ru-central1-a"
}

variable "vm_name" {
  type        = string
  description = "Имя виртуальной машины (латиница в нижнем регистре, цифры и дефис)."
  default     = "dify"
}

variable "vm_type" {
  type        = string
  description = "Тип ВМ. vmTypes/gen-4-8 — 4 vCPU / 8 ГБ RAM."
  default     = "vmTypes/gen-4-8"
}

variable "image_name" {
  type        = string
  description = "Образ Ubuntu из каталога MWS."
  default     = "mws-ubuntu-2404-lts-v20260916"
}

variable "image_project" {
  type        = string
  description = "Системный проект, в котором лежит образ."
  default     = "mws-ubuntu"
}

variable "disk_type" {
  type        = string
  description = "Тип системного диска."
  default     = "nbs-pl2"
}

variable "disk_size" {
  type        = string
  description = "Размер системного диска. Для Dify рекомендуется не менее 30 ГБ."
  default     = "50 GB"
}

variable "disk_iops" {
  type        = number
  description = "IOPS системного диска."
  default     = 1000
}

variable "network_name" {
  type        = string
  description = "Имя создаваемой сети."
  default     = "dify-network"
}

variable "subnet_name" {
  type        = string
  description = "Имя создаваемой подсети."
  default     = "dify-subnet"
}

variable "subnet_cidr" {
  type        = string
  description = "CIDR подсети."
  default     = "192.168.10.0/24"
}

variable "ssh_public_key" {
  type        = string
  description = "Необязательный публичный SSH-ключ для пользователя ubuntu."
  default     = ""
}

variable "dify_admin_email" {
  type        = string
  description = "Email администратора Dify."
}

variable "dify_admin_password" {
  type        = string
  description = "Пароль администратора Dify. Не должен содержать кавычки и обратную косую черту."
  sensitive   = true

  validation {
    condition     = can(regex("^[^\"\\\\]+$", var.dify_admin_password))
    error_message = "Пароль не должен содержать символы \" и \\."
  }
}

variable "self_signed_cert" {
  type        = bool
  description = "Включать HTTPS с самоподписанным сертификатом (доступ по IP). Если false — Dify работает по HTTP."
  default     = true
}

variable "enable_imap_scenario" {
  type        = bool
  description = "Подготовить sandbox Dify к сценарию IMAP/SMTP (dify-email-triage)."
  default     = false
}

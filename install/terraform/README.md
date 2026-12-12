# Terraform: ВМ с Dify в MWS

Конфигурация поднимает в MWS Cloud Platform виртуальную машину и автоматически устанавливает на неё Dify тем же скриптом, что и руководство [`../01_setup_dify.md`](../01_setup_dify.md) — [`../scripts/install_dify.sh`](../scripts/install_dify.sh).

Создаётся:

| Ресурс | Параметры |
|---|---|
| Сеть и подсеть | `192.168.10.0/24`, доступ в интернет |
| Правило файрвола | входящие TCP 22, 80, 443 |
| Публичный IP | отдельный внешний адрес, привязанный к ВМ |
| ВМ | `vmTypes/gen-4-8`: **4 vCPU / 8 ГБ RAM**, Ubuntu 24.04 LTS |
| Системный диск | 50 ГБ, `nbs-pl2`, 1000 IOPS |

Установка Dify выполняется через `cloud-init` при первом запуске ВМ: скрипт `install_dify.sh` копируется в `/opt/install_dify.sh`, переменные `DIFY_HOST`, `ADMIN_EMAIL`, `ADMIN_PASSWORD`, `CERT_EMAIL`, `SELF_SIGNED_CERT`, `ENABLE_IMAP_SCENARIO` подставляются из Terraform. Dify публикуется по IP с самоподписанным сертификатом (по умолчанию) либо по HTTP.

## Подготовка

1. Terraform 1.11+ и mirror провайдера `mws-cloud/mws` в `~/.terraformrc` — см. раздел «Mirror провайдера» в скилле/документации MWS.
2. Аутентификация: авторизованный ключ сервисного аккаунта либо IAM-токен.

```bash
export MWS_SERVICE_ACCOUNT_AUTHORIZED_KEY_PATH=/path/to/sa-key.json
# либо
export MWS_TOKEN="$(mws iam create-token)"
```

3. Скопируйте пример переменных и заполните значения:

```bash
cd install/terraform
cp terraform.tfvars.example terraform.tfvars
```

Минимум нужно задать `dify_admin_email` и `dify_admin_password`. Проект можно передать через `project = "..."` в `terraform.tfvars` или через `MWS_PROJECT`.

## Запуск

```bash
terraform init
terraform plan
terraform apply
```

`terraform apply` создаёт инфраструктуру; установка Dify внутри ВМ идёт ещё несколько минут после создания ВМ (тянутся Docker-образы). Ход установки:

```bash
ssh ubuntu@<IP> 'sudo tail -f /var/log/install_dify.log'
```

Когда в логе появится «УСТАНОВКА DIFY ЗАВЕРШЕНА УСПЕШНО», Dify доступен по адресу из output `dify_url`. При самоподписанном сертификате браузер предупредит о недоверенном сертификате — это ожидаемо.

```bash
terraform output
terraform output -raw dify_url
```

## Настройки

| Переменная | По умолчанию | Назначение |
|---|---|---|
| `project` | `MWS_PROJECT` | проект MWS |
| `zone` | `ru-central1-a` | зона доступности |
| `vm_name` | `dify` | имя ВМ и связанных ресурсов |
| `vm_type` | `vmTypes/gen-4-8` | 4 vCPU / 8 ГБ RAM |
| `image_name` | `mws-ubuntu-2404-lts-v20260916` | образ Ubuntu |
| `disk_size` | `50 GB` | системный диск |
| `subnet_cidr` | `192.168.10.0/24` | CIDR подсети |
| `ssh_public_key` | `""` | SSH-ключ для входа в ВМ |
| `dify_admin_email` | — | логин администратора Dify |
| `dify_admin_password` | — | пароль администратора (без `"` и `\`) |
| `self_signed_cert` | `true` | HTTPS с самоподписанным сертификатом; `false` — HTTP |
| `enable_imap_scenario` | `false` | подготовка sandbox к сценарию IMAP/SMTP |

## Удаление

```bash
terraform destroy
```

Удаляются ВМ, диск, публичный IP, сеть, подсеть и правило файрвола. Все данные Dify (приложения, базы знаний) будут потеряны.

## Безопасность

- Пароль администратора попадает в Terraform state и в user-data ВМ (метаданные cloud-init). Храните state в защищённом месте и не коммитьте `terraform.tfstate`/`terraform.tfvars` (они в `.gitignore`).
- По умолчанию SSH (22), HTTP (80) и HTTPS (443) открыты с любых адресов (`0.0.0.0/0`). При необходимости ограничьте источник в `mws_vpc_firewall_rule.dify`.
- Для самоподписанного сертификата API-клиенты должны отключать проверку TLS (`curl -k`, `verify=False`).

# Private cloud installation

The supported installer collects the full configuration and runs one unattended Ansible playbook.

## Requirements

- The host runs Ubuntu, or Debian with the Zabbix Agent stage disabled.
- OpenZFS userland and kernel modules are version 2.3 or newer.
- The installer needs Python 3, PyYAML, Ansible, the Python Kubernetes client, and the collections in `ansible/requirements.yml`.
- The installer runs from an interactive root terminal.
- The default Immich OpenVINO acceleration needs the Intel integrated GPU enabled in firmware.

The ZFS role enforces the OpenZFS 2.3 minimum before it changes storage because the PostgreSQL dataset uses the [`prefetch` property](https://openzfs.github.io/openzfs-docs/man/v2.3/7/zfsprops.7.html). Installation steps are in [the operator setup runbook](docs/SETUP.md).

## Configuration

- `/tank/secure/backup/private-cloud-config/private-cloud.yml` stores non-secret desired state.
- `/tank/secure/backup/private-cloud-config/private-cloud.secrets.yml` stores Ansible Vault ciphertext.
- The installer stores both files on a root-only dataset with a 10MiB quota.
- Initial installation stages configuration under `/run/private-cloud` until the dataset is mounted.
- `ansible/config/private-cloud.example.yml` documents the configuration contract at public schema version 17 and secrets schema version 9.
- The stored configuration holds base values; the installer expands them into the full contract before each Ansible run.
- Every service hostname is a fixed subdomain of `private_cloud.domain`, such as `cloud.<domain>` for OpenCloud.
- The Cloudflare managed records are the hostnames of enabled stages plus `www.<domain>`; `vpn-admin.<domain>` stays private.
- `private_cloud.admin_email` is the ACME contact address.
- The managed Stalwart mailbox account, `<stalwart.mailbox_username>@<domain>`, is the application administrator.
- `private_cloud.timezone` applies to every service; the installer proposes the host timezone.
- `networking.lan` holds the host interface, address, and gateway; the installer proposes the discovered values.
- The Traefik address and the boot-integrity network derive from `networking.lan`.
- The installer proposes the LAN subnet as the local network and the gateway as the AmneziaWG peer DNS.
- Subdomains: `cloud`, `onlyoffice`, `grist`, `affine`, `photos`, `jellyfin`, `mx-inbound`, `logs`, `monitor`, `vpn`, `vpn-admin`, and `www` for the homepage.
- The Vault password is never stored by the installer.
- The `CREATE tank` authorization is requested only before new pool creation.
- The installer records a root-only create intent before pool creation and resumes an interrupted create from it.
- Administrator passwords need 16 characters, and pressing Enter at a secret prompt generates a value.
- The installer claims the Immich, AFFiNE, and Jellyfin administrators before publishing their routes.
- The installer refuses to disable an enabled stage or change the cluster network ranges.
- The installer prompts for the AirVPN WireGuard private and preshared keys.

## Kubernetes manifests

- `k0s-services/<service>/templates/*.yaml.j2` contains each service definition.
- The owning Ansible role renders and applies those templates directly.
- User-configurable values are in the public and encrypted configuration files.
- Application web services use ClusterIP behind Traefik.
- Zabbix server TCP `31051` is the only application NodePort.
- The k0s release pin is in `ansible/roles/k0s/defaults/main.yml`.
- Zabbix host settings are in `ansible/service_catalog.yml`.
- The logging stage deploys Alloy and OpenObserve in `observability`.
- The notifications stage enables OpenObserve SMTP and Zabbix email actions.
- Stalwart provides shared OIDC login for OpenCloud, Grist, AFFiNE, and Immich.
- The edge oauth2-proxy helper authenticates Grist browser sessions through Stalwart.
- The media stage keeps the ARR stack and shared media library on `no-backup` datasets.
- Redis for AFFiNE, Intel GPU support, and Immich are independent installer stages.
- The backup stage runs zrepl on the host and serves `tank/secure/backup` to an off-host pull job.
- The zrepl release pin is in `ansible/roles/backup/defaults/main.yml`.
- Immich uses the shared PostgreSQL service with pgvector and VectorChord.
- The project is greenfield and has no configuration migrations or compatibility paths.
- Let's Encrypt and Cloudflare API endpoints are fixed to production.

## Lifecycle

- Create collects and validates the complete configuration.
- Update changes selected public or secret values.
- Reapply converges the existing configuration.
- Rotate replaces selected encrypted values.
- Validate checks the production services and public providers after operator setup.
- Ansible runs all enabled stages in dependency order.
- Successful installation runs the installed-system validation automatically.
- Disk discovery falls back to physical device paths when serial IDs are unavailable.
- The k0s stage creates the workload and infrastructure namespaces.

## Operations

- [The operator setup runbook](docs/SETUP.md) covers installation, backups, router/NAT configuration, external monitoring, and live acceptance.
- [The operations runbook](docs/OPERATIONS.md) covers monitoring, accounts, incident investigation, and restore.
- [The networking architecture](docs/NETWORKING.md) describes the VPN, ingress, firewall, identity, and media isolation design.
- [The backup design](docs/BACKUP.md) describes snapshots, the pull path, monitoring, and the restore model.

The memory preflight budgets the container requests in `ansible/service_catalog.yml`; configured `max_ram` values are burstable limits above that budget.

Kubernetes workloads keep CPU requests without CPU limits; remove the former Immich `max_cpu`, `machine_learning_max_cpu`, and `valkey_max_cpu` settings from public configuration.

The media stage requires `private_cloud_secrets.media.qbittorrent_password` in Vault for automatic ARR connections. OIDC client secrets for Grist, AFFiNE, and Immich are not rotatable through the installer.

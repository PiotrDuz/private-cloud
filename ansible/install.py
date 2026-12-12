#!/usr/bin/env python3
"""Interactive configuration lifecycle for the private-cloud Ansible playbook."""

from __future__ import annotations

import fcntl
import ipaddress
import os
import stat
import sys
from contextlib import contextmanager
from pathlib import Path
from typing import Any, Iterator

from boot_integrity_helpers import enroll_boot_integrity
from install_helpers import (
    ANSIBLE_CONFIG,
    CURRENT_SECRETS_SCHEMA_VERSION,
    EXAMPLE_CONFIGURATION,
    INVENTORY,
    KUBECONFIG_FILE,
    LOCK_FILE,
    LUKS_KEY_FILE,
    LUKS_PASSPHRASE_FILE,
    MODES,
    OLD_VAULT_PASSWORD_FILE,
    PLAYBOOK,
    POOL_NAME,
    ADMIN_PASSWORDS,
    IMMUTABLE_NETWORK_KEYS,
    PUBLIC_CONFIGURATION,
    RUNTIME_DIRECTORY,
    SECRETS_CONFIGURATION,
    TEMP_ENCRYPTED_FILE,
    SECRET_SCHEMAS,
    SECRET_STAGES,
    TEMP_PUBLIC_FILE,
    TEMP_RESOLVED_FILE,
    TEMP_RUNTIME_FILE,
    TEMP_SECRET_FILE,
    VALIDATION_PLAYBOOK,
    VAULT_PASSWORD_FILE,
    InstallerError,
    atomic_write,
    clear_create_intent,
    decrypt_secrets,
    discover_lan,
    discover_timezone,
    dump_yaml,
    encrypt_secrets,
    ensure_runtime_directory,
    generate_secret,
    load_yaml,
    pool_exists,
    prompt_choice,
    prompt_int,
    prompt_line,
    prompt_secret,
    record_create_intent,
    redact_secrets,
    reject_immutable_changes,
    rekey_secrets,
    remove_stale_runtime_files,
    require_interactive_terminal,
    require_commands,
    require_configuration_dataset,
    require_kubernetes_readiness,
    require_resumable_pool,
    require_root,
    resolve_public_configuration,
    resumable_create_intent,
    run_command,
    validate_public_configuration,
    validate_secret_value,
    validate_secrets_configuration,
    validate_vault_ciphertext,
    write_password_file,
    write_secret_file,
)


def main() -> int:
    try:
        result = run_installation()
    except (InstallerError, KeyboardInterrupt) as error:
        if isinstance(error, KeyboardInterrupt):
            print("Installation cancelled.", file=sys.stderr)
        else:
            print(f"ERROR: {error}", file=sys.stderr)
        return 1
    print(dump_yaml(result).rstrip())
    return 0


def run_installation() -> dict[str, Any]:
    require_root()
    require_interactive_terminal(sys.stdin, sys.stdout)
    ensure_runtime_directory()
    with installer_lock(), runtime_cleanup():
        remove_stale_runtime_files()
        require_commands(["ansible-playbook", "ansible-vault"])
        require_kubernetes_readiness()
        resume_intent = resumable_create_intent()
        if pool_exists() and resume_intent is None:
            require_configuration_dataset()
        stored_public = load_yaml(PUBLIC_CONFIGURATION) if PUBLIC_CONFIGURATION.is_file() else None
        existing_public = None
        if stored_public is not None:
            existing_public = stored_public
            validate_public_configuration(existing_public)
        mode = choose_mode(existing_public is not None)
        if mode == "validate":
            if existing_public is None:
                raise InstallerError("An existing public configuration is required for validation")
            require_commands(["ansible-playbook", "ansible-vault"])
            if not SECRETS_CONFIGURATION.is_file():
                raise InstallerError("The encrypted secrets configuration is missing")
            validate_vault_ciphertext(SECRETS_CONFIGURATION)
            password = prompt_secret("Ansible Vault password", confirm=False)
            write_password_file(password)
            decrypt_secrets(SECRETS_CONFIGURATION, TEMP_SECRET_FILE, VAULT_PASSWORD_FILE)
            secrets_configuration = load_yaml(TEMP_SECRET_FILE)
            validate_secrets_configuration(secrets_configuration, existing_public["private_cloud"]["stages"])
            atomic_write(TEMP_RESOLVED_FILE, dump_yaml(resolve_public_configuration(existing_public)), 0o600)
            run_validation_playbook()
            return {"status": "completed", "mode": "validate", "playbook": str(VALIDATION_PLAYBOOK)}
        if mode == "create" and existing_public is not None:
            raise InstallerError("A public configuration already exists; choose update, reapply, or rotate")
        if mode == "create" and pool_exists() and resume_intent is None:
            raise InstallerError("An existing tank pool cannot be adopted during initial installation")
        if mode == "create":
            require_commands(["lsblk"])
        if mode in {"update", "reapply", "rotate"} and existing_public is None:
            raise InstallerError("An existing public configuration is required for this lifecycle")
        public = collect_valid_public_configuration(existing_public, mode)
        stages = public["private_cloud"]["stages"]
        if mode == "create" and not stages["zfs"]:
            raise InstallerError("Initial installation requires ZFS to persist the installer configuration")
        if mode == "create" and resume_intent is not None:
            require_resumable_pool(resume_intent, public["private_cloud"]["storage"]["disks"])

        old_password: str | None = None
        original_secrets: dict[str, Any] | None = None
        if mode != "create":
            if not SECRETS_CONFIGURATION.is_file():
                raise InstallerError("The encrypted secrets configuration is missing")
            validate_vault_ciphertext(SECRETS_CONFIGURATION)
            old_password = prompt_secret("Current Ansible Vault password", confirm=False)
            write_password_file(old_password)
            write_password_file(old_password, OLD_VAULT_PASSWORD_FILE)
            decrypt_secrets(SECRETS_CONFIGURATION, TEMP_SECRET_FILE, VAULT_PASSWORD_FILE)
            stored_secrets = load_yaml(TEMP_SECRET_FILE)
            validate_secrets_configuration(stored_secrets, {})
            original_secrets = _copy_mapping(stored_secrets)
            secrets_configuration = stored_secrets
        else:
            secrets_configuration = {"secrets_schema_version": CURRENT_SECRETS_SCHEMA_VERSION, "private_cloud_secrets": {}}

        secrets_configuration = collect_missing_secrets(secrets_configuration, public)
        validate_secrets_configuration(secrets_configuration, stages)

        if mode in {"rotate", "update"}:
            secrets_configuration = collect_valid_changed_secrets(secrets_configuration, public, mode)
        if original_secrets is not None:
            reject_unsupported_secret_rotations(original_secrets, secrets_configuration)

        secrets_changed = original_secrets is None or secrets_configuration != original_secrets
        if not secrets_changed:
            TEMP_SECRET_FILE.unlink(missing_ok=True)

        vault_password = old_password or prompt_secret("Ansible Vault password")
        vault_password_changed = mode in {"update", "rotate"} and prompt_bool_for_vault_change()
        if vault_password_changed:
            new_password = prompt_secret("New Ansible Vault password")
        else:
            new_password = vault_password
        write_password_file(new_password)

        resolved = resolve_public_configuration(public)
        print(dump_yaml(redact_secrets({**resolved, **secrets_configuration})).rstrip())
        runtime = build_runtime_values(public, mode)
        atomic_write(TEMP_RUNTIME_FILE, dump_yaml(runtime), 0o600)
        if not prompt_bool("Allow Ansible to start", True):
            raise InstallerError("Ansible run was not confirmed")
        if mode == "create" and resume_intent is None:
            record_create_intent(public["private_cloud"]["storage"]["disks"])
        atomic_write(TEMP_PUBLIC_FILE, dump_yaml(public), 0o600)
        atomic_write(TEMP_RESOLVED_FILE, dump_yaml(resolved), 0o600)
        if secrets_changed:
            write_secret_file(secrets_configuration, stages)
            encrypt_secrets(TEMP_SECRET_FILE, TEMP_ENCRYPTED_FILE, VAULT_PASSWORD_FILE)
        else:
            atomic_write(TEMP_ENCRYPTED_FILE, SECRETS_CONFIGURATION.read_text(), 0o600)
            if vault_password_changed:
                rekey_secrets(TEMP_ENCRYPTED_FILE, OLD_VAULT_PASSWORD_FILE, VAULT_PASSWORD_FILE)
        if mode != "create":
            require_configuration_dataset()
            atomic_write(PUBLIC_CONFIGURATION, dump_yaml(public), 0o600)
            atomic_write(SECRETS_CONFIGURATION, TEMP_ENCRYPTED_FILE.read_text(), 0o600)
        run_playbook()
        boot_integrity = enroll_boot_integrity(resolved["private_cloud"]["boot_integrity"]) if stages["boot_integrity"] else None
        if boot_integrity is not None:
            print(f"boot_integrity: {boot_integrity}", file=sys.stderr)
        run_validation_playbook()
        clear_create_intent()
        result = {"status": "completed", "mode": mode, "playbook": str(PLAYBOOK)}
        if boot_integrity is not None:
            result["boot_integrity"] = boot_integrity
        return result


@contextmanager
def installer_lock() -> Iterator[None]:
    if LOCK_FILE.is_symlink():
        raise InstallerError(f"Unsafe symbolic-link lock file: {LOCK_FILE}")
    flags = os.O_RDWR | os.O_CREAT | getattr(os, "O_NOFOLLOW", 0)
    descriptor = os.open(LOCK_FILE, flags, 0o600)
    details = os.fstat(descriptor)
    if not stat.S_ISREG(details.st_mode) or details.st_uid != 0 or stat.S_IMODE(details.st_mode) != 0o600:
        os.close(descriptor)
        raise InstallerError("Installer lock must be a root-owned regular file with mode 0600")
    with os.fdopen(descriptor, "r+", encoding="utf-8") as lock:
        try:
            fcntl.flock(lock.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError as error:
            raise InstallerError("Another installer session is already running") from error
        try:
            yield
        finally:
            fcntl.flock(lock.fileno(), fcntl.LOCK_UN)


@contextmanager
def runtime_cleanup() -> Iterator[None]:
    try:
        yield
    finally:
        for path in (TEMP_SECRET_FILE, TEMP_PUBLIC_FILE, TEMP_RESOLVED_FILE, TEMP_ENCRYPTED_FILE, TEMP_RUNTIME_FILE, VAULT_PASSWORD_FILE, OLD_VAULT_PASSWORD_FILE, KUBECONFIG_FILE, LUKS_PASSPHRASE_FILE, LUKS_KEY_FILE):
            path.unlink(missing_ok=True)


def choose_mode(has_public: bool) -> str:
    default = "reapply" if has_public else "create"
    return prompt_choice("Configuration action", MODES, default)



def collect_public_configuration(existing: dict[str, Any] | None, mode: str) -> dict[str, Any]:
    if existing is not None and mode in {"reapply", "rotate"}:
        return existing
    source = existing or discovered_public_configuration()
    if mode == "update":
        sections = prompt_line("Sections to change (general, stages, storage, k0s, networking, media, postgres, meilisearch, tika, bleve, onlyoffice, opencloud, grist, manticore, redis_affine, affine, immich, stalwart, zabbix, logging, notifications, boot_integrity, backup)", "").split()
    else:
        sections = ["general", "stages", "storage", "k0s", "networking", "media", "postgres", "meilisearch", "tika", "bleve", "onlyoffice", "opencloud", "grist", "manticore", "redis_affine", "affine", "immich", "stalwart", "zabbix", "logging", "notifications", "boot_integrity", "backup"]
    result = _copy_mapping(source)
    cloud = result["private_cloud"]
    if "general" in sections:
        cloud["domain"] = prompt_line("Base domain for every service hostname", cloud["domain"] if existing is not None else None)
        cloud["admin_email"] = prompt_line("Administrator email for ACME and application administrators", cloud["admin_email"] if existing is not None else f"admin@{cloud['domain']}")
        cloud["timezone"] = prompt_line("Timezone", cloud["timezone"])
    stages = cloud["stages"]
    if "stages" in sections:
        for stage in stages:
            if existing is None or not stages[stage]:
                stages[stage] = prompt_bool(f"Enable {stage}", stages[stage])
    if "storage" in sections and cloud["stages"]["zfs"]:
        if mode == "create":
            discover_disks()
        existing_disks = [] if mode == "create" else cloud["storage"]["disks"]
        cloud["storage"]["disks"] = prompt_disks(existing_disks)
        cloud["storage"]["arc_max"] = prompt_line("ZFS ARC maximum RAM", cloud["storage"]["arc_max"])
    if "k0s" in sections:
        for key in ("config_quota", "images_quota", "ephemeral_quota", "host_reserve_ram"):
            cloud["k0s"][key] = prompt_line(f"k0s {key}", cloud["k0s"][key])
    if "networking" in sections:
        networking = cloud["networking"]
        for key in ("storage_size", "cloudflare_zone_id", "public_ip_url", "pod_cidr", "service_cidr", "cluster_dns_ip"):
            if existing is not None and key in IMMUTABLE_NETWORK_KEYS:
                continue
            networking[key] = prompt_line(f"Networking {key}", networking[key])
        lan = networking["lan"]
        lan["interface"] = prompt_line("LAN interface", lan["interface"])
        lan["address"] = prompt_line("Host LAN address with prefix length", lan["address"])
        lan["gateway"] = prompt_line("LAN gateway", lan["gateway"])
        networking["local_network_cidrs"] = prompt_line(
            "Local network CIDRs separated by spaces", " ".join(networking["local_network_cidrs"])
        ).split()
        amneziawg = networking["amneziawg"]
        for key in ("admin_username", "storage_size", "tunnel_cidr"):
            amneziawg[key] = prompt_line(f"AmneziaWG {key}", amneziawg[key])
        amneziawg["listen_port"] = prompt_int("AmneziaWG listen_port", amneziawg["listen_port"])
        access_count = prompt_int("AmneziaWG LAN rule count", len(amneziawg["lan_access"]))
        lan_access = []
        for index in range(access_count):
            access = amneziawg["lan_access"][index] if index < len(amneziawg["lan_access"]) else {"destination": "", "protocol": "TCP", "port": 443}
            lan_access.append({
                "destination": prompt_line(f"AmneziaWG LAN rule {index + 1} destination CIDR", access["destination"]),
                "protocol": prompt_choice(f"AmneziaWG LAN rule {index + 1} protocol", ("TCP", "UDP"), access["protocol"]),
                "port": prompt_int(f"AmneziaWG LAN rule {index + 1} port", access["port"]),
            })
        amneziawg["lan_access"] = lan_access
    if "media" in sections:
        media = cloud["media"]
        media["storage_size"] = prompt_line("Media storage_size", media["storage_size"])
        for service in media["max_ram"]:
            media["max_ram"][service] = prompt_line(f"Media {service} maximum RAM", media["max_ram"][service])
        for service in ("sonarr", "radarr"):
            media["quality_profiles"][service] = prompt_choice(
                f"{service.title()} quality profile",
                ("720p", "1080p", "2160p"),
                media["quality_profiles"][service],
            )
        languages = prompt_line("Bazarr subtitle languages as two-letter codes separated by commas", ", ".join(media["subtitle_languages"]))
        media["subtitle_languages"] = [value.strip().lower() for value in languages.split(",") if value.strip()]
        vpn = media["vpn"]
        for key in ("gateway_cluster_ip", "address", "peer_public_key", "dns"):
            vpn[key] = prompt_line(f"Media VPN {key}", vpn[key])
        for key in ("endpoint_port", "mtu", "persistent_keepalive"):
            vpn[key] = prompt_int(f"Media VPN {key}", vpn[key])
        vpn["forwarded_port"] = prompt_int(
            "Media VPN forwarded_port: the AirVPN port (Client Area, Ports) on which peers reach qBittorrent through the tunnel",
            vpn["forwarded_port"],
        )
        countries = prompt_line("AirVPN server countries separated by commas", ", ".join(vpn["server_countries"]))
        vpn["server_countries"] = [value.strip() for value in countries.split(",") if value.strip()]
        media["jellyfin_admin_username"] = prompt_line("Jellyfin administrator username", media["jellyfin_admin_username"])
    if "postgres" in sections:
        for key in ("volume_size", "max_ram"):
            cloud["postgres"][key] = prompt_line(f"PostgreSQL {key}", cloud["postgres"][key])
    if "meilisearch" in sections:
        for key in ("storage_size", "max_ram"):
            cloud["meilisearch"][key] = prompt_line(f"Meilisearch {key}", cloud["meilisearch"][key])
    if "tika" in sections:
        for key in ("storage_size", "max_ram"):
            cloud["tika"][key] = prompt_line(f"Tika {key}", cloud["tika"][key])
    if "bleve" in sections:
        cloud["bleve"]["storage_size"] = prompt_line("Bleve storage_size", cloud["bleve"]["storage_size"])
    if "onlyoffice" in sections:
        for key in ("storage_size", "max_ram"):
            cloud["onlyoffice"][key] = prompt_line(f"OnlyOffice {key}", cloud["onlyoffice"][key])
    if "opencloud" in sections:
        for key in ("storage_size", "max_ram"):
            cloud["opencloud"][key] = prompt_line(f"OpenCloud {key}", cloud["opencloud"][key])
    if "grist" in sections:
        for key in ("storage_size", "max_ram"):
            cloud["grist"][key] = prompt_line(f"Grist {key}", cloud["grist"][key])
    if "manticore" in sections:
        for key in ("storage_size", "max_ram"):
            cloud["manticore"][key] = prompt_line(f"Manticore {key}", cloud["manticore"][key])
    if "redis_affine" in sections:
        cloud["redis_affine"]["max_ram"] = prompt_line("Redis for AFFiNE max_ram", cloud["redis_affine"]["max_ram"])
    if "affine" in sections:
        for key in ("storage_size", "max_ram"):
            cloud["affine"][key] = prompt_line(f"AFFiNE {key}", cloud["affine"][key])
    if "immich" in sections:
        for key in ("storage_size", "max_ram", "machine_learning_max_ram", "machine_learning_accelerator", "valkey_max_ram"):
            cloud["immich"][key] = prompt_line(f"Immich {key}", cloud["immich"][key])
    if "stalwart" in sections:
        for key in ("storage_size", "max_ram", "admin_username", "mailbox_username", "relay_host", "relay_username"):
            cloud["stalwart"][key] = prompt_line(f"Stalwart {key}", cloud["stalwart"][key])
        cloud["stalwart"]["relay_port"] = prompt_int("Stalwart relay_port", cloud["stalwart"]["relay_port"])
        cloud["stalwart"]["relay_implicit_tls"] = prompt_bool("Stalwart relay_implicit_tls", cloud["stalwart"]["relay_implicit_tls"])
    if "logging" in sections:
        for key in cloud["logging"]:
            prompt = prompt_int if key == "retention_days" else prompt_line
            cloud["logging"][key] = prompt(f"Logging {key}", cloud["logging"][key])
    if "notifications" in sections:
        cloud["notifications"]["from_address"] = prompt_line("Alert sender address for mail delivered locally to Stalwart", cloud["notifications"]["from_address"])
    if "boot_integrity" in sections:
        boot = cloud["boot_integrity"]
        pcrs = prompt_line("Boot integrity extra PCRs separated by spaces (1 and 5 only; 1 binds firmware settings and is the default)", " ".join(str(value) for value in boot["extra_pcrs"])).split()
        boot["extra_pcrs"] = [int(value) if value.isdigit() else value for value in pcrs]
        boot["extra_drivers"] = prompt_line("Boot integrity extra initrd drivers separated by spaces", " ".join(boot["extra_drivers"])).split()
    if "zabbix" in sections:
        for key in ("storage_size", "admin_username"):
            cloud["zabbix"][key] = prompt_line(f"Zabbix {key}", cloud["zabbix"][key])
    if "backup" in sections:
        cloud["backup"]["listen_port"] = prompt_int("Backup zrepl listen_port on the host LAN address for the backup server peer", cloud["backup"]["listen_port"])
    return result


def collect_valid_public_configuration(existing: dict[str, Any] | None, mode: str) -> dict[str, Any]:
    while True:
        candidate = collect_public_configuration(existing, mode)
        try:
            validate_public_configuration(candidate)
            if existing is not None:
                reject_immutable_changes(existing, candidate)
            return candidate
        except InstallerError as error:
            print(f"Invalid configuration: {error}", file=sys.stderr)


def collect_valid_changed_secrets(configuration: dict[str, Any], public: dict[str, Any], mode: str) -> dict[str, Any]:
    stages = public["private_cloud"]["stages"]
    while True:
        candidate = rotate_secrets(configuration, stages) if mode == "rotate" else update_secrets(configuration, stages)
        try:
            validate_secrets_configuration(candidate, stages)
            return candidate
        except InstallerError as error:
            print(f"Invalid secret configuration: {error}", file=sys.stderr)


def discovered_public_configuration() -> dict[str, Any]:
    if not EXAMPLE_CONFIGURATION.is_file():
        raise InstallerError(f"Missing example configuration: {EXAMPLE_CONFIGURATION}")
    configuration = load_yaml(EXAMPLE_CONFIGURATION)
    cloud = configuration["private_cloud"]
    networking = cloud["networking"]
    cloud["timezone"] = discover_timezone()
    networking["amneziawg"]["lan_access"] = []
    lan = discover_lan()
    if lan is not None:
        networking["lan"] = lan
        networking["local_network_cidrs"] = [str(ipaddress.IPv4Interface(lan["address"]).network)]
    return configuration


def collect_missing_secrets(configuration: dict[str, Any], public: dict[str, Any]) -> dict[str, Any]:
    result = _copy_mapping(configuration)
    secrets_root = result["private_cloud_secrets"]
    stages = public["private_cloud"]["stages"]
    prompts = {
        ("storage", "encryption_passphrase"): "ZFS encryption passphrase",
        ("postgres", "admin_password"): "PostgreSQL administrator password (at least 16 characters)",
        ("meilisearch", "master_key"): "Meilisearch master key",
        ("onlyoffice", "jwt_secret"): "OnlyOffice JWT secret",
        ("opencloud", "admin_password"): "OpenCloud administrator password (at least 16 characters)",
        ("opencloud", "wopi_secret"): "OpenCloud WOPI secret",
        ("grist", "database_password"): "Grist database password",
        ("grist", "session_secret"): "Grist session secret",
        ("grist", "boot_key"): "Grist boot key",
        ("grist", "oidc_client_secret"): "Grist OIDC client secret",
        ("grist", "oidc_cookie_secret"): "Grist OIDC cookie secret",
        ("affine", "database_password"): "AFFiNE database password",
        ("affine", "oidc_client_secret"): "AFFiNE OIDC client secret",
        ("affine", "admin_password"): "AFFiNE administrator password (16 to 32 characters)",
        ("immich", "database_password"): "Immich database password",
        ("immich", "oidc_client_secret"): "Immich OIDC client secret",
        ("immich", "admin_password"): "Immich administrator password (at least 16 characters)",
        ("stalwart", "database_password"): "Stalwart database password",
        ("stalwart", "admin_password"): "Stalwart administrator password (at least 16 characters)",
        ("stalwart", "mailbox_password"): "Stalwart mailbox password (at least 16 characters)",
        ("stalwart", "relay_password"): "inbox.eu SMTP password",
        ("stalwart", "certificate_dns_api_token"): "Stalwart Cloudflare certificate DNS API token",
        ("logging", "admin_password"): "OpenObserve administrator password (at least 32 characters)",
        ("zabbix", "database_password"): "Zabbix database password",
        ("zabbix", "admin_password"): "Zabbix administrator password (at least 16 characters)",
        ("zabbix", "agent_psk"): "Zabbix agent PSK (64 lowercase hexadecimal characters)",
        ("networking", "cloudflare_api_token"): "Cloudflare ACME DNS API token",
        ("networking", "cloudflare_ddns_api_token"): "Cloudflare DDNS API token",
        ("networking", "amneziawg_admin_password"): "AmneziaWG UI administrator password (at least 16 characters)",
        ("media", "wireguard_private_key"): "AirVPN WireGuard private key",
        ("media", "wireguard_preshared_key"): "AirVPN WireGuard preshared key",
        ("media", "proxy_password"): "Media VPN proxy password",
        ("media", "qbittorrent_password"): "qBittorrent WebUI password (at least 16 characters)",
        ("media", "jellyfin_admin_password"): "Jellyfin administrator password (at least 16 characters)",
    }
    for section, keys in SECRET_SCHEMAS.items():
        if not stages[SECRET_STAGES[section]]:
            continue
        section_values = secrets_root.setdefault(section, {})
        for key in sorted(keys):
            if key not in section_values:
                section_values[key] = prompt_new_secret(section, key, prompts[(section, key)])
    return result


def update_secrets(configuration: dict[str, Any], stages: dict[str, bool]) -> dict[str, Any]:
    result = _copy_mapping(configuration)
    for section, key in (
        ("meilisearch", "master_key"),
        ("stalwart", "database_password"),
        ("stalwart", "admin_password"),
        ("stalwart", "mailbox_password"),
        ("stalwart", "relay_password"),
        ("stalwart", "certificate_dns_api_token"),
        ("onlyoffice", "jwt_secret"),
        ("opencloud", "wopi_secret"),
        ("grist", "database_password"),
        ("grist", "session_secret"),
        ("grist", "boot_key"),
        ("grist", "oidc_cookie_secret"),
        ("affine", "database_password"),
        ("immich", "database_password"),
        ("zabbix", "database_password"),
        ("zabbix", "agent_psk"),
        ("networking", "cloudflare_api_token"),
        ("networking", "cloudflare_ddns_api_token"),
        ("media", "wireguard_private_key"),
        ("media", "wireguard_preshared_key"),
        ("media", "proxy_password"),
        ("media", "qbittorrent_password"),
    ):
        if stages[SECRET_STAGES[section]] and prompt_bool(f"Change {section}.{key}", False):
            result["private_cloud_secrets"][section][key] = prompt_new_secret(section, key, f"New {section}.{key}")
    return result


def rotate_secrets(configuration: dict[str, Any], stages: dict[str, bool]) -> dict[str, Any]:
    result = _copy_mapping(configuration)
    names = "meilisearch stalwart_database stalwart_admin mailbox relay stalwart_dns onlyoffice opencloud_wopi grist_database grist_session grist_boot grist_oidc_cookie affine_database immich_database zabbix_database zabbix_agent_psk cloudflare_acme cloudflare_ddns wireguard_private_key wireguard_preshared_key media_proxy qbittorrent"
    selected = prompt_line(f"Secrets to rotate ({names})", "all").split()
    supported = {"all", *names.split()}
    if set(selected) - supported:
        raise InstallerError("Unsupported credential rotation requested")
    if "all" in selected:
        selected = names.split()
    mapping = {
        "meilisearch": ("meilisearch", "master_key"),
        "stalwart_database": ("stalwart", "database_password"),
        "stalwart_admin": ("stalwart", "admin_password"),
        "mailbox": ("stalwart", "mailbox_password"),
        "relay": ("stalwart", "relay_password"),
        "stalwart_dns": ("stalwart", "certificate_dns_api_token"),
        "zabbix_database": ("zabbix", "database_password"),
        "zabbix_agent_psk": ("zabbix", "agent_psk"),
        "onlyoffice": ("onlyoffice", "jwt_secret"),
        "opencloud_wopi": ("opencloud", "wopi_secret"),
        "grist_database": ("grist", "database_password"),
        "grist_session": ("grist", "session_secret"),
        "grist_boot": ("grist", "boot_key"),
        "grist_oidc_cookie": ("grist", "oidc_cookie_secret"),
        "affine_database": ("affine", "database_password"),
        "immich_database": ("immich", "database_password"),
        "cloudflare_acme": ("networking", "cloudflare_api_token"),
        "cloudflare_ddns": ("networking", "cloudflare_ddns_api_token"),
        "wireguard_private_key": ("media", "wireguard_private_key"),
        "wireguard_preshared_key": ("media", "wireguard_preshared_key"),
        "media_proxy": ("media", "proxy_password"),
        "qbittorrent": ("media", "qbittorrent_password"),
    }
    for name in selected:
        if name in mapping:
            section, key = mapping[name]
            if stages[SECRET_STAGES[section]]:
                result["private_cloud_secrets"][section][key] = prompt_new_secret(section, key, f"New {section}.{key}")
    return result


def prompt_new_secret(section: str, key: str, label: str) -> str:
    generated = generate_secret(section, key)
    while True:
        value = prompt_secret(label, generated=generated, reveal=(section, key) in ADMIN_PASSWORDS)
        try:
            validate_secret_value(section, key, value)
            return value
        except InstallerError as error:
            print(f"Invalid value: {error}", file=sys.stderr)


def reject_unsupported_secret_rotations(previous: dict[str, Any], candidate: dict[str, Any]) -> None:
    unsupported = (
        ("logging", "admin_password"),
        ("storage", "encryption_passphrase"),
        ("postgres", "admin_password"),
        ("zabbix", "admin_password"),
        ("grist", "oidc_client_secret"),
        ("affine", "oidc_client_secret"),
        ("immich", "oidc_client_secret"),
        ("immich", "admin_password"),
        ("affine", "admin_password"),
        ("media", "jellyfin_admin_password"),
        ("networking", "amneziawg_admin_password"),
    )
    changed = [
        f"{section}.{key}"
        for section, key in unsupported
        if key in previous.get("private_cloud_secrets", {}).get(section, {})
        and previous["private_cloud_secrets"][section][key] != candidate["private_cloud_secrets"][section][key]
    ]
    if changed:
        raise InstallerError(f"Unsupported credential rotation requested: {', '.join(changed)}")


def prompt_bool(prompt: str, default: bool) -> bool:
    answer = prompt_line(prompt, "yes" if default else "no").strip().lower()
    while answer not in {"yes", "no", "y", "n"}:
        answer = prompt_line(prompt, "yes" if default else "no").strip().lower()
    return answer in {"yes", "y"}


def prompt_bool_for_vault_change() -> bool:
    return prompt_bool("Change the Ansible Vault password", False)


def discover_disks() -> list[str]:
    result = run_command(["lsblk", "--json", "--bytes", "--paths", "--output", "PATH,TYPE,SIZE,MODEL"]).stdout
    try:
        devices = __import__("json").loads(result).get("blockdevices", [])
    except ValueError as error:
        raise InstallerError("lsblk returned invalid JSON") from error
    paths = []
    for device in devices:
        path = str(device.get("path", ""))
        if device.get("type") == "disk":
            stable = stable_disk_id(path)
            if stable:
                print(f"{stable} ({device.get('model') or 'unknown'}, {device.get('size') or 0} bytes)")
                paths.append(stable)
    if len(paths) < 2:
        raise InstallerError("RAIDZ1 needs at least two stable whole disks")
    return paths


def stable_disk_id(path: str) -> str | None:
    target = Path(os.path.realpath(path))
    for directory in (Path("/dev/disk/by-id"), Path("/dev/disk/by-path")):
        if not directory.is_dir():
            continue
        choices = [entry for entry in directory.iterdir() if entry.is_symlink() and "-part" not in entry.name and Path(os.path.realpath(entry)) == target]
        if choices:
            return str(sorted(choices, key=lambda item: item.name)[0])
    return None


def prompt_disks(existing: list[str]) -> list[str]:
    default = " ".join(existing) if existing else None
    value = prompt_line("Stable disk IDs separated by spaces", default)
    return value.split()


def build_runtime_values(public: dict[str, Any], mode: str) -> dict[str, Any]:
    runtime: dict[str, Any] = {"private_cloud_runtime": {"initial_install": False}}
    if public["private_cloud"]["stages"]["zfs"] and not pool_exists():
        require_commands(["lsblk"])
        confirmation = prompt_line(f"Type CREATE {POOL_NAME} to approve disk erasure")
        if confirmation != f"CREATE {POOL_NAME}":
            raise InstallerError("Confirmation did not match; no changes made")
        runtime["private_cloud_runtime"].update({"initial_install": True, "storage_create_confirmation": confirmation})
    return runtime


def run_playbook() -> None:
    live_log = RUNTIME_DIRECTORY / "install-live.log"
    atomic_write(live_log, "", 0o600)
    run_command([
        "ansible-playbook",
        "-i", str(INVENTORY),
        str(PLAYBOOK),
        "--extra-vars", f"@{TEMP_RESOLVED_FILE}",
        "--extra-vars", f"@{TEMP_ENCRYPTED_FILE}",
        "--extra-vars", f"@{TEMP_RUNTIME_FILE}",
        "--vault-password-file", str(VAULT_PASSWORD_FILE),
    ], environment={"ANSIBLE_CONFIG": str(ANSIBLE_CONFIG), "ANSIBLE_LOG_PATH": str(live_log)}, stage="ansible-playbook")


def run_validation_playbook() -> None:
    live_log = RUNTIME_DIRECTORY / "validation-live.log"
    atomic_write(live_log, "", 0o600)
    run_command([
        "ansible-playbook",
        "-i", str(INVENTORY),
        str(VALIDATION_PLAYBOOK),
        "--extra-vars", f"@{TEMP_RESOLVED_FILE}",
        "--extra-vars", f"@{SECRETS_CONFIGURATION}",
        "--vault-password-file", str(VAULT_PASSWORD_FILE),
    ], environment={"ANSIBLE_CONFIG": str(ANSIBLE_CONFIG), "ANSIBLE_LOG_PATH": str(live_log)}, stage="validation")


def _copy_mapping(value: dict[str, Any]) -> dict[str, Any]:
    import copy
    return copy.deepcopy(value)


if __name__ == "__main__":
    raise SystemExit(main())

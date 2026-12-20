# Operations

Repository configuration installs OpenObserve, Alloy, Zabbix monitoring, and optional email notifications. This runbook does not prove a live deployment, email delivery, or external reachability.

## Monitoring

Open Zabbix at `monitor.<domain>` and review **Monitoring → Problems** for `private-cloud-zabbix`.

| View | Critical checks | Response |
| --- | --- | --- |
| Private cloud → Overview | Problems, CPU, memory, pool capacity, and host graphs. | Start every check here. |
| Private cloud → Dataset capacity | Quota utilization and current leaf allocation. | Investigate at 80%; act before 90%. |
| Private cloud → Disks | SMART temperature, power-on hours, and disk utilization. | Investigate rising temperatures and saturated disks. |
| Private cloud → Workloads | Memory, CPU cores, and container restarts per Kubernetes workload. | Investigate steady memory growth and repeated restarts. |
| Latest data → ZFS pool | Usage, online state, permanent errors, and read/write/checksum errors. | Prioritize degraded storage, permanent errors, and 90% usage. |
| Latest data → Linux | CPU, available RAM, swap, disk latency, and filesystem space. | Investigate sustained saturation and growing pressure. |
| Latest data → SMART | Health, temperature, and media errors. | Investigate failing health and rising errors. |
| Latest data → Memory ECC | Corrected and uncorrected errors. | Prioritize uncorrected errors and repeated corrections. |
| Latest data → ZFS scrub | Last completion, repaired bytes, and remaining errors. | Investigate failures or no completed scrub for 40 days. |
| Latest data → ZFS snapshots | Retained bytes, oldest age, and collector errors. | Check growth and age against the chosen retention schedule. |
| Latest data → ZFS backup | Newest zrepl snapshot age, last backup server pull age, and datasets never pulled. | Check `zrepl status` on the host and the backup server. |
| Alloy health | Collector availability, metrics availability, retries, and dropped entries. | Investigate unhealthy collection and delivery pressure. |
| Certificate health | HTTPS and SMTP certificate validity and days remaining. | Investigate at 21 days; act urgently at 7 days. |

- Check timestamps and unsupported items when metrics disappear.
- Use ZFS quota utilization rather than advertised 10Ti PV capacity.
- Watch PostgreSQL growth because applications share its dataset.
- Check all enabled datasets because the capacity widget displays only the top seven.

Run the collectors and agent keys by hand when Zabbix shows no data:

```bash
sudo -u zabbix /usr/local/libexec/zabbix/zfs-collector.py --inventory /etc/zabbix/private-cloud-datasets.json metrics | python3 -m json.tool
sudo -u zabbix /usr/local/libexec/zabbix/zfs-collector.py --inventory /etc/zabbix/private-cloud-datasets.json snapshots | python3 -m json.tool
sudo -u zabbix /usr/local/libexec/zabbix/zfs-collector.py --inventory /etc/zabbix/private-cloud-datasets.json backup | python3 -m json.tool
sudo -u zabbix /usr/local/libexec/zabbix/memory-ecc-collector.py | python3 -m json.tool
sudo -u zabbix /usr/local/libexec/zabbix/kubernetes-collector.py /etc/zabbix/private-cloud-kubernetes.json | python3 -m json.tool
sudo -u zabbix sudo -n /usr/local/libexec/zabbix/boot-integrity-collector.py | python3 -m json.tool
sudo zabbix_agent2 -t zfs.metrics
sudo zabbix_agent2 -t zfs.snapshots
sudo zabbix_agent2 -t zfs.backup
sudo zabbix_agent2 -t memory.ecc.metrics
sudo zabbix_agent2 -t kubernetes.workloads
sudo zabbix_agent2 -t boot.integrity.metrics
sudo zabbix_agent2 -t smart.disk.discovery
```

## Incidents and logs

- Check pod readiness, restarts, and events when an application fails.
- In OpenObserve, select the `logs` stream and filter by service, container, level, and incident time.
- Include surrounding messages when investigating a warning or error.
- Correlate failures with resource pressure, deployments, and dependency outages.
- Include qBittorrent's `file-logs` container when inspecting its application messages.
- Filter host collector errors by private-cloud-zabbix-* service names in OpenObserve.
- Filter Zabbix Agent journal logs by the zabbix-agent2.service service name.
- Filter sudo, su, login, and SSH authentication events by the host-auth service name.
- Filter firewall unit and kernel firewall messages by the private-cloud-firewall.service and kernel service names.
- Check Jellyfin FFmpeg diagnostics under `/config/log` for transcoding failures.
- Treat unclassified logs as evidence for investigation even when no log alert fires.
- Search historical logs after an outage because delayed entries outside the five-minute alert window do not trigger log alerts.

```bash
sudo k0s kubectl get pods -A
sudo k0s kubectl top pods -A --sort-by=memory
sudo k0s kubectl get events -A --sort-by=.metadata.creationTimestamp
sudo k0s kubectl logs -n private-cloud statefulset/stalwart --since=1h --tail=500
sudo k0s kubectl logs -n edge deployment/traefik --since=1h --tail=500
sudo k0s kubectl logs -n media deployment/qbittorrent -c file-logs --since=1h --tail=500
sudo k0s kubectl logs -n media deployment/jellyfin -c jellyfin --since=1h --tail=500
sudo journalctl -u k0scontroller.service --since='1 hour ago'
```

Use `kubectl logs --previous` with the affected pod and container after a crash.

- Investigate Alloy retries, rejected entries, dropped logs, and missing heartbeats.
- Check missing-heartbeat alerts in OpenObserve and Alloy health in Zabbix.
- Inspect OpenObserve query, ingestion, and notification failures directly through its logs and interface.
- Confirm OpenObserve removes expired data after the 14-day retention period.
- Check OpenObserve and Alloy quotas before storage or buffers fill.
- Check the ephemeral kubelet quota because CRI logs use `/tank/secure/k0s/kubelet/logs`.
- Check the host heartbeat before treating a quiet log stream as healthy.
- Check Alloy source positions and write-ahead-log growth before the Alloy quota fills.
- Confirm collection resumes after an Alloy restart or an OpenObserve outage.
- Treat OpenObserve state and log history as disposable no-backup data.
- Check container rotation, host journal limits, qBittorrent and OnlyOffice rotation, and FFmpeg pruning separately.

## Accounts and sign-in

Stalwart accounts are the shared login for OpenCloud, Grist, AFFiNE, and Immich. Jellyfin, Zabbix, OpenObserve, the arr applications, and the AmneziaWG UI keep their own logins.

- Create, suspend, and delete accounts in the Stalwart administration at `https://<stalwart-hostname>/admin/`.
- Give each person one Stalwart account; its address is their identity in every connected application.
- A new account can sign in to every connected application; the first sign-in creates the application account.
- The managed mailbox account is the administrator of OpenCloud, Grist, AFFiNE, and Immich.
- Grant administrator rights and sharing to other users inside each application.
- Add new Grist users to the team site under Manage team; non-members see Access denied.
- Check discovery at `https://<stalwart-hostname>/.well-known/openid-configuration` after changes.
- Reapply to update OAuth client registrations and callback hostnames.
- Restore Stalwart, OpenCloud, and the application datasets from the same recovery point.
- Restore the public configuration and Vault ciphertext from the same recovery point.
- Restore and mount `tank/secure/backup/private-cloud-config` before reapplying.
- OIDC client secrets are not rotatable through the installer.
- The Immich, AFFiNE, Jellyfin, and AmneziaWG UI administrator passwords are bootstrap credentials and are not rotatable.
- Change those passwords inside each application after the installer claims the instance.
- Rotatable groups cover enabled service database passwords, mail credentials, Cloudflare tokens, and the AirVPN WireGuard keys.
- Rotate the AmneziaWG server key in the wg-easy UI, then reissue every client configuration.
- The OpenCloud WOPI secret, Grist cookie secret, and Zabbix agent PSK are also rotatable.
- A PSK rotation updates the Zabbix host object and restarts the agent on the same run.
- PostgreSQL, Zabbix, and OpenObserve administrator passwords and the ZFS passphrase are not rotatable.

Stalwart 0.16 has no enabled flag on accounts. Manage them with `stalwart-cli` against `https://<stalwart-hostname>`, authenticating with the administrator through `STALWART_USER` and `STALWART_PASSWORD`:

```bash
stalwart-cli query Account --where name=<username>
stalwart-cli update Account <id> --field 'permissions={"@type":"Merge","disabledPermissions":{"authenticate":true,"authenticateWithAlias":true}}'
stalwart-cli update Account <id> --field 'permissions={"@type":"Inherit"}'
stalwart-cli delete Account --ids <id>
```

The commands find, suspend, resume, and delete an account. Suspension keeps the mailbox and ends sign-in to every connected application.

## Media VPN

- Generate a new AirVPN WireGuard configuration in the Client Area when rotating keys or changing server.
- Rotate `wireguard_private_key` and `wireguard_preshared_key` together through the installer `rotate` mode.
- Update `media.vpn` endpoint, port, peer public key, and address through `update` mode when the server changes.
- The Secret revision annotation restarts the gateway pod on the next run.
- Check the tunnel with `sudo k0s kubectl exec -n media deployment/media-vpn -c wireguard -- ip -4 address show dev wg0`.
- Run Settings, Indexers, Test All in Sonarr and Radarr after a tunnel outage to clear their indexer backoff.
- Turn the VPN gateway and guarded applications on or off at `https://media-switch.<domain>` from the LAN or VPN.

## Account deletion

Account deletion is manual in each application; OIDC does not synchronize account or data deletion.

- Suspend the Stalwart account first; it ends sign-in to OpenCloud, Grist, AFFiNE, and Immich.
- Disable the user in each application with its own login.
- Revoke their sessions, API keys, and refresh tokens through each application's supported controls.
- Delete their accounts and user-owned data in each application.
- Remove owned documents, workspaces, attachments, and media explicitly when account deletion leaves them behind.
- Preserve resources owned by other users while removing the deleted user's memberships.
- Confirm asynchronous data deletion completes before closing the task.
- Delete the Stalwart account after downstream cleanup.

### Application cleanup

| Application | Disable while preserving data | Delete account and revoke credentials |
| --- | --- | --- |
| OpenCloud | Suspend the Stalwart account, or disable the user in the admin area. | Remove owned spaces and files, shares, app passwords, and sessions before deleting the user. |
| Grist | Suspend the Stalwart account and remove site access. | Delete owned documents, remove memberships, and delete the Grist account after resolving ownership. |
| AFFiNE | Suspend the Stalwart account and remove workspace access. | Delete owned workspaces and attachments, revoke sessions and tokens, and delete the AFFiNE account. |
| Immich | Suspend the Stalwart account and revoke active sessions. | Revoke API keys and devices, delete the user in Administration, and confirm the queued library deletion completes. |
| Stalwart | Deny authentication permissions while retaining mailbox data; this ends sign-in everywhere. | Revoke app passwords and API keys, delete the account and aliases, and confirm mail and blob cleanup completes. |
| Jellyfin | Disable the user in the dashboard. | Revoke devices, sessions, and applicable API keys, then delete the user while preserving the shared media library. |
| ARR, Zabbix, OpenObserve | Disable or remove access through native controls. | Revoke native credentials and tokens and remove personal resources through each service's controls. |
| AmneziaWG | Disable the client in the UI. | Delete the client in the UI to revoke its key. |

- Remove shared resources owned by the deleted user after identifying their owner.
- Preserve resources owned by other users and remove only the departing user's access.
- Record native permissions before temporarily suspending a Stalwart mailbox.
- Confirm browser, mobile, API, refresh-token, and WebSocket access is revoked.
- Validate each application's cleanup behavior on the deployed version.

## Certificates and mail

Traefik renews HTTPS certificates automatically; Stalwart renews its SMTP STARTTLS certificate independently through Cloudflare DNS-01.

| Weekly check | What to inspect |
| --- | --- |
| Traefik HTTPS | Expiry and hostname validity on each application hostname at TCP 443. |
| Renewal logs | ACME failures, DNS challenge errors, and rejected Cloudflare tokens. |
| Mail delivery | Delivery queues, relay failures, forwarding failures, and rejected recipients. |

- Investigate certificates with fewer than 21 days remaining and no successful renewal.
- Treat fewer than 7 days remaining as urgent.
- Check the affected service's Cloudflare token and outbound connectivity after renewal failures.
- Check SMTP separately because the mail website presents Traefik's certificate.
- Zabbix certificate checks run whenever the Zabbix Agent stage is enabled, independently of logging.

## Email alerts

When notifications are enabled, Zabbix tracks metric alerts as problems and sends Warning-or-higher problems, recoveries, and daily reminders. OpenObserve evaluates recognized warning, error, and critical logs every minute and sends throttled event notifications without recovery or reminder emails. A single matching log entry can trigger an alert.

Media apps other than Jellyfin send no email: their logs skip the OpenObserve rules and their workloads have no Zabbix restart trigger. Search the `logs` stream for `namespace = 'media'` to review them.

Each OpenObserve rule suppresses repeated notifications for sixty minutes across all services. OpenObserve 0.90.3 has no per-service throttling outside its enterprise deduplication, so one noisy service can hide a new failure in another service for that hour. Search the `logs` stream after any alert to review every service in the window.

The missing-heartbeat rule runs an SQL aggregate over the last five minutes and returns a row only when the heartbeat count is zero. OpenObserve sends no notification for a query with no rows, so this form is required.

Alerts go directly to Stalwart's internal SMTP listener on TCP 2525 without TLS or authentication. Network policies permit OpenObserve and Zabbix to reach this listener, and anonymous external relaying remains disabled. Global validation sends a test message over this path and confirms its arrival in the Stalwart mailbox over JMAP.

OpenObserve excludes its own logs from severity alerts, and Zabbix does not probe its application health or search API. OpenObserve outages and notification failures require direct inspection or independent monitoring.

| Check | Where to investigate |
| --- | --- |
| Missing Zabbix email | Reports → Action log, trigger actions, SMTP media, recipient permissions, and severity selection. |
| Missing OpenObserve email | Alert state, destination, sixty-minute silence period, SMTP settings, and OpenObserve logs. |
| Missing Zabbix agent data | PSK file ownership and mode, host PSK identity, and the Zabbix Agent journal. |
| Email accepted but absent from inbox | Internal SMTP service, network policies, and Stalwart delivery or filtering logs. |
| Repeated log alerts | OpenObserve query, affected service, and dependency logs. |

- Verify warning and recovery delivery after changing rules, credentials, or routing.
- Confirm delivery in the inbox rather than relying on SMTP acceptance.
- Check that maintenance silences expire as intended.
- Use dashboard checks during mail failures because Stalwart cannot report its own complete outage.
- Use independent monitoring for host, Internet, or mailbox outages.

## Recovery

The `backup` stage snapshots `tank/secure/backup` and the backup server pulls it; [BACKUP.md](BACKUP.md) describes the design. Independent outage monitoring is not configured by this repository. Sonarr, Radarr, Prowlarr, qBittorrent, and the shared media library use `no-backup` datasets and are outside backup scope.

- Watch the Zabbix backup triggers for stale snapshots and stale pulls.
- Keep the ZFS passphrase and the Vault password in a password manager off this host and apart from the backups.
- Periodically restore onto spare disks and record the result.
- After reboot, confirm datasets are mounted, pods are ready, and monitoring has resumed.
- Back up the Manticore dataset and review its release notes before changing the pinned image.

Check zrepl on the host and on the backup server:

```bash
sudo zrepl status
sudo journalctl -t zrepl -b
```

## Restore from backup

A restore rebuilds the host, receives the backup branch from the backup server, and reapplies the stored configuration. AmneziaWG runs on the restored host, so the backup server needs another SSH path to it during the restore.

- Have the ZFS passphrase and the Vault password from the password manager.
- Connect the backup server to the host LAN or through a temporary tunnel.
- Install Ubuntu as in [SETUP.md](SETUP.md) with the same hostname and LAN address.
- Run the installer in `create` mode with only the `zfs` stage enabled.
- Enter the stored ZFS passphrase when prompted; any Vault password works because the restore replaces it.
- Set the backup server address and its receive root on the host:

```bash
BACKUP=root@backup-server
SOURCE=backup/private-cloud
```

- Pick the newest snapshot name that every dataset has:

```bash
DATASETS=$(ssh "$BACKUP" zfs list -H -o name -r "$SOURCE/tank/secure/backup" | wc -l)
SNAPSHOT=$(ssh "$BACKUP" zfs list -H -o name -t snapshot -r "$SOURCE/tank/secure/backup" \
  | cut -d@ -f2 | sort | uniq -c | awk -v n="$DATASETS" '$1 == n {print $2}' | tail -n 1)
echo "$SNAPSHOT"
```

- Replace the empty backup branch with one raw stream per dataset, parents first; the loop stops at the first failure:

```bash
sudo zfs destroy -r tank/secure/backup
(set -eo pipefail
for dataset in $(ssh "$BACKUP" zfs list -H -o name -r "$SOURCE/tank/secure/backup"); do
  ssh "$BACKUP" zfs send -w "$dataset@$SNAPSHOT" | sudo zfs receive -u "${dataset#"$SOURCE"/}"
done)
```

- Destroy backup server snapshots newer than `$SNAPSHOT` so incremental pulls resume from it:

```bash
ssh "$BACKUP" zfs list -H -o name -t snapshot -r "$SOURCE/tank/secure/backup" \
  | awk -F@ -v s="$SNAPSHOT" '$2 > s' | xargs -r -n 1 ssh "$BACKUP" zfs destroy
```

- Load each received encryption root with the passphrase file and make it inherit the `tank/secure` key:

```bash
for root in $(sudo zfs list -H -o name,encryptionroot -r tank/secure/backup | awk '$1 == $2 {print $1}'); do
  sudo zfs load-key -L file:///etc/zfs/keys/tank-secure.key "$root"
  sudo zfs change-key -i "$root"
done
```

- Restore the k0s data directory mountpoint and mount everything:

```bash
sudo zfs set mountpoint=/tank/secure/k0s tank/secure/backup/k0s/config
sudo zfs mount -a
sudo ls -l /tank/secure/backup/private-cloud-config
```

- Expect `private-cloud.yml` and `private-cloud.secrets.yml` in the listing.
- Run the installer in `reapply` mode with the stored Vault password.
- Continue with [Enable the stage](SETUP.md#enable-the-stage) and [Enroll the unlock](SETUP.md#enroll-the-unlock) from the UKI copy step when the stored configuration enables `boot_integrity`.
- Expect container images to download again and the `no-backup` datasets to start empty.
- Redo the Prowlarr indexer and subtitle provider steps in [SETUP.md](SETUP.md).
- Run the installer `validate` action.
- Confirm the next backup server pull succeeds and the Zabbix backup problems clear.
- Rename the receive root on the backup server if incremental pulls fail after the restore, so zrepl pulls a fresh full copy:

```bash
sudo zfs rename backup/private-cloud backup/private-cloud-before-restore
sudo zfs create -o canmount=off backup/private-cloud
```

- Destroy the renamed copy after the fresh pull completes.

## Package updates

- Unattended upgrades are off, and snaps hold their auto-refresh indefinitely.
- Install package updates by hand:

```bash
sudo apt update && sudo apt upgrade
sudo snap refresh
```

- Follow the boot integrity steps below when the stage is enabled.

## Boot integrity updates

- Hold kernel, firmware, and boot-chain packages until a maintenance visit.
- Treat a firmware setup change like a boot-chain update, because PCR 1 is bound.
- Stop the tripwire before attaching a keyboard to a running armed host.
- Run the installer after package updates to build the new unsigned UKI.
- Sign the UKI on the workstation and copy it to `signed.efi` in the build directory.
- Rerun the installer to install the signed UKI.
- Expect the first reboot to wipe the unlock and ask for the LUKS recovery passphrase.
- Log in with the administrator password and unplug external USB devices except a USB system disk.
- Re-enroll the unlock as described below.

### Re-enroll the unlock

- Re-enroll after a wipe, a boot-chain update, a firmware setup change, or a moved host.
- Unplug every external USB device, including the keyboard, except a USB system disk.
- Wipe a key that is still armed first, for example after a `wipe-failed:` result:

```bash
sudo /usr/local/libexec/private-cloud/tripwire.py wipe
```

- Run the installer in `reapply` mode; it enrolls only when the unlock is not armed:

```bash
sudo python3 ansible/install.py
```

- Review the gateway MAC and the USB and PCI device list it prints before confirming.
- Enter the LUKS recovery passphrase when prompted.
- Expect `boot_integrity: enrolled; reboot to verify the unattended unlock` in the result.
- Reboot, confirm the host unlocks without input, and run the installer `validate` action.

### Recovery

- A wiped host boots without checks and waits for the recovery passphrase.
- A host that powers off after boot lost the router for more than 2 minutes and wiped its unlock.
- Power the router on first, then the host, before re-enrolling after a long outage.
- A moved or stolen-and-recovered host needs the same re-enrollment.
- Read `journalctl -b -t private-cloud-tpm` for the wipe reason of the last boot.
- Treat a `wipe-failed:` unlock result as a live key and re-enroll before leaving the host.
- Read `/var/lib/private-cloud/tripwire-result` for the last runtime trip and its wipe outcome.
- Re-enroll to clear the Zabbix tripwire trip problem.
- Expect a Zabbix tripwire problem while the tripwire is stopped for maintenance.
- Compare the logged PCR values with `expected_pcrs` in `/var/lib/private-cloud/boot-integrity.json`.
- Delete a build directory under `/var/lib/private-cloud/uki/` to force a rebuild.


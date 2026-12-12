# Backup

The `backup` stage protects `tank/secure/backup` with zrepl snapshots that an off-host backup server pulls. Setup steps are in [SETUP.md](SETUP.md#backup-server); restore steps are in [OPERATIONS.md](OPERATIONS.md#restore-from-backup).

## Scope

- Every dataset under `tank/secure/backup` is backed up, including application data, the k0s data directory, and the installer configuration with the Vault ciphertext.
- Datasets under `tank/secure/no-backup` are disposable: container images, kubelet data, logs, the ARR applications, and the media library.
- The operating system, root disk, LUKS, and TPM enrollment are rebuilt by the installer, not restored.
- The ZFS passphrase and the Vault password are kept by the operator outside the host and the backups.

## Flow

```
host                                             backup server (AmneziaWG peer)
────                                             ──────────────────────────────
zrepl snap job: snapshot every 15 minutes
zrepl snap job: keep 1 day, then daily up to 7 days
zrepl source job on <LAN address>:<listen_port> ◀── zrepl pull job through the tunnel
  raw encrypted zfs send ──────────────────────────▶ backup/private-cloud/tank/secure/backup/...
replication cursor bookmark moves forward           2 days, then daily up to 30 days, no key loaded
```

- The installer pins the zrepl release package and its checksum in `ansible/roles/backup/defaults/main.yml`.
- zrepl starts only after `/tank/secure/backup` is mounted.
- The snap job snapshots each backup dataset in the same round, so recovery points line up across applications.
- The source job sends only raw encrypted streams and refuses unencrypted datasets.
- The backup server keeps every snapshot of the last two days and one daily snapshot up to 30 days.
- Retention buckets roll with the newest snapshot instead of following calendar days.
- Each daily bucket keeps its oldest snapshot.
- The backup server never prunes host snapshots.
- Local pruning on the host keeps snapshot space inside each service quota while the backup server is away.
- A step hold protects an in-flight snapshot, and the replication cursor bookmark keeps incremental pulls possible after local pruning.

## Network and trust

- The zrepl source listens on the host LAN address; the host firewall drops the port from the LAN interface.
- The AmneziaWG NetworkPolicy gains one rule to the host address and `backup.listen_port` while the stage is enabled.
- Peer traffic leaves the AmneziaWG pod masqueraded, so the source accepts the whole pod network.
- WireGuard keys authenticate the backup server peer and encrypt the transport; zrepl uses plain TCP.
- Every AmneziaWG peer can reach the port.
- A misbehaving peer can read ciphertext and dataset metadata or destroy host zrepl snapshots.
- A peer cannot read plaintext or touch the copies on the backup server.

## Monitoring

- `zfs.backup` reports the newest zrepl snapshot age and the last successful pull age per backup dataset.
- The pull age is the creation time of the replication cursor bookmark on the host.
- Zabbix alerts when the newest snapshot is older than one hour or a dataset was not pulled for 26 hours.
- A dataset that has never been pulled raises the pull alert until the first pull completes.
- Zabbix runs on the host it watches, so a dead host raises no backup alert.

## Restore model

- A restore recreates the pool with the stored ZFS passphrase and receives one raw stream per backup dataset.
- Received datasets become their own encryption roots until they inherit the `tank/secure` key again.
- Dataset properties are not replicated; reapply restores quotas and tuning, and the restore sets the k0s data directory mountpoint.
- Reapply reads the restored public configuration and Vault ciphertext.
- The restored host keeps its zrepl snapshots but has no replication cursor bookmarks.

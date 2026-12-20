#!/usr/bin/env python3
"""Set file logging, the tunnel binding and peer port, seeding and queue limits, anonymous mode, UPnP off, and WebUI credentials before qBittorrent starts without replacing other settings."""
import configparser
import io
import json
import os
import stat
from pathlib import Path

from qbittorrent_helpers import password_value


def main():
    path = Path("/config/qBittorrent/qBittorrent.conf")
    configuration = configparser.RawConfigParser(delimiters=("=",), strict=False)
    configuration.optionxform = str
    configuration.read(path)
    logging = {"Enabled": "true", "Path": "/config/qBittorrent/logs", "Backup": "true", "DeleteOld": "true", "MaxSizeBytes": "10485760", "Age": "7", "AgeType": "0"}
    desired = {
        "Application": {"FileLogger\\" + key: value for key, value in logging.items()},
        "BitTorrent": {"Session\\Interface": "wg0", "Session\\InterfaceName": "wg0", "Session\\Port": os.environ["QBITTORRENT_PORT"],
                       "Session\\GlobalMaxRatio": "0", "Session\\ShareLimitAction": "Stop", "Session\\AnonymousModeEnabled": "true",
                       # Stalled torrents must not hold every download slot.
                       "Session\\MaxActiveDownloads": "6", "Session\\MaxActiveTorrents": "6",
                       "Session\\IgnoreSlowTorrentsForQueueing": "true"},
        "Preferences": {
            "Connection\\UPnP": "false",
            "WebUI\\Username": "private-cloud",
            "WebUI\\Password_PBKDF2": password_value(
                os.environ["QBITTORRENT_PASSWORD"],
                configuration.get("Preferences", "WebUI\\Password_PBKDF2", fallback=""),
            ),
        },
    }
    changed = any(
        configuration.get(section, key, fallback=None) != value
        for section, settings in desired.items()
        for key, value in settings.items()
    )
    if changed:
        for section, settings in desired.items():
            if not configuration.has_section(section):
                configuration.add_section(section)
            for key, value in settings.items():
                configuration.set(section, key, value)
        output = io.StringIO()
        configuration.write(output, space_around_delimiters=False)
        existing = path.stat()
        temporary = path.with_suffix(".logging.tmp")
        temporary.write_text(output.getvalue())
        temporary.chmod(stat.S_IMODE(existing.st_mode))
        if os.geteuid() == 0:
            os.chown(temporary, existing.st_uid, existing.st_gid)
        temporary.replace(path)
    print(json.dumps({"changed": changed}))


if __name__ == "__main__":
    main()

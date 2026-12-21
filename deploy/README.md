# Deploy Gaze on a personal Linux server

The server needs Docker, the Docker Compose plugin, and an interactive terminal. The installer handles the management Python runtime. Your domain, TLS certificate, and reverse proxy remain under your control.

Run this single command over SSH:

```sh
curl -fsSL https://raw.githubusercontent.com/shamukhametovrk/Gaze/main/deploy/install.sh | sudo bash
```

The installer asks for a local port and a 15–128 character initial password. It binds the web interface and API only to `127.0.0.1:<port>`, verifies both responses, and prints the address to use as your reverse proxy upstream. The password prompt is hidden; the one-time bootstrap password is removed from configuration and container metadata after the account is created. The installer leaves existing account data untouched when run again.

After installation, use `gaze help` for command syntax. Common commands are `gaze status`, `gaze stop`, `gaze start`, `gaze port`, `gaze reset-password`, `gaze backup [PATH]`, `gaze restore PATH`, and `gaze update`. `gaze uninstall` retains data and backups for reinstallation; `gaze destroy` asks for a confirmation phrase and removes local Gaze data. Both commands describe their effects before acting.

New backups are unencrypted. Restrict access and keep a copy off the server. Each archive contains the SQLite account database, activity history in Parquet, configuration and version metadata. Gaze stops the API for the snapshots and restarts it before packaging the archive.

Daily backups are disabled by default. Run `gaze backup schedule enable` to enable the schedule, `gaze backup status` to inspect it and `gaze backup schedule disable` to stop future runs. The initial schedule is 03:00 server time with seven automatic copies retained.

Restore only trusted archives. `gaze restore PATH` validates the archive, asks for confirmation and creates a safety backup before replacement. Only legacy encrypted archives require a backup password. External writes stay blocked until verification or rollback completes.

Restore keeps the local image references and Gaze version. If a failed rollback or an interrupted command leaves `$DATA/auth/.maintenance` behind, check the service state and data, complete recovery and verify health before manually removing the marker. Here `$DATA` is the configured Gaze data directory.

The installer extracts the management scripts and Compose file from the `main` archive. It selects the latest compatible stable server release and pulls the public `ghcr.io/shamukhametovrk/gaze-api` image and ClickHouse by the SHA-256 digests in its manifest. The web UI is included in the API image. There is no local build fallback. Reinstallation uses the saved image references. Existing source installations can switch to a newer published version with `gaze update`.

`gaze update` verifies the management bundle SHA-256, stages both images, creates a backup and updates the CLI, Compose file and services together. If an early failure occurs before data replacement, rollback restores the previous versions without replacing data. If data may have changed, rollback restores the pre-update backup.

`gaze destroy` removes the Compose project, managed directories, CLI and images downloaded during installation and updates. The image inventory in `/etc/gaze/managed-images` survives `gaze uninstall`. Pre-existing images, images used by other containers, external backups and the shared Docker build cache are preserved. Legacy builds may have left untracked cache entries. New installations do not build images on the server.

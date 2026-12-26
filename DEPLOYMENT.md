# Deployment Guide

Podservice requires RabbitMQ, ffmpeg, persistent storage, and access to the
submitted media sources. Kafka is required when lifecycle events are enabled.
Keep both brokers on the private network unless authentication and TLS are
configured for remote access.

## Installation

Install the `podservice` command with uv:

```bash
uv tool install git+https://github.com/ivankovnatsky/podservice.git
```

Copy [`config.example.yaml`](config.example.yaml), then set the base URL, the
storage directories, and the broker addresses. Start the service with that file:

```bash
podservice serve --config /path/to/config.yaml
```

RabbitMQ and, when enabled, Kafka must be reachable from the host. When they run
on the same host, start them before podservice.

## Usage

Submit a URL through the web interface or API:

```bash
curl -X POST http://192.168.50.4:8083/api/urls \
  -H 'Content-Type: application/json' \
  -d '{"url":"https://example.com/episode"}'
```

The service returns `202 Accepted` after the message is confirmed by RabbitMQ.
The consumer downloads jobs one at a time, retries failures using delayed
queues, and moves exhausted jobs to `podservice.downloads.dead`.

Endpoints:

- Feed: `http://192.168.50.4:8083/feed.xml`
- Web interface: `http://192.168.50.4:8083/`
- Audio: `http://192.168.50.4:8083/audio`
- API documentation: `http://192.168.50.4:8083/apidocs/`
- Data status: `http://192.168.50.4:8083/status`

## Service management

Run the command above as a systemd service or a launchd agent, with ffmpeg on
its `PATH`. It logs to stdout and stderr: read them with `journalctl` under
systemd, or set `StandardOutPath` and `StandardErrorPath` in the launchd plist.

## Persistent data

```text
<data_dir>/
├── audio/       # Downloaded audio
├── db/          # Local database files
│   └── podservice.sqlite3
├── metadata/    # Episode metadata
└── thumbnails/  # Episode artwork
```

RabbitMQ stores queued jobs separately in its own data directory, while Kafka
stores the lifecycle event log in its broker data directory. Include all three
stores in the host's backup policy.

## Troubleshooting

- A `503` response from `/api/urls` means RabbitMQ did not confirm the job.
- Use `/status` to check RabbitMQ consumers, queued jobs, Kafka partitions, and
  projection lag.
- Check the podservice logs for consumer reconnects and download errors.
- Inspect `podservice.downloads.dead` for jobs that exhausted all retries.
- Verify the configured base URL is reachable from the podcast player.
- Use a reverse proxy for HTTPS and add authentication before exposing the
  service outside a trusted network.

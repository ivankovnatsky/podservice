"""Configuration management for podservice."""

import os
import platform
from dataclasses import dataclass, field
from pathlib import Path
from typing import Optional

import yaml


@dataclass
class ServerConfig:
    """HTTP server configuration."""

    port: int = 8083
    host: str = "0.0.0.0"
    base_url: str = "http://localhost:8083"


@dataclass
class PodcastConfig:
    """Podcast feed metadata."""

    title: str = "My Podcast"
    description: str = "Audio podcast episodes"
    author: str = "PodService"
    language: str = "en-us"
    category: str = "Technology"
    image_url: Optional[str] = None


@dataclass
class S3Config:
    """S3-compatible object storage (e.g. Cloudflare R2) mirroring the public feed."""

    enabled: bool = False
    endpoint_url: Optional[str] = None
    bucket: Optional[str] = None
    region: str = "auto"
    public_base_url: Optional[str] = None
    # Anyone who knows the public URL can read the bucket; an unguessable
    # prefix keeps the feed and media off predictable paths.
    prefix: Optional[str] = ""
    access_key_id_file: Optional[str] = None
    secret_access_key_file: Optional[str] = None
    # Free-tier guardrails. R2's free tier is 10 GB-month of storage, 1M
    # class A and 10M class B operations per month, with no spend cap on the
    # Cloudflare side; the defaults keep headroom under each. Storage covers
    # the whole bucket (and the whole account when Cloudflare analytics is
    # configured), since the free tier is per account, not per prefix.
    max_storage_bytes: int = 9_000_000_000
    max_class_a_operations: int = 500_000
    max_class_b_operations: int = 5_000_000
    # A single sync never evicts more than this share of max_storage_bytes;
    # a bigger cleanup pauses the mirror instead.
    max_cleanup_percent: int = 10
    # Seconds between storage checks when the feed does not change; each costs
    # one class A listing.
    check_interval: int = 10800
    # Optional account-wide usage via the Cloudflare GraphQL analytics API;
    # the token needs "Account Analytics: Read" (R2 S3 keys cannot do this).
    cloudflare_account_id: Optional[str] = None
    cloudflare_api_token_file: Optional[str] = None

    def __post_init__(self):
        self.prefix = (self.prefix or "").strip("/")
        if self.public_base_url is not None:
            self.public_base_url = self.public_base_url.rstrip("/")
        for name in (
            "access_key_id_file",
            "secret_access_key_file",
            "cloudflare_api_token_file",
        ):
            value = getattr(self, name)
            if value is not None:
                setattr(
                    self,
                    name,
                    os.path.abspath(os.path.expandvars(os.path.expanduser(value))),
                )
        if not self.enabled:
            return
        missing = [
            name
            for name in ("endpoint_url", "bucket", "public_base_url")
            if not getattr(self, name)
        ]
        if missing:
            raise ValueError(f"storage.s3 requires {', '.join(missing)}")
        if (self.access_key_id_file is None) != (self.secret_access_key_file is None):
            raise ValueError(
                "storage.s3.access_key_id_file and secret_access_key_file "
                "must be set together"
            )
        for name in (
            "max_storage_bytes",
            "max_class_a_operations",
            "max_class_b_operations",
            "check_interval",
        ):
            if int(getattr(self, name)) <= 0:
                raise ValueError(f"storage.s3.{name} must be positive")
        if not 0 < int(self.max_cleanup_percent) <= 100:
            raise ValueError("storage.s3.max_cleanup_percent must be 1-100")
        if bool(self.cloudflare_account_id) != bool(self.cloudflare_api_token_file):
            raise ValueError(
                "storage.s3.cloudflare_account_id and cloudflare_api_token_file "
                "must be set together"
            )

    @property
    def analytics_enabled(self) -> bool:
        return bool(self.cloudflare_account_id and self.cloudflare_api_token_file)

    @property
    def key_prefix(self) -> str:
        return f"{self.prefix}/" if self.prefix else ""

    @property
    def public_prefix_url(self) -> str:
        if self.prefix:
            return f"{self.public_base_url}/{self.prefix}"
        return self.public_base_url


@dataclass
class StorageConfig:
    """Storage paths configuration."""

    data_dir: str = "/tmp/podservice"
    audio_dir: Optional[str] = None
    metadata_dir: Optional[str] = None
    thumbnails_dir: Optional[str] = None
    s3: S3Config = field(default_factory=S3Config)

    def __post_init__(self):
        """Set audio_dir, metadata_dir, and thumbnails_dir if not provided and resolve to absolute paths."""
        if isinstance(self.s3, dict):
            self.s3 = S3Config(**self.s3)

        # Convert to absolute paths
        self.data_dir = os.path.abspath(os.path.expanduser(self.data_dir))

        if self.audio_dir is None:
            self.audio_dir = os.path.join(self.data_dir, "audio")
        else:
            self.audio_dir = os.path.abspath(os.path.expanduser(self.audio_dir))

        if self.metadata_dir is None:
            self.metadata_dir = os.path.join(self.data_dir, "metadata")
        else:
            self.metadata_dir = os.path.abspath(os.path.expanduser(self.metadata_dir))

        if self.thumbnails_dir is None:
            self.thumbnails_dir = os.path.join(self.data_dir, "thumbnails")
        else:
            self.thumbnails_dir = os.path.abspath(
                os.path.expanduser(self.thumbnails_dir)
            )


@dataclass
class RabbitMQConfig:
    """RabbitMQ connection and queue configuration."""

    host: str = "127.0.0.1"
    port: int = 5672
    management_port: int = 15672
    username: str = "guest"
    password_file: Optional[str] = None
    virtual_host: str = "/"
    exchange: str = "podservice.commands"
    queue: str = "podservice.downloads"
    routing_key: str = "download.requested"
    retry_delays: tuple[int, ...] = (30, 300, 1800)
    reconnect_delay: int = 5

    def __post_init__(self):
        self.retry_delays = tuple(self.retry_delays)
        if not self.retry_delays or any(delay <= 0 for delay in self.retry_delays):
            raise ValueError("rabbitmq.retry_delays must contain positive values")
        if self.reconnect_delay <= 0:
            raise ValueError("rabbitmq.reconnect_delay must be positive")
        if self.username != "guest" and self.password_file is None:
            raise ValueError("rabbitmq.password_file is required for non-guest users")
        if self.password_file is not None:
            self.password_file = os.path.abspath(
                os.path.expandvars(os.path.expanduser(self.password_file))
            )


@dataclass
class KafkaConfig:
    """Kafka lifecycle event configuration."""

    enabled: bool = False
    bootstrap_servers: tuple[str, ...] = ("127.0.0.1:9092",)
    topic: str = "podservice.lifecycle"
    consumer_group: str = "podservice-dashboard"
    client_id: str = "podservice"
    topic_partitions: int = 1
    topic_replication_factor: int = 1
    reconnect_delay: int = 5

    def __post_init__(self):
        self.bootstrap_servers = tuple(self.bootstrap_servers)
        if not self.bootstrap_servers:
            raise ValueError("kafka.bootstrap_servers must not be empty")
        if self.topic_partitions <= 0:
            raise ValueError("kafka.topic_partitions must be positive")
        if self.topic_replication_factor <= 0:
            raise ValueError("kafka.topic_replication_factor must be positive")
        if self.reconnect_delay <= 0:
            raise ValueError("kafka.reconnect_delay must be positive")


@dataclass
class NotificationsConfig:
    """Webhook alerts for downloads that failed all retries."""

    # File holding a Discord-compatible webhook URL; alerts are off when unset.
    webhook_file: Optional[str] = None

    def __post_init__(self):
        if self.webhook_file is not None:
            self.webhook_file = os.path.abspath(
                os.path.expandvars(os.path.expanduser(self.webhook_file))
            )


@dataclass
class ServiceConfig:
    """Main service configuration."""

    server: ServerConfig = field(default_factory=ServerConfig)
    podcast: PodcastConfig = field(default_factory=PodcastConfig)
    storage: StorageConfig = field(default_factory=StorageConfig)
    rabbitmq: RabbitMQConfig = field(default_factory=RabbitMQConfig)
    kafka: KafkaConfig = field(default_factory=KafkaConfig)
    notifications: NotificationsConfig = field(default_factory=NotificationsConfig)
    legacy_urls_file: Optional[str] = None
    log_level: str = "INFO"


def get_default_config_path() -> Path:
    """Get the default configuration file path."""
    home = Path.home()

    if platform.system() == "Darwin":
        # macOS
        return home / "Library" / "Application Support" / "podservice" / "config.yaml"
    else:
        # Linux and other Unix-like systems
        return home / ".config" / "podservice" / "config.yaml"


def load_config(config_path: Optional[str] = None) -> ServiceConfig:
    """Load service configuration from YAML file."""
    if config_path is None:
        config_path = get_default_config_path()
    else:
        config_path = Path(config_path)

    if not config_path.exists():
        # Return default configuration
        return ServiceConfig()

    try:
        with open(config_path, "r") as f:
            data = yaml.safe_load(f) or {}

        # Parse server config
        server_data = data.get("server", {})
        server = ServerConfig(**server_data)

        # Parse podcast config
        podcast_data = data.get("podcast", {})
        podcast = PodcastConfig(**podcast_data)

        # Parse storage config
        storage_data = data.get("storage", {})
        storage = StorageConfig(**storage_data)

        rabbitmq_data = data.get("rabbitmq", {})
        if "password" in rabbitmq_data:
            raise ValueError(
                "rabbitmq.password is not supported; use rabbitmq.password_file"
            )
        rabbitmq = RabbitMQConfig(**rabbitmq_data)

        kafka_data = data.get("kafka", {})
        kafka = KafkaConfig(**kafka_data)

        notifications_data = data.get("notifications", {})
        notifications = NotificationsConfig(**notifications_data)

        watch_data = data.get("watch", {})
        legacy_urls_file = None
        if watch_data.get("enabled", True) and isinstance(watch_data.get("file"), str):
            legacy_urls_file = os.path.abspath(
                os.path.expandvars(os.path.expanduser(watch_data["file"]))
            )

        # Create main config
        config = ServiceConfig(
            server=server,
            podcast=podcast,
            storage=storage,
            rabbitmq=rabbitmq,
            kafka=kafka,
            notifications=notifications,
            legacy_urls_file=legacy_urls_file,
            log_level=data.get("log_level", "INFO"),
        )

        return config

    except Exception as e:
        raise Exception(f"Failed to load configuration from {config_path}: {e}")


def save_config(config: ServiceConfig, config_path: Optional[str] = None) -> None:
    """Save service configuration to YAML file."""
    if config_path is None:
        config_path = get_default_config_path()
    else:
        config_path = Path(config_path)

    # Ensure directory exists
    config_path.parent.mkdir(parents=True, exist_ok=True)

    # Convert to dict
    data = {
        "server": {
            "port": config.server.port,
            "host": config.server.host,
            "base_url": config.server.base_url,
        },
        "podcast": {
            "title": config.podcast.title,
            "description": config.podcast.description,
            "author": config.podcast.author,
            "language": config.podcast.language,
            "category": config.podcast.category,
            "image_url": config.podcast.image_url,
        },
        "storage": {
            "data_dir": config.storage.data_dir,
            "audio_dir": config.storage.audio_dir,
            "metadata_dir": config.storage.metadata_dir,
            "thumbnails_dir": config.storage.thumbnails_dir,
            "s3": {
                "enabled": config.storage.s3.enabled,
                "endpoint_url": config.storage.s3.endpoint_url,
                "bucket": config.storage.s3.bucket,
                "region": config.storage.s3.region,
                "public_base_url": config.storage.s3.public_base_url,
                "prefix": config.storage.s3.prefix,
                "access_key_id_file": config.storage.s3.access_key_id_file,
                "secret_access_key_file": config.storage.s3.secret_access_key_file,
                "max_storage_bytes": config.storage.s3.max_storage_bytes,
                "max_class_a_operations": config.storage.s3.max_class_a_operations,
                "max_class_b_operations": config.storage.s3.max_class_b_operations,
                "max_cleanup_percent": config.storage.s3.max_cleanup_percent,
                "check_interval": config.storage.s3.check_interval,
                "cloudflare_account_id": config.storage.s3.cloudflare_account_id,
                "cloudflare_api_token_file": config.storage.s3.cloudflare_api_token_file,
            },
        },
        "rabbitmq": {
            "host": config.rabbitmq.host,
            "port": config.rabbitmq.port,
            "management_port": config.rabbitmq.management_port,
            "username": config.rabbitmq.username,
            "password_file": config.rabbitmq.password_file,
            "virtual_host": config.rabbitmq.virtual_host,
            "exchange": config.rabbitmq.exchange,
            "queue": config.rabbitmq.queue,
            "routing_key": config.rabbitmq.routing_key,
            "retry_delays": list(config.rabbitmq.retry_delays),
            "reconnect_delay": config.rabbitmq.reconnect_delay,
        },
        "kafka": {
            "enabled": config.kafka.enabled,
            "bootstrap_servers": list(config.kafka.bootstrap_servers),
            "topic": config.kafka.topic,
            "consumer_group": config.kafka.consumer_group,
            "client_id": config.kafka.client_id,
            "topic_partitions": config.kafka.topic_partitions,
            "topic_replication_factor": config.kafka.topic_replication_factor,
            "reconnect_delay": config.kafka.reconnect_delay,
        },
        "notifications": {
            "webhook_file": config.notifications.webhook_file,
        },
        "log_level": config.log_level,
    }

    with open(config_path, "w") as f:
        yaml.dump(data, f, default_flow_style=False, indent=2)

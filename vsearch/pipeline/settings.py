"""Pipeline settings (Tanay). Values come from env vars / .env."""
import os

from dotenv import load_dotenv

load_dotenv()

SEGMENT_SEC = float(os.getenv("SEGMENT_SEC", "30"))                    # length of each segment
SEGMENT_OVERLAP_SEC = float(os.getenv("SEGMENT_OVERLAP_SEC", "2"))     # overlap between neighbours

# --- crash recovery + retries (T1)
# A segment PROCESSING for longer than this is presumed abandoned (its worker crashed) and may be claimed again.
# Must be well above the time one segment takes (Whisper on CPU: ~15 s per 30 s segment).
LEASE_SEC = float(os.getenv("LEASE_SEC", "300"))
# A segment is tried at most this many times (counting the first). After that it stays FAILED for good.
MAX_ATTEMPTS = int(os.getenv("MAX_ATTEMPTS", "3"))
# While other workers still hold segments, an idle worker checks again this often (they may crash).
POLL_SEC = float(os.getenv("POLL_SEC", "5"))
# true: exit once nothing is left to do (local runs, experiments). false: wait for new work forever (k8s pods).
EXIT_WHEN_IDLE = os.getenv("EXIT_WHEN_IDLE", "true").lower() in ("1", "true", "yes")

# --- queue backend (T2)
# postgres: the segments table is the queue (no extra service; good for tests and quick local runs).
# rabbitmq: ingest publishes one message per segment; workers consume them (docker compose sets this).
QUEUE_BACKEND = os.getenv("QUEUE_BACKEND", "postgres")
AMQP_URL = os.getenv("AMQP_URL", "amqp://vsearch:vsearch_dev@localhost:5672/%2F")
QUEUE_NAME = os.getenv("QUEUE_NAME", "segment_tasks")
DLQ_NAME = os.getenv("DLQ_NAME", "segment_tasks_dlq")
# Upper bound on waiting messages. When full, RabbitMQ refuses new ones (reject-publish) and ingest fails with
# "queue full" instead of letting a burst of uploads pile up without limit.
QUEUE_MAX_LENGTH = int(os.getenv("QUEUE_MAX_LENGTH", "10000"))
PREFETCH = int(os.getenv("PREFETCH", "1"))             # unacknowledged messages a worker may hold at once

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
# Coming with T2: QUEUE_BACKEND=postgres|rabbitmq.

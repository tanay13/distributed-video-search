"""Republish messages for segments that still need work (QUEUE_BACKEND=rabbitmq).

    uv run python -m vsearch.pipeline.requeue                 # every video
    uv run python -m vsearch.pipeline.requeue --video <id>    # one video

Postgres is the record of truth; RabbitMQ only carries pointers. Use this when the two disagree: an upload whose
publish was interrupted, messages purged by hand, or a segment taken back out of the dead-letter queue (reset its
`attempt` first). It publishes segments that are PENDING, FAILED with attempts left, or PROCESSING past LEASE_SEC.
A duplicate message is harmless: the worker that gets it finds the segment DONE (or claims it, fencing the other).
"""
import argparse

from vsearch.common.db import connect
from vsearch.pipeline.queue import postgres, rabbitmq


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--video", help="only this video_id")
    args = ap.parse_args()
    with connect() as conn:
        tasks = postgres.needs_work(conn, args.video)
    rabbitmq.publish(tasks)
    print(f"published {len(tasks)} segment message(s)")


if __name__ == "__main__":
    main()

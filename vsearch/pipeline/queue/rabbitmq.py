"""Queue backend #2: RabbitMQ (T2, README §5.6).

    segment_tasks       durable; x-max-length + overflow=reject-publish (a full queue refuses new messages);
                        rejected messages are dead-lettered to ...
    segment_tasks_dlq   durable; segments that failed MAX_ATTEMPTS times, for a human to look at

Messages are persistent and published with publisher confirms, so "published" means RabbitMQ has it. Workers use
prefetch 1 and acknowledge a message only AFTER the segment's transaction has committed: if a worker dies before
that, RabbitMQ gives the message to another worker as soon as the dead worker's connection closes.

PostgreSQL stays the record of truth: a worker still claims the segment row (attempt + 1, worker_id) when it receives
a message, so T1's retry limit and fencing keep working, and a duplicate message for a DONE segment is just dropped.
"""
import pika
from pika.exceptions import NackError, UnroutableError

from vsearch.common.contracts import SegmentTask
from vsearch.pipeline import settings
from vsearch.pipeline.queue import messages

DLX = "segment_tasks.dlx"


class QueueFull(Exception):
    """RabbitMQ refused a message (the queue is at QUEUE_MAX_LENGTH). Try again later."""


def connect() -> pika.BlockingConnection:
    params = pika.URLParameters(settings.AMQP_URL)
    params.heartbeat = 60                  # the worker keeps it alive while indexing (see worker._run_rabbitmq)
    params.blocked_connection_timeout = 30
    return pika.BlockingConnection(params)


def declare(channel, queue: str | None = None, max_length: int | None = None) -> None:
    """Create the exchanges and queues if they don't exist (idempotent; same arguments every time)."""
    queue = queue or settings.QUEUE_NAME
    dlq = f"{queue}_dlq" if queue != settings.QUEUE_NAME else settings.DLQ_NAME
    channel.exchange_declare(DLX, exchange_type="direct", durable=True)
    channel.queue_declare(dlq, durable=True)
    channel.queue_bind(dlq, DLX, routing_key=queue)
    channel.queue_declare(queue, durable=True, arguments={
        "x-max-length": max_length or settings.QUEUE_MAX_LENGTH,
        "x-overflow": "reject-publish",
        "x-dead-letter-exchange": DLX,
        "x-dead-letter-routing-key": queue,
    })


def publish(tasks: list[SegmentTask], queue: str | None = None, connection=None) -> None:
    """Publish one persistent message per task and wait for RabbitMQ to confirm each. Raises QueueFull if the queue
    refused any of them (tasks before it were accepted)."""
    queue = queue or settings.QUEUE_NAME
    own = connection is None
    connection = connection or connect()
    try:
        ch = connection.channel()
        ch.confirm_delivery()              # basic_publish now raises if RabbitMQ nacks the message
        declare(ch, queue)
        props = pika.BasicProperties(delivery_mode=pika.DeliveryMode.Persistent,
                                     content_type=messages.CONTENT_TYPE)
        for t in tasks:
            try:
                ch.basic_publish("", queue, messages.encode(t), props, mandatory=True)
            except (NackError, UnroutableError) as e:
                raise QueueFull(f"queue {queue!r} refused segment {t.segment_id} of {t.video_id}") from e
    finally:
        if own:
            connection.close()


def depth(queue: str | None = None) -> tuple[int, int]:
    """(messages waiting, consumers) of the queue."""
    connection = connect()
    try:
        ch = connection.channel()
        declare(ch, queue)
        q = ch.queue_declare(queue or settings.QUEUE_NAME, passive=True).method
        return q.message_count, q.consumer_count
    finally:
        connection.close()

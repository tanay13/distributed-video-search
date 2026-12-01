"""Presigned clip URLs a user's browser can open.

The API reaches MinIO at S3_ENDPOINT_URL (inside docker: http://minio:9000), but a browser can't resolve `minio`.
A presigned URL's signature covers the host, so it can't be rewritten afterwards: it has to be SIGNED for the
public address. With S3_PUBLIC_ENDPOINT_URL set (e.g. http://localhost:9000), URLs are signed for that host.
Signing is a local computation, so this client never connects to the public address itself.
"""
import boto3
from botocore.config import Config

from vsearch.api import settings
from vsearch.common import storage
from vsearch.common.config import settings as common

_client = None


def presigned_url(key: str, expires_sec: int) -> str:
    global _client
    if not settings.S3_PUBLIC_ENDPOINT_URL:
        return storage.presigned_url(key, expires_sec)       # same address for the API and the browser
    if _client is None:
        _client = boto3.client("s3", endpoint_url=settings.S3_PUBLIC_ENDPOINT_URL,
                               aws_access_key_id=common.s3_access_key, aws_secret_access_key=common.s3_secret_key,
                               region_name="us-east-1", config=Config(s3={"addressing_style": "path"}))
    return _client.generate_presigned_url("get_object", Params={"Bucket": common.s3_bucket, "Key": key},
                                          ExpiresIn=expires_sec)

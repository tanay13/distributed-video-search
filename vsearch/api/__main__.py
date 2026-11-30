"""uv run python -m vsearch.api [--host 0.0.0.0] [--port 8000]"""
import argparse

import uvicorn


def main() -> None:
    ap = argparse.ArgumentParser(description="Run the video search HTTP API")
    ap.add_argument("--host", default="127.0.0.1")
    ap.add_argument("--port", type=int, default=8000)
    args = ap.parse_args()
    uvicorn.run("vsearch.api.app:app", host=args.host, port=args.port)


if __name__ == "__main__":
    main()

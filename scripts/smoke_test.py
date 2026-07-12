import argparse
import json
from urllib.request import urlopen


def main() -> None:
    parser = argparse.ArgumentParser(description="Check a running GroundedSeek API.")
    parser.add_argument("--base-url", default="http://127.0.0.1:8000")
    args = parser.parse_args()

    with urlopen(f"{args.base_url.rstrip('/')}/health", timeout=5) as response:  # noqa: S310
        payload = json.load(response)

    if response.status != 200 or payload.get("status") != "ok":
        raise SystemExit(f"health check failed: status={response.status}, payload={payload}")

    print(f"GroundedSeek health check passed: {payload}")


if __name__ == "__main__":
    main()

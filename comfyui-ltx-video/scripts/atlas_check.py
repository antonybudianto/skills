#!/usr/bin/env python3
"""Check one Atlas Cloud prediction and download its completed video."""

import argparse
import json
import os
import re
import sys
import urllib.error
import urllib.parse
import urllib.request


API_URL = os.environ.get("ATLASCLOUD_API_URL", "https://api.atlascloud.ai").rstrip("/")
COMPLETE_STATUSES = {"completed", "succeeded", "success"}
FAILED_STATUSES = {"failed", "error", "canceled", "cancelled"}


def _api_key():
    key = os.environ.get("ATLASCLOUD_API_KEY")
    if not key:
        raise ValueError("ATLASCLOUD_API_KEY is required for the Atlas provider")
    return key


def _response_data(raw):
    if not isinstance(raw, dict):
        raise ValueError("Atlas Cloud returned a non-object response")
    if raw.get("code") not in (None, 0, 200):
        raise ValueError(raw.get("message") or f"Atlas Cloud returned code {raw['code']}")
    data = raw.get("data", raw)
    if not isinstance(data, dict):
        raise ValueError("Atlas Cloud response is missing an object data field")
    return data


def _prediction(request_id, key):
    encoded_id = urllib.parse.quote(request_id, safe="")
    request = urllib.request.Request(
        f"{API_URL}/api/v1/model/prediction/{encoded_id}",
        headers={"Authorization": f"Bearer {key}"},
        method="GET",
    )
    with urllib.request.urlopen(request, timeout=60) as response:
        return _response_data(json.loads(response.read().decode("utf-8")))


def _safe_filename(output_url, request_id):
    raw_name = os.path.basename(urllib.parse.urlparse(output_url).path)
    name = urllib.parse.unquote(raw_name)
    if not name or name.startswith(".") or name != os.path.basename(name):
        safe_id = re.sub(r"[^A-Za-z0-9_-]+", "_", request_id).strip("_")[:80]
        name = f"atlas-{safe_id or 'output'}.mp4"
    return name


def _download(output_url, request_id, outdir):
    if urllib.parse.urlparse(output_url).scheme not in ("http", "https"):
        raise ValueError("Atlas Cloud output URL must use http or https")
    os.makedirs(outdir, exist_ok=True)
    destination = os.path.realpath(os.path.join(outdir, _safe_filename(output_url, request_id)))
    root = os.path.realpath(outdir)
    if not destination.startswith(root + os.sep):
        raise ValueError("output filename escapes the output directory")
    # Generated-media URLs are fetched without forwarding the Atlas API key.
    with urllib.request.urlopen(output_url, timeout=300) as response, open(
        destination, "wb"
    ) as target:
        target.write(response.read())
    return destination


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("request_id", help="prediction id from atlas_generate.py")
    parser.add_argument("--outdir", default=os.getcwd(), help="video output directory")
    args = parser.parse_args()

    try:
        prediction = _prediction(args.request_id, _api_key())
        status = str(prediction.get("status", "unknown")).lower()
        if status in FAILED_STATUSES:
            detail = prediction.get("error") or prediction.get("message") or "no details"
            print(f"ERROR: Atlas Cloud generation failed: {detail}", file=sys.stderr)
            return 2
        if status not in COMPLETE_STATUSES:
            print(f"status: {status}")
            return 1

        outputs = prediction.get("outputs") or []
        if not outputs or not isinstance(outputs[0], str):
            raise ValueError("completed Atlas Cloud prediction has no video URL")
        print(_download(outputs[0], args.request_id, args.outdir))
        return 0
    except urllib.error.HTTPError as error:
        detail = error.read().decode("utf-8", errors="replace")[:2000]
        print(f"ERROR: Atlas Cloud request failed ({error.code}): {detail}", file=sys.stderr)
    except (urllib.error.URLError, json.JSONDecodeError, OSError, ValueError) as error:
        print(f"ERROR: {error}", file=sys.stderr)
    return 2


if __name__ == "__main__":
    sys.exit(main())

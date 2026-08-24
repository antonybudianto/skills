#!/usr/bin/env python3
"""Submit an LTX-2.3 video job to Atlas Cloud exactly once."""

import argparse
import json
import mimetypes
import os
import sys
import urllib.error
import urllib.request
import uuid


API_URL = os.environ.get("ATLASCLOUD_API_URL", "https://api.atlascloud.ai").rstrip("/")
T2V_MODEL = "ltx-2.3-quality/text-to-video"
I2V_MODEL = "ltx-2.3-quality/image-to-video"
RESOLUTIONS = {
    "1:1": "square_hd",
    "3:4": "portrait_3_4",
    "4:3": "landscape_4_3",
    "9:16": "portrait_9_16",
    "16:9": "landscape_16_9",
}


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


def _read_json(response):
    return json.loads(response.read().decode("utf-8"))


def _upload_image(path, key):
    if not os.path.isfile(path):
        raise ValueError(f"input image not found: {path}")

    filename = os.path.basename(path).replace('"', "")
    mime_type = mimetypes.guess_type(filename)[0] or "application/octet-stream"
    boundary = f"----AtlasCloudBoundary{uuid.uuid4().hex}"
    with open(path, "rb") as source:
        content = source.read()
    body = (
        f"--{boundary}\r\n"
        f'Content-Disposition: form-data; name="file"; filename="{filename}"\r\n'
        f"Content-Type: {mime_type}\r\n\r\n"
    ).encode("utf-8") + content + f"\r\n--{boundary}--\r\n".encode("utf-8")
    request = urllib.request.Request(
        f"{API_URL}/api/v1/model/uploadMedia",
        data=body,
        headers={
            "Authorization": f"Bearer {key}",
            "Content-Type": f"multipart/form-data; boundary={boundary}",
        },
        method="POST",
    )
    with urllib.request.urlopen(request, timeout=120) as response:
        data = _response_data(_read_json(response))
    image_url = data.get("download_url")
    if not image_url:
        raise ValueError("Atlas Cloud upload response is missing download_url")
    return image_url


def _num_frames(duration, fps):
    frames = duration * fps + 1
    if not 25 <= frames <= 257 or (frames - 1) % 8:
        raise ValueError(
            "Atlas LTX requires duration * fps + 1 to be 25-257 and one more "
            "than a multiple of 8 (for example, 5s at 24fps = 121 frames)"
        )
    return frames


def _build_payload(args, image_url=None):
    if not 1 <= len(args.prompt) <= 2000:
        raise ValueError("prompt must contain 1-2000 characters")
    if args.aspect_ratio not in RESOLUTIONS:
        raise ValueError(
            "Atlas LTX supports these aspect ratios: " + ", ".join(RESOLUTIONS)
        )

    payload = {
        "model": I2V_MODEL if image_url else T2V_MODEL,
        "prompt": args.prompt,
        "num_frames": _num_frames(args.duration, args.fps),
        "resolution": RESOLUTIONS[args.aspect_ratio],
        "generate_audio": True,
    }
    if image_url:
        payload["image_url"] = image_url
    if args.seed is not None:
        if args.seed < 0:
            raise ValueError("seed must be zero or greater")
        payload["seed"] = args.seed
    return payload


def _submit(payload, key):
    request = urllib.request.Request(
        f"{API_URL}/api/v1/model/generateImage",
        data=json.dumps(payload).encode("utf-8"),
        headers={
            "Authorization": f"Bearer {key}",
            "Content-Type": "application/json",
        },
        method="POST",
    )
    with urllib.request.urlopen(request, timeout=120) as response:
        data = _response_data(_read_json(response))
    request_id = data.get("id") or data.get("request_id") or data.get("prediction_id")
    if not request_id:
        raise ValueError("Atlas Cloud generation response is missing a prediction id")
    return request_id


def main():
    parser = argparse.ArgumentParser(
        description="Queue an Atlas Cloud LTX-2.3 text-to-video or image-to-video job"
    )
    parser.add_argument("prompt", help="video description (maximum 2,000 characters)")
    parser.add_argument("--image", help="local first-frame image for image-to-video")
    parser.add_argument("--duration", type=int, default=5, help="clip length in seconds")
    parser.add_argument("--fps", type=int, default=24, help="frame rate")
    parser.add_argument(
        "--aspect-ratio",
        default="16:9",
        choices=sorted(RESOLUTIONS),
        help="output aspect ratio",
    )
    parser.add_argument("--seed", type=int, default=None)
    args = parser.parse_args()

    try:
        key = _api_key()
        payload = _build_payload(args, "pending-upload" if args.image else None)
        if args.image:
            payload["image_url"] = _upload_image(args.image, key)
        request_id = _submit(payload, key)  # Generation POST is intentionally not retried.
    except urllib.error.HTTPError as error:
        detail = error.read().decode("utf-8", errors="replace")[:2000]
        sys.exit(f"ERROR: Atlas Cloud request failed ({error.code}): {detail}")
    except (urllib.error.URLError, json.JSONDecodeError, OSError, ValueError) as error:
        sys.exit(f"ERROR: {error}")

    mode = "i2v" if args.image else "t2v"
    print(
        f"queued: {request_id} (provider atlas, mode {mode}, "
        f"{args.duration}s @ {args.fps}fps, {args.aspect_ratio})"
    )


if __name__ == "__main__":
    main()

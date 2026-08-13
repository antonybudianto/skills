#!/usr/bin/env python3
"""
Queue an LTX-2.5 ComfyUI workflow (video + synced audio) via the ComfyUI HTTP
API. Fire-and-forget: submits the prompt and returns immediately with a
prompt_id. Use check.py to poll/retrieve the result.

Two modes, picked automatically:
    t2v  text-to-video   (no --image)
    i2v  image-to-video  (--image PATH, one image = the first frame)

Usage:
    python generate.py "your video prompt here" [--image PATH] [--duration N]
        [--fps N] [--aspect-ratio 16:9] [--megapixels 0.5] [--seed N]
        [--enhance-prompt]

Env:
    COMFYUI_URL   Base URL of the running ComfyUI server (default http://127.0.0.1:8188)

Prints "queued: <prompt_id> (...)" to stdout on success.
Stdlib only.
"""
import argparse
import json
import mimetypes
import os
import random
import sys
import urllib.request
import urllib.parse
import urllib.error

COMFYUI_URL = os.environ.get("COMFYUI_URL", "http://127.0.0.1:8188").rstrip("/")
HERE = os.path.dirname(os.path.abspath(__file__))

# Node IDs per workflow file. The two graphs were exported from different
# subgraphs, so the same logical knob has a different id in each.
MODES = {
    "t2v": {
        "workflow": "workflow_t2v.json",
        "prompt": "405:376",     # PrimitiveStringMultiline -> inputs.value
        "duration": "405:362",   # PrimitiveInt (seconds)   -> inputs.value
        "fps": "405:361",        # PrimitiveInt (frame rate) -> inputs.value
        "resolution": "409",     # ResolutionSelector -> aspect_ratio / megapixels
        "seed": "405:339",       # RandomNoise (stage 1) -> inputs.noise_seed
        "enhance": "405:383",    # PrimitiveBoolean (prompt enhancer) -> inputs.value
        "image": None,
    },
    "i2v": {
        "workflow": "workflow_i2v.json",
        "prompt": "398:376",
        "duration": "398:362",
        "fps": "398:361",
        "resolution": "403",
        "seed": "398:339",
        "enhance": "398:383",
        "image": "395",          # LoadImage -> inputs.image (filename after upload)
    },
}

# ResolutionSelector's aspect_ratio is a COMBO — these are the exact option
# strings the node accepts, keyed by the shorthand a user would type.
ASPECT_RATIOS = {
    "1:1": "1:1 (Square)",
    "2:3": "2:3 (Portrait Photo)",
    "3:2": "3:2 (Photo)",
    "3:4": "3:4 (Portrait Standard)",
    "4:3": "4:3 (Standard)",
    "9:16": "9:16 (Portrait Widescreen)",
    "16:9": "16:9 (Widescreen)",
    "21:9": "21:9 (Ultrawide)",
}


def _check_comfyui_url():
    """Warn if COMFYUI_URL points outside localhost — user prompts will leave
    the machine and could be logged by a third-party server."""
    parsed = urllib.parse.urlparse(COMFYUI_URL)
    host = (parsed.hostname or "").lower()
    if host not in ("localhost", "127.0.0.1", "::1", ""):
        print(
            f"WARN: COMFYUI_URL ({COMFYUI_URL}) is not localhost. "
            f"Your video prompts will be sent to that server.",
            file=sys.stderr,
        )


def _post(path, payload):
    data = json.dumps(payload).encode()
    req = urllib.request.Request(f"{COMFYUI_URL}{path}", data=data,
                                 headers={"Content-Type": "application/json"})
    with urllib.request.urlopen(req, timeout=30) as r:
        return json.loads(r.read())


def _upload_image(image_path):
    """Upload an image to ComfyUI's /upload/image endpoint.
    Returns the filename as ComfyUI stores it."""
    if not os.path.isfile(image_path):
        sys.exit(f"ERROR: input image not found: {image_path}")

    with open(image_path, "rb") as f:
        file_data = f.read()

    mime_type, _ = mimetypes.guess_type(image_path)
    if mime_type is None:
        mime_type = "application/octet-stream"

    boundary = "----ComfyUIUploadBoundary"
    body = (
        f"--{boundary}\r\n"
        f'Content-Disposition: form-data; name="image"; '
        f'filename="{os.path.basename(image_path)}"\r\n'
        f"Content-Type: {mime_type}\r\n\r\n"
    ).encode() + file_data + f"\r\n--{boundary}--\r\n".encode()

    req = urllib.request.Request(
        f"{COMFYUI_URL}/upload/image",
        data=body,
        headers={"Content-Type": f"multipart/form-data; boundary={boundary}"},
    )
    with urllib.request.urlopen(req, timeout=60) as r:
        result = r.read()
    if result:
        try:
            resp = json.loads(result)
            if "name" in resp:
                return resp["name"]
        except ValueError:
            pass
    return os.path.basename(image_path)


def _describe_validation_error(body_bytes):
    """ComfyUI returns 400 + {"error": {...}, "node_errors": {...}} when the
    workflow doesn't validate (most commonly: a model file isn't installed)."""
    try:
        body = json.loads(body_bytes)
    except ValueError:
        return body_bytes.decode(errors="replace")
    lines = [body.get("error", {}).get("message", "Prompt validation failed")]
    for node_id, info in body.get("node_errors", {}).items():
        for err in info.get("errors", []):
            lines.append(f"  node {node_id} ({info.get('class_type', '?')}): "
                         f"{err.get('message')} - {err.get('details', '')}")
    return "\n".join(lines)


def main():
    ap = argparse.ArgumentParser(
        description="Queue an LTX-2.5 text-to-video or image-to-video job in ComfyUI")
    ap.add_argument("prompt", help="video description")
    ap.add_argument("--image", default=None,
                    help="path to a single input image; switches to the "
                         "image-to-video workflow (image = first frame)")
    ap.add_argument("--duration", type=int, default=5,
                    help="clip length in seconds (default 5)")
    ap.add_argument("--fps", type=int, default=24,
                    help="frame rate (default 24)")
    ap.add_argument("--aspect-ratio", default="16:9", choices=sorted(ASPECT_RATIOS),
                    help="output aspect ratio (default 16:9)")
    ap.add_argument("--megapixels", type=float, default=0.5,
                    help="output resolution in megapixels, 0.1-16.0 (default 0.5 "
                         "= 960x544 at 16:9)")
    ap.add_argument("--seed", type=int, default=None)
    ap.add_argument("--enhance-prompt", action="store_true",
                    help="rewrite the prompt with the Gemma prompt enhancer "
                         "before sampling (slower, loads an extra model)")
    args = ap.parse_args()

    if args.duration < 1:
        sys.exit("ERROR: --duration must be at least 1 second.")
    if args.fps < 1:
        sys.exit("ERROR: --fps must be at least 1.")
    if not 0.1 <= args.megapixels <= 16.0:
        sys.exit("ERROR: --megapixels must be between 0.1 and 16.0.")

    _check_comfyui_url()

    mode = "i2v" if args.image else "t2v"
    nodes = MODES[mode]

    with open(os.path.join(HERE, nodes["workflow"])) as f:
        wf = json.load(f)

    # --- image-to-video: upload the first frame first ---
    uploaded_name = None
    if mode == "i2v":
        try:
            uploaded_name = _upload_image(args.image)
        except urllib.error.URLError as e:
            sys.exit(f"ERROR: can't reach ComfyUI at {COMFYUI_URL} ({e}). "
                     f"Is it running? Set COMFYUI_URL if it's elsewhere.")
        except OSError as e:
            sys.exit(f"ERROR: failed to upload image: {e}")
        wf[nodes["image"]]["inputs"]["image"] = uploaded_name

    # --- override inputs ---
    wf[nodes["prompt"]]["inputs"]["value"] = args.prompt
    wf[nodes["duration"]]["inputs"]["value"] = args.duration
    wf[nodes["fps"]]["inputs"]["value"] = args.fps
    wf[nodes["enhance"]]["inputs"]["value"] = bool(args.enhance_prompt)
    wf[nodes["resolution"]]["inputs"]["aspect_ratio"] = ASPECT_RATIOS[args.aspect_ratio]
    wf[nodes["resolution"]]["inputs"]["megapixels"] = args.megapixels

    seed = args.seed if args.seed is not None else random.randint(0, 2**63 - 1)
    wf[nodes["seed"]]["inputs"]["noise_seed"] = seed

    # --- queue the job ---
    try:
        resp = _post("/prompt", {"prompt": wf})
    except urllib.error.HTTPError as e:
        detail = _describe_validation_error(e.read())
        sys.exit(f"ERROR: ComfyUI rejected the workflow ({e.code}):\n{detail}")
    except urllib.error.URLError as e:
        sys.exit(f"ERROR: can't reach ComfyUI at {COMFYUI_URL} ({e}). "
                 f"Is it running? Set COMFYUI_URL if it's elsewhere.")

    prompt_id = resp["prompt_id"]
    details = [f"mode {mode}", f"seed {seed}", f"{args.duration}s @ {args.fps}fps",
               f"{args.aspect_ratio} {args.megapixels}MP"]
    if uploaded_name:
        details.append(f"image {uploaded_name}")
    print(f"queued: {prompt_id} ({', '.join(details)})")


if __name__ == "__main__":
    main()

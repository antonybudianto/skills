#!/usr/bin/env python3
"""
Edit an image with the Qwen Image 2.1 ComfyUI workflow via the ComfyUI HTTP API.

Usage:
    python generate.py INPUT_IMAGE "edit prompt" [--enhance-prompt] [--seed N]
        [--outdir DIR] [--timeout SECONDS]

Plain runs take ~20 s once models are loaded. --enhance-prompt adds a Qwen3.5
9B text-generation pass that took ~6 min in testing.

Env:
    COMFYUI_URL   Base URL of the running ComfyUI server (default http://127.0.0.1:8188)

Blocks until the job finishes, then prints the saved image path to stdout.
Progress (prompt_id, seed, enhanced prompt) goes to stderr. Stdlib only.
"""
import argparse
import json
import mimetypes
import os
import random
import sys
import time
import urllib.request
import urllib.parse
import urllib.error

# The enhancer's system prompt and its output can contain CJK text; don't let a
# cp1252 Windows console crash the script when printing it.
for _stream in (sys.stdout, sys.stderr):
    try:
        _stream.reconfigure(errors="replace")
    except AttributeError:
        pass

COMFYUI_URL = os.environ.get("COMFYUI_URL", "http://127.0.0.1:8188").rstrip("/")
HERE = os.path.dirname(os.path.abspath(__file__))
WORKFLOW_PATH = os.path.join(HERE, "workflow.json")

# Node IDs specific to this workflow (see workflow.json):
LOAD_IMAGE_NODE = "470"       # LoadImage -> inputs.image (filename after upload)
PROMPT_SWITCH_NODE = "459:484"  # ComfySwitchNode: on_false = raw prompt,
                                # on_true = enhancer output; switch picks one
ENHANCER_NODE = "459:500"     # TextGenerate (Qwen3.5 9B prompt enhancer)
PROMPT_PREVIEW_NODE = "459:480"  # PreviewAny -> shows the prompt actually used
SAMPLER_NODE = "459:458"      # KSampler -> inputs.seed
SAVE_NODE = "461"             # SaveImageAdvanced (where output filenames come back)
COMPARE_NODE = "472"          # ImageCompare: UI-only, dropped before queuing

ENHANCED_PROMPT_ECHO_CHARS = 500

def _check_comfyui_url():
    """Warn if COMFYUI_URL points outside localhost: the image and prompt will
    leave this machine."""
    host = (urllib.parse.urlparse(COMFYUI_URL).hostname or "").lower()
    if host not in ("localhost", "127.0.0.1", "::1", ""):
        print(f"WARN: COMFYUI_URL ({COMFYUI_URL}) is not localhost. "
              f"Your image and prompt will be sent to that server.",
              file=sys.stderr)


def _post(path, payload):
    data = json.dumps(payload).encode()
    req = urllib.request.Request(f"{COMFYUI_URL}{path}", data=data,
                                 headers={"Content-Type": "application/json"})
    with urllib.request.urlopen(req, timeout=30) as r:
        return json.loads(r.read())


def _get(path):
    with urllib.request.urlopen(f"{COMFYUI_URL}{path}", timeout=30) as r:
        return json.loads(r.read())


def _upload_image(image_path):
    """Upload an image to ComfyUI's /upload/image endpoint.
    Returns the filename as ComfyUI stores it."""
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


def _sanitize_filename(raw, outdir):
    """Reject server-supplied filenames that would escape outdir."""
    name = os.path.basename(raw)
    if not name or name.startswith((".", "/")):
        raise ValueError(f"Invalid filename from server: {raw!r}")
    root = os.path.realpath(outdir)
    resolved = os.path.realpath(os.path.join(root, name))
    if not resolved.startswith(root + os.sep):
        raise ValueError(f"Filename escapes output directory: {raw!r}")
    return name


def _wait_for_history(prompt_id, timeout):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        try:
            hist = _get(f"/history/{prompt_id}")
        except urllib.error.URLError:
            hist = {}
        if prompt_id in hist:
            return hist[prompt_id]
        time.sleep(1)
    sys.exit(f"ERROR: timed out after {timeout}s. The job ({prompt_id}) is "
             f"still in ComfyUI's queue; do not resubmit. Re-run with a larger "
             f"--timeout next time, or check {COMFYUI_URL}/history/{prompt_id}.")


def main():
    ap = argparse.ArgumentParser(
        description="Edit an image using Qwen Image 2.1 via ComfyUI")
    ap.add_argument("input_image", help="path to the input image file")
    ap.add_argument("prompt", help="text prompt describing the edit")
    ap.add_argument("--enhance-prompt", action="store_true",
                    help="rewrite the prompt with the Qwen3.5 9B prompt "
                         "enhancer (looks at the image) before sampling; "
                         "slower, loads an extra model")
    ap.add_argument("--seed", type=int, default=None,
                    help="fixed seed for reproducibility (default random)")
    ap.add_argument("--outdir", default=os.getcwd(),
                    help="where to save the downloaded result (default cwd)")
    ap.add_argument("--timeout", type=int, default=None,
                    help="seconds to wait for the job (default 300, or 900 "
                         "with --enhance-prompt)")
    args = ap.parse_args()
    timeout = args.timeout or (900 if args.enhance_prompt else 300)

    if not os.path.isfile(args.input_image):
        sys.exit(f"ERROR: input image not found: {args.input_image}")
    if args.seed is not None and not 0 <= args.seed < 2**64:
        sys.exit("ERROR: --seed must be between 0 and 2^64-1.")

    _check_comfyui_url()

    with open(WORKFLOW_PATH, encoding="utf-8") as f:
        wf = json.load(f)

    # --- upload the input image ---
    try:
        uploaded_name = _upload_image(args.input_image)
    except urllib.error.URLError as e:
        sys.exit(f"ERROR: can't reach ComfyUI at {COMFYUI_URL} ({e}). "
                 f"Is it running? Set COMFYUI_URL if it's elsewhere.")
    except OSError as e:
        sys.exit(f"ERROR: failed to upload image: {e}")

    # --- override workflow inputs ---
    seed = args.seed if args.seed is not None else random.randint(0, 2**63 - 1)
    wf[LOAD_IMAGE_NODE]["inputs"]["image"] = uploaded_name
    wf[PROMPT_SWITCH_NODE]["inputs"]["on_false"] = args.prompt
    wf[PROMPT_SWITCH_NODE]["inputs"]["switch"] = bool(args.enhance_prompt)
    wf[ENHANCER_NODE]["inputs"]["prompt"] = args.prompt
    wf[ENHANCER_NODE]["inputs"]["sampling_mode.seed"] = seed
    wf[SAMPLER_NODE]["inputs"]["seed"] = seed
    wf.pop(COMPARE_NODE, None)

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
    print(f"queued: {prompt_id} (seed {seed}, image {uploaded_name}, "
          f"enhance {'on' if args.enhance_prompt else 'off'})", file=sys.stderr)

    # --- wait for the result ---
    hist = _wait_for_history(prompt_id, timeout)
    status = hist.get("status", {})
    if status.get("status_str") == "error":
        for msg_type, data in status.get("messages", []):
            if msg_type == "execution_error":
                sys.exit(f"ERROR: node {data.get('node_id')} "
                         f"({data.get('node_type')}) failed: "
                         f"{data.get('exception_message')}")
        sys.exit("ERROR: the job failed. Check the ComfyUI server log.")

    outputs = hist.get("outputs", {})
    if args.enhance_prompt:
        # The enhancer can emit several thousand tokens; keep the echo short.
        text = (outputs.get(PROMPT_PREVIEW_NODE, {}).get("text") or [""])[0]
        if text:
            shown = " ".join(text.split())
            if len(shown) > ENHANCED_PROMPT_ECHO_CHARS:
                shown = (shown[:ENHANCED_PROMPT_ECHO_CHARS]
                         + f"... ({len(text)} chars total)")
            print(f"enhanced prompt: {shown}", file=sys.stderr)

    images = outputs.get(SAVE_NODE, {}).get("images", [])
    if not images:
        sys.exit("ERROR: job finished but no image came back from the "
                 "SaveImageAdvanced node.")

    img = images[0]
    q = urllib.parse.urlencode({
        "filename": img["filename"],
        "subfolder": img.get("subfolder", ""),
        "type": img.get("type", "output"),
    })
    os.makedirs(args.outdir, exist_ok=True)
    try:
        dest = os.path.join(args.outdir,
                            _sanitize_filename(img["filename"], args.outdir))
    except ValueError as e:
        sys.exit(f"ERROR: {e}")
    with urllib.request.urlopen(f"{COMFYUI_URL}/view?{q}", timeout=60) as r, \
            open(dest, "wb") as out:
        out.write(r.read())

    print(dest)  # stdout = the final image path


if __name__ == "__main__":
    main()

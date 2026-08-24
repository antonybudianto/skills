---
name: comfyui-ltx-video
description: Generate AI video with synced audio via local ComfyUI LTX-2.5 workflows or the optional Atlas Cloud LTX-2.3 provider.
version: 0.3.0
author: Hermes
metadata:
  hermes:
    required_environment_variables:
      - name: COMFYUI_URL
        description: Base URL of the running ComfyUI server
        default: http://127.0.0.1:8188
---

# ComfyUI LTX-2.5 (video + audio)

Generate a short video clip with synced audio by running a pre-built ComfyUI
LTX-2.5 workflow (distilled GGUF, two-stage sample + latent-upscale pipeline)
through ComfyUI's HTTP API.

Two workflows ship with this skill, selected automatically:

| Mode | Workflow file | Input |
|------|---------------|-------|
| `t2v` — text to video | `scripts/workflow_t2v.json` | prompt only |
| `i2v` — image to video | `scripts/workflow_i2v.json` | prompt + **one** image (the first frame) |

Passing `--image` picks `i2v`; omitting it picks `t2v`. The i2v workflow takes
exactly one image — there is no second/reference image slot.

Stdlib-only Python scripts — no pip dependencies required.

Local ComfyUI remains the default. When the user explicitly asks for Atlas
Cloud, the skill can instead submit the matching LTX-2.3 text-to-video or
image-to-video model without requiring a local GPU.

## When to Use

- The user asks to "generate", "make", or "render" a video/clip locally.
- The user references ComfyUI, LTX, LTX-2.5, or a local video model.
- The user wants to animate a still image into a clip (`--image`).

Do NOT use for image-only generation (see `comfyui-zimage`) or image editing
(see `comfyui-qwen-image-edit`).

## Prerequisites

- ComfyUI must be running and reachable at `COMFYUI_URL`
  (default `http://127.0.0.1:8188`). If Hermes runs in WSL2 and ComfyUI is
  on the Windows host, set `COMFYUI_URL` to the host IP, not `localhost`.
- The LTXV custom node pack, ComfyUI-GGUF (`UnetLoaderGGUF`), and the helper
  nodes used by these graphs (`ResolutionSelector`, `ComfyMathExpression`,
  `ComfySwitchNode`, `ResizeImageMaskNode`) must be installed.
- Models named in the workflows:
  `LTX-2.5-Distilled-Q3_K_M.gguf`,
  `gemma4-12b-with-proj-ltx-2.5-comfy-int8-convrot.safetensors`,
  `ltx-2.5-video-vae-bf16.safetensors`,
  `ltx-2.5-audio-vae-bf16.safetensors`,
  `ltx-2.5-latent-spatial-upscaler-x2-bf16-1.0.safetensors`, and
  `gemma4_e2b_it_bf16.safetensors` (only used by `--enhance-prompt`).
  If a model is missing, the script reports the node id and message that
  ComfyUI's `/prompt` validation returns.
- This is a heavy two-stage video+audio pipeline — a run can take several
  minutes even on capable GPUs. `generate.py` only queues the job (it does
  not wait); use `check.py` afterward to see if it's done.
- The optional Atlas provider requires `ATLASCLOUD_API_KEY`. It uses the live
  Atlas model IDs `ltx-2.3-quality/text-to-video` and
  `ltx-2.3-quality/image-to-video`. A local i2v frame is uploaded temporarily
  to Atlas Cloud before generation.

## How to Run

Two scripts, split so an LLM caller never blocks on a long render:

1. `generate.py` — fire-and-forget. Submits the workflow and returns
   immediately with a `prompt_id`.
2. `check.py <prompt_id>` — single lookup (no polling loop). Reports
   "still running" or downloads the finished video.

```bash
# text to video
python '<path-to>\skills\comfyui-ltx-video\scripts\generate.py' "a cat closes its eyes and opens them again, then yawns"
# -> queued: <prompt_id> (mode t2v, seed ..., 5s @ 24fps, 16:9 0.5MP)

# image to video
python '<path-to>\skills\comfyui-ltx-video\scripts\generate.py' "the camera slowly pushes in as she smiles" --image /path/to/first_frame.jpg
# -> queued: <prompt_id> (mode i2v, seed ..., 5s @ 24fps, 16:9 0.5MP, image first_frame.jpg)

python '<path-to>\skills\comfyui-ltx-video\scripts\check.py' <prompt_id>
# -> status: still running (not yet in history)   [exit 1]
# -> <path to saved .mp4>                          [exit 0]
```

### Optional Atlas Cloud provider

Use these separate scripts only when Atlas Cloud is explicitly requested.
They do not change or auto-fallback from the local ComfyUI workflow.

```bash
# text to video
python '<path-to>\skills\comfyui-ltx-video\scripts\atlas_generate.py' "a cat yawns" --duration 5

# image to video; the local image is uploaded once before submission
python '<path-to>\skills\comfyui-ltx-video\scripts\atlas_generate.py' "the camera pushes in" --image /path/to/frame.jpg

# one read-only status lookup; downloads the video when complete
python '<path-to>\skills\comfyui-ltx-video\scripts\atlas_check.py' <prediction_id>
```

`atlas_generate.py` performs exactly one generation POST and never retries it.
`atlas_check.py` performs one prediction GET per invocation, so a caller can
wait before checking again without risking a duplicate paid request.

## Quick Reference

`generate.py` — positional `prompt`, plus:

| Flag | Default | Purpose |
|------|---------|---------|
| `--image PATH` | none | First frame; switches to the i2v workflow. One image only |
| `--duration N` | `5` | Clip length in **seconds** |
| `--fps N` | `24` | Frame rate |
| `--aspect-ratio R` | `16:9` | One of `1:1`, `2:3`, `3:2`, `3:4`, `4:3`, `9:16`, `16:9`, `21:9` |
| `--megapixels F` | `0.5` | Output resolution, `0.1`–`16.0` (see table below) |
| `--seed N` | random | Fixed seed for reproducibility |
| `--enhance-prompt` | off | Rewrite the prompt with the Gemma enhancer first |

`check.py`

| Flag | Default | Purpose |
|------|---------|---------|
| `--outdir DIR` | cwd | Save output video here |

Exit codes for `check.py`: `0` done (path on stdout), `1` still running,
`2` render failed.

`atlas_generate.py` accepts `prompt`, `--image`, `--duration`, `--fps`,
`--aspect-ratio`, and `--seed`. Atlas LTX supports `1:1`, `3:4`, `4:3`,
`9:16`, and `16:9`; `duration * fps + 1` must be 25–257 and one more than a
multiple of 8. `atlas_check.py` accepts `prediction_id` and `--outdir`, with
the same `0`/`1`/`2` done/processing/error exit-code convention.

### Resolution (`--megapixels`)

Resolution is not set directly — `ResolutionSelector` derives width × height
from the aspect ratio and the megapixel target, rounded to a multiple of 32
(baked into both workflows). At 16:9:

| `--megapixels` | Output |
|-----------|--------|
| 0.2 | 608 × 352 |
| 0.3 | 736 × 416 |
| 0.4 | 864 × 480 |
| **0.5 (default)** | **960 × 544** |
| 0.6 | 1056 × 608 |
| 0.7 | 1152 × 640 |
| 0.8 | 1216 × 672 |
| 0.9 | 1280 × 736 |
| 0.98 | 1344 × 768 |
| 1.0 | 1376 × 768 |
| 1.2 | 1504 × 832 |
| 1.5 | 1664 × 928 |
| 1.8 | 1824 × 1024 |
| 2.0 | 1920 × 1088 |

Higher megapixels cost VRAM and time roughly linearly in pixel count. Stay at
0.5 unless the user asks for more.

## Procedure

1. Choose the provider. Use local ComfyUI by default. Use Atlas only when the
   user explicitly requests it and `ATLASCLOUD_API_KEY` is available.
2. Take the user's video description as the prompt. Map any duration,
   frame-rate, aspect-ratio, or resolution request onto the flags above; leave
   the rest at defaults.
3. Queue the job with `generate.py` for ComfyUI or `atlas_generate.py` for
   Atlas Cloud. For Atlas, do not retry a failed or uncertain generation POST.

   ```bash
   python '<path-to>\skills\comfyui-ltx-video\scripts\generate.py' "your prompt here" --duration 5
   ```

4. Capture the `prompt_id` or Atlas prediction id from the printed
   `queued: <id> (...)` line.
   **Do not poll immediately in a loop.** Only call `check.py` when the user
   asks for the result, or after enough time has plausibly passed for the
   render to finish.
5. Run the matching check script. If it exits 1, report that the job is still
   running rather than submitting another generation. If it exits 0, it
   printed the saved video path — audio is already muxed in, no separate audio
   step. Send the file to the user.

## Workflow Details

Same knobs, different node ids per graph (the two graphs came from different
subgraph exports):

| Knob | Class | t2v node | i2v node |
|------|-------|----------|----------|
| Prompt | `PrimitiveStringMultiline` (`inputs.value`) | `405:376` | `398:376` |
| Duration (seconds) | `PrimitiveInt` | `405:362` | `398:362` |
| Frame rate | `PrimitiveInt` | `405:361` | `398:361` |
| Resolution | `ResolutionSelector` (`aspect_ratio`, `megapixels`) | `409` | `403` |
| Seed | `RandomNoise` (`noise_seed`, stage 1) | `405:339` | `398:339` |
| Prompt enhancer toggle | `PrimitiveBoolean` | `405:383` | `398:383` |
| First frame | `LoadImage` | — | `395` |
| Output | `SaveVideo` | `75` | `75` |

- Frame count is computed inside the graph as `duration * fps + 1`
  (`ComfyMathExpression`, node `405:378` / `398:378`) — that's why duration is
  expressed in seconds, not frames.
- Both graphs sample twice: a first pass, then `LTXVLatentUpsampler` (x2
  spatial) plus a short refinement pass at fixed seed 42. `--seed` only sets
  the first-pass seed, which is what actually varies the result.
- Video and audio latents run through the pipeline together
  (`LTXVConcatAVLatent` / `LTXVSeparateAVLatent`) and are combined by
  `CreateVideo` into one file — audio is already in the `.mp4`.
- The negative prompt is baked in (`pc game, console game, video game,
  cartoon, childish, ugly`) and is not exposed as a flag.

## Pitfalls

- **Duration is in seconds, not frames.** `--duration 5 --fps 24` renders 121
  frames.
- The prompt is a `PrimitiveStringMultiline` node's `value`, not a
  `CLIPTextEncode` `text` field — the text encoder is fed through a switch
  node. Set the primitive, not the encoder.
- `--enhance-prompt` routes the prompt through `TextGenerateLTX2Prompt`
  (Gemma) before encoding. It needs `gemma4_e2b_it_bf16.safetensors` loaded as
  an extra CLIP, costs extra time and VRAM, and means the rendered video no
  longer follows the user's wording literally. Off by default; the i2v graph
  feeds the input image into the enhancer too, so it can describe what's
  actually in frame.
- i2v takes exactly **one** image. It's resized (longer side 1536) and
  preprocessed before conditioning, so an image whose aspect ratio doesn't
  match `--aspect-ratio` will not match the output frame.
- The i2v graph has a `Switch to Text to Video?` boolean (node `398:363`) that
  bypasses the image conditioning. Leave it `false` — to do text-to-video, use
  the t2v workflow instead by dropping `--image`.
- If ComfyUI is on a Windows host and Hermes runs in WSL2, `localhost` won't
  reach it — set `COMFYUI_URL` to the Windows host IP.
- **The `/output/` download path returns 404.** Always use `/view/` with
  `?filename=&subfolder=&type=` query parameters to download generated files.
  `check.py` already does this — never rely on `generate.py`'s stdout for the
  file, since it doesn't wait for the render.
- **Do not retry or spin up a new generation while one is processing.** The
  queue handles one prompt at a time — wait for the existing run to complete
  before submitting another.
- **Atlas is opt-in and billable.** Never silently switch from ComfyUI to
  Atlas, never retry its generation POST, and never expose
  `ATLASCLOUD_API_KEY` in commands, logs, or output.
- For i2v the image is uploaded to ComfyUI's `input/` directory first; if the
  filename already exists there, ComfyUI may overwrite it.

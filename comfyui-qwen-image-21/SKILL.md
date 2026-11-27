---
name: comfyui-qwen-image-21
description: Edit an image from a text prompt via a local ComfyUI Qwen Image 2.1 workflow
metadata:
  hermes:
    required_environment_variables:
      - name: COMFYUI_URL
        description: Base URL of the running ComfyUI server
        default: http://127.0.0.1:8188
---

# ComfyUI Qwen Image 2.1

Edit an existing image from a text prompt using the Qwen Image 2.1 model
(25-step, int8) by running a pre-built ComfyUI workflow through ComfyUI's HTTP
API. Optionally, a Qwen3.5 9B prompt enhancer looks at the image and rewrites
the prompt into a precise edit instruction before sampling.

## When to use this skill

- The user wants to edit, modify, or transform an existing image with a prompt.
- The user references Qwen Image 2.1 or asks for this workflow by name.

Do NOT use for generating images from scratch (see `comfyui-zimage`) or video
generation (see `comfyui-ltx-video`). For edits that combine 2–3 input images,
use `comfyui-qwen-image-edit`. This skill takes exactly one image.

## Prerequisites

- ComfyUI must be running and reachable at `COMFYUI_URL`
  (default `http://127.0.0.1:8188`). If Hermes runs in WSL2 and ComfyUI is
  on the Windows host, set `COMFYUI_URL` to the host IP, not `localhost`.
- A ComfyUI build with the Qwen Image 2.1 core nodes (`TextEncodeQwenImage21`,
  `QwenImage21Cache`, `SaveImageAdvanced`, `TextGenerate`, `ComfySwitchNode`).
  Verified on ComfyUI 0.46.3.
- Models named in `workflow.json`:
  `qwen_image_2.1_int8_convrot.safetensors` (diffusion model),
  `qwen3vl_8b_int8_convrot.safetensors` (text encoder),
  `qwen_image_2.1_vae_bf16.safetensors` (VAE), and
  `qwen3.5_9b_qwen_image_2.1_pe_i2i.int8_convrot.safetensors` (prompt
  enhancer, only loaded with `--enhance-prompt`).
  If a model is missing, the script prints the node id and message that
  ComfyUI's `/prompt` validation returns.

## Steps

1. Take the user's input image path and edit prompt.
2. Run the helper script bundled with this skill using the `terminal` tool:

   ```bash
   python '<path-to>\skills\comfyui-qwen-image-21\scripts\generate.py' /path/to/input.jpg "the bear is holding a matcha latte cup"
   ```

   Optional flags:

   | Flag | Default | Purpose |
   |------|---------|---------|
   | `--enhance-prompt` | off | Rewrite the prompt with the Qwen3.5 9B enhancer first (it sees the image). Slow; use only when the user asks for it |
   | `--seed N` | random | Fixed seed for reproducibility |
   | `--outdir DIR` | cwd | Where to save the result |
   | `--timeout S` | `300` (`900` with `--enhance-prompt`) | Seconds to wait before giving up |

3. The script uploads the image, queues the workflow, waits for the result, and
   prints the saved `.png` path to stdout. Send that file to the user.
   Progress (`prompt_id`, seed, and the first 500 characters of the enhanced
   prompt when `--enhance-prompt` is on) goes to stderr.

Expected run time once models are loaded: about 20 s for a ~800 px image.
With `--enhance-prompt` the enhancer generates up to 4096 tokens before
sampling starts; in testing that took about 6.5 min. Tell the user before
starting an enhanced run.

## Workflow Details

Key node IDs in `workflow.json`:

| Node ID   | Class                   | Purpose                                         |
|-----------|-------------------------|-------------------------------------------------|
| `470`     | `LoadImage`             | Input image (uploaded first)                    |
| `459:484` | `ComfySwitchNode`       | Prompt source: `on_false` = raw prompt, `on_true` = enhancer output; `switch` set by `--enhance-prompt` |
| `459:500` | `TextGenerate`          | Prompt enhancer (prompt + seed set by script)   |
| `459:479` | `PrimitiveStringMultiline` | Enhancer system prompt (baked in)            |
| `459:480` | `PreviewAny`            | The prompt actually used (echoed to stderr)     |
| `459:474` | `TextEncodeQwenImage21` | Encodes prompt + image; also outputs the latent |
| `459:458` | `KSampler`              | 25 steps, cfg 1, euler/simple (seed set by script) |
| `461`     | `SaveImageAdvanced`     | Output image (PNG, 8-bit sRGB)                  |

## Notes

- **Output size follows the input image.** The encoder runs with
  `resolution: 0` (keep the image at its own size, rounded to a multiple of
  32), and the latent switch (`459:468`) feeds the encoder's latent to the
  sampler instead of the 1024×1024 empty latent. A very large input means a
  slow, VRAM-heavy run; downscale it first if the user doesn't need full size.
- The negative prompt is empty and cfg is 1. Don't add a negative prompt.
- The `ImageCompare` node (`472`) is UI-only and is removed before queuing.
- The same seed drives both the KSampler and the enhancer, so `--seed` with
  `--enhance-prompt` reproduces the same rewritten prompt too.
- The enhancer writes its description in Chinese for Chinese prompts and in
  English for anything else, and keeps any text it renders into the image in
  the image's existing language. It also tends to expand a simple request into
  a full scene. "The bear is promoting a matcha latte cup" became a menu-board
  poster with prices and taglines. Leave `--enhance-prompt` off (the default)
  when the user's wording must be followed literally or the edit is small.
- Even with `thinking: false`, the enhancer reasons out loud in its output, and
  that whole text (cut off at `max_length` 4096) is what gets encoded. Small
  rendered text in enhanced results can come out garbled for that reason.

## Pitfalls

- The input image must be a real file path accessible from the Hermes
  environment. Remote URLs won't work directly. Download first.
- If ComfyUI is on a Windows host and Hermes runs in WSL2, `localhost` won't
  reach it. Set `COMFYUI_URL` to the Windows host IP.
- The image is uploaded to ComfyUI's `input/` directory before processing.
  If a file with the same name already exists there, ComfyUI may overwrite it.
- **Do not resubmit on timeout.** The job keeps running in ComfyUI's queue;
  the error message includes the `prompt_id`. The first run after ComfyUI
  starts also loads the models and is noticeably slower. ComfyUI runs one job
  at a time, so do not start a second edit while one is processing.
- The `/view/` endpoint is used for download (NOT `/output/`, which often
  404s).

import argparse
import importlib.util
import pathlib
import unittest
from unittest import mock


SCRIPTS = pathlib.Path(__file__).parents[1] / "scripts"


def load_script(name):
    spec = importlib.util.spec_from_file_location(name, SCRIPTS / f"{name}.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


atlas_generate = load_script("atlas_generate")
atlas_check = load_script("atlas_check")


class AtlasGenerateTests(unittest.TestCase):
    def args(self, **overrides):
        values = {
            "prompt": "A lighthouse in a storm",
            "duration": 5,
            "fps": 24,
            "aspect_ratio": "16:9",
            "seed": None,
        }
        values.update(overrides)
        return argparse.Namespace(**values)

    def test_text_to_video_payload_matches_live_schema(self):
        payload = atlas_generate._build_payload(self.args())

        self.assertEqual(payload["model"], "ltx-2.3-quality/text-to-video")
        self.assertEqual(payload["num_frames"], 121)
        self.assertEqual(payload["resolution"], "landscape_16_9")
        self.assertTrue(payload["generate_audio"])
        self.assertNotIn("image_url", payload)

    def test_image_to_video_payload_uses_uploaded_url(self):
        payload = atlas_generate._build_payload(
            self.args(aspect_ratio="9:16", seed=7), "https://example.com/frame.png"
        )

        self.assertEqual(payload["model"], "ltx-2.3-quality/image-to-video")
        self.assertEqual(payload["image_url"], "https://example.com/frame.png")
        self.assertEqual(payload["resolution"], "portrait_9_16")
        self.assertEqual(payload["seed"], 7)

    def test_invalid_frame_count_is_rejected_before_submit(self):
        with self.assertRaisesRegex(ValueError, "multiple of 8"):
            atlas_generate._build_payload(self.args(duration=3, fps=25))

    def test_generation_is_submitted_once(self):
        response = mock.MagicMock()
        response.__enter__.return_value.read.return_value = (
            b'{"code":200,"data":{"id":"request-1"}}'
        )
        with mock.patch.object(atlas_generate.urllib.request, "urlopen", return_value=response) as open_url:
            request_id = atlas_generate._submit({"model": "example"}, "test-key")

        self.assertEqual(request_id, "request-1")
        open_url.assert_called_once()
        self.assertEqual(open_url.call_args.args[0].method, "POST")


class AtlasCheckTests(unittest.TestCase):
    def test_wrapped_response_is_unwrapped(self):
        result = atlas_check._response_data(
            {"code": 200, "data": {"id": "request-1", "status": "processing"}}
        )

        self.assertEqual(result["id"], "request-1")

    def test_unsafe_output_name_falls_back(self):
        name = atlas_check._safe_filename("https://example.com/.hidden", "../request-1")

        self.assertEqual(name, "atlas-request-1.mp4")


if __name__ == "__main__":
    unittest.main()

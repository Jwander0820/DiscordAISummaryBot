import asyncio
import importlib
import os
import sys
import types
import unittest
from unittest.mock import AsyncMock, patch


class FakeGenerateContentConfig:
    def __init__(self, **kwargs):
        self.kwargs = kwargs


class FakeModels:
    def __init__(self):
        self.generate_content = AsyncMock(return_value=types.SimpleNamespace(text="ok"))


class FakeAio:
    def __init__(self):
        self.models = FakeModels()


class FakeClient:
    instances = []

    def __init__(self, *, api_key):
        self.api_key = api_key
        self.aio = FakeAio()
        FakeClient.instances.append(self)


class GeminiClientTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.original_modules = {
            "google": sys.modules.get("google"),
            "google.genai": sys.modules.get("google.genai"),
            "google.genai.types": sys.modules.get("google.genai.types"),
            "discord_bot.integrations.gemini_client": sys.modules.get("discord_bot.integrations.gemini_client"),
        }
        FakeClient.instances = []

        google_stub = types.ModuleType("google")
        genai_stub = types.ModuleType("google.genai")
        types_stub = types.ModuleType("google.genai.types")
        genai_stub.Client = FakeClient
        types_stub.GenerateContentConfig = FakeGenerateContentConfig
        genai_stub.types = types_stub
        google_stub.genai = genai_stub

        sys.modules["google"] = google_stub
        sys.modules["google.genai"] = genai_stub
        sys.modules["google.genai.types"] = types_stub
        sys.modules.pop("discord_bot.integrations.gemini_client", None)

    def tearDown(self):
        for name, module in self.original_modules.items():
            if module is None:
                sys.modules.pop(name, None)
            else:
                sys.modules[name] = module

    def test_create_models_uses_google_genai_client(self):
        with patch.dict(os.environ, {"GOOGLE_GENAI_API_KEY": "test-key"}, clear=False):
            module = importlib.import_module("discord_bot.integrations.gemini_client")

        self.assertEqual(FakeClient.instances[0].api_key, "test-key")
        self.assertEqual(module.gemini_model.model_name, "gemini-3.8-flash")
        self.assertEqual(
            module.gemini_model.model_names,
            (
                "gemini-3.8-flash",
                "gemini-3.5-flash-lite",
                "gemini-3.1-flash-lite",
            ),
        )
        self.assertEqual(module.role_model.model_name, "gemini-3.5-flash-lite")
        self.assertEqual(
            module.role_model.model_names,
            (
                "gemini-3.5-flash-lite",
                "gemini-3.8-flash",
                "gemini-3.1-flash-lite",
            ),
        )

    async def test_adapter_normalizes_legacy_contents_and_generation_config(self):
        with patch.dict(os.environ, {"GOOGLE_GENAI_API_KEY": "test-key"}, clear=False):
            module = importlib.import_module("discord_bot.integrations.gemini_client")

        response = await module.gemini_model.generate_content_async(
            contents=[
                {"role": "model", "parts": ["system prompt"]},
                {"role": "user", "parts": ["user prompt"]},
            ],
            generation_config={"temperature": 0.7},
        )

        self.assertEqual(response.text, "ok")
        call_kwargs = FakeClient.instances[0].aio.models.generate_content.await_args.kwargs
        self.assertEqual(call_kwargs["model"], "gemini-3.8-flash")
        self.assertIn("System:\nsystem prompt", call_kwargs["contents"])
        self.assertIn("User:\nuser prompt", call_kwargs["contents"])
        self.assertEqual(call_kwargs["config"].kwargs, {"temperature": 0.7})

    async def test_adapter_preserves_system_prompt_and_output_limit(self):
        with patch.dict(os.environ, {"GOOGLE_GENAI_API_KEY": "test-key"}, clear=False):
            module = importlib.import_module("discord_bot.integrations.gemini_client")
        config = {"system_instruction": "Only output the requested sentence", "max_output_tokens": 512}
        await module.role_model.generate_content_async("prompt", generation_config=config)
        sent = FakeClient.instances[0].aio.models.generate_content.await_args.kwargs
        self.assertEqual(sent["config"].kwargs, config)

    async def test_adapter_falls_back_in_order_when_model_is_busy(self):
        with patch.dict(os.environ, {"GOOGLE_GENAI_API_KEY": "test-key"}, clear=False):
            module = importlib.import_module("discord_bot.integrations.gemini_client")

        server_error_type = type("ServerError", (Exception,), {"__module__": "google.genai.errors"})
        busy_error = server_error_type("503 UNAVAILABLE: model is experiencing high demand")
        busy_error.code = 503
        fallback_response = types.SimpleNamespace(text="fallback ok")
        fake_generate = FakeClient.instances[0].aio.models.generate_content
        fake_generate.side_effect = [busy_error, fallback_response]

        response = await module.gemini_model.generate_content_async("prompt")

        self.assertEqual(response.text, "fallback ok")
        self.assertEqual(
            [call.kwargs["model"] for call in fake_generate.await_args_list],
            ["gemini-3.8-flash", "gemini-3.5-flash-lite"],
        )

    async def test_adapter_raises_after_all_busy_models_fail(self):
        with patch.dict(os.environ, {"GOOGLE_GENAI_API_KEY": "test-key"}, clear=False):
            module = importlib.import_module("discord_bot.integrations.gemini_client")

        server_error_type = type("ServerError", (Exception,), {"__module__": "google.genai.errors"})
        busy_errors = []
        for model_name in module.gemini_model.model_names:
            error = server_error_type(f"503 UNAVAILABLE: {model_name}")
            error.code = 503
            busy_errors.append(error)
        fake_generate = FakeClient.instances[0].aio.models.generate_content
        fake_generate.side_effect = busy_errors

        with self.assertRaises(server_error_type) as context:
            await module.gemini_model.generate_content_async("prompt")

        self.assertIs(context.exception, busy_errors[-1])
        self.assertEqual(
            [call.kwargs["model"] for call in fake_generate.await_args_list],
            list(module.gemini_model.model_names),
        )

    async def test_adapter_does_not_fall_back_on_rate_limit(self):
        with patch.dict(os.environ, {"GOOGLE_GENAI_API_KEY": "test-key"}, clear=False):
            module = importlib.import_module("discord_bot.integrations.gemini_client")

        client_error_type = type("ClientError", (Exception,), {"__module__": "google.genai.errors"})
        rate_limit_error = client_error_type("429 RESOURCE_EXHAUSTED")
        rate_limit_error.code = 429
        fake_generate = FakeClient.instances[0].aio.models.generate_content
        fake_generate.side_effect = rate_limit_error

        with self.assertRaises(client_error_type):
            await module.gemini_model.generate_content_async("prompt")

        self.assertEqual(fake_generate.await_count, 1)

    async def test_hung_request_times_out_without_trying_fallback_models(self):
        with patch.dict(os.environ, {"GOOGLE_GENAI_API_KEY": "test-key"}, clear=False):
            module = importlib.import_module("discord_bot.integrations.gemini_client")

        async def hang(**_kwargs):
            await asyncio.Event().wait()

        fake_generate = FakeClient.instances[0].aio.models.generate_content
        fake_generate.side_effect = hang
        with patch.object(module, "GEMINI_REQUEST_TIMEOUT_SECONDS", 0.05):
            with self.assertRaises(module.GeminiRequestTimeout) as context:
                await module.gemini_model.generate_content_async("prompt")

        self.assertEqual(fake_generate.await_count, 1)
        self.assertIsInstance(context.exception, asyncio.TimeoutError)
        self.assertEqual(module.gemini_user_message(context.exception), module.GEMINI_TIMEOUT_MESSAGE)
        # A timeout raised elsewhere (Discord, aiohttp) is not reported as a Gemini timeout.
        self.assertIsNone(module.gemini_user_message(asyncio.TimeoutError()))

    def test_request_timeout_leaves_room_for_long_summaries(self):
        with patch.dict(os.environ, {"GOOGLE_GENAI_API_KEY": "test-key"}, clear=False):
            module = importlib.import_module("discord_bot.integrations.gemini_client")
        self.assertGreaterEqual(module.GEMINI_REQUEST_TIMEOUT_SECONDS, 180)

    def test_missing_api_key_disables_models(self):
        with patch.dict(os.environ, {}, clear=True):
            module = importlib.import_module("discord_bot.integrations.gemini_client")

        self.assertIsNone(module.gemini_model)
        self.assertIsNone(module.role_model)

    def test_503_error_returns_busy_message_without_exposing_api_details(self):
        with patch.dict(os.environ, {"GOOGLE_GENAI_API_KEY": "test-key"}, clear=False):
            module = importlib.import_module("discord_bot.integrations.gemini_client")

        server_error_type = type("ServerError", (Exception,), {"__module__": "google.genai.errors"})
        error = server_error_type("503 UNAVAILABLE: model is experiencing high demand")
        error.code = 503

        message = module.gemini_user_message(error)

        self.assertEqual(message, module.GEMINI_BUSY_MESSAGE)
        self.assertNotIn("503", message)
        self.assertNotIn("UNAVAILABLE", message)

    def test_non_gemini_error_is_not_misclassified(self):
        with patch.dict(os.environ, {"GOOGLE_GENAI_API_KEY": "test-key"}, clear=False):
            module = importlib.import_module("discord_bot.integrations.gemini_client")

        self.assertIsNone(module.gemini_user_message(RuntimeError("database failed")))


if __name__ == "__main__":
    unittest.main()

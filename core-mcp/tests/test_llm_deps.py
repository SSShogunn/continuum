import importlib


def test_the_endpoint_litellm_uses_for_reasoning_models_can_be_imported():
    importlib.import_module("litellm.responses.mcp.litellm_proxy_mcp_handler")

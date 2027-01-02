import json
import logging
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest
import yaml
from google.genai import errors as genai_errors

import processor

REPO_ROOT = Path(__file__).resolve().parent.parent


def _sample_article(article_id="abc123def456", content_len=120):
    return {
        "id": article_id,
        "title": "Sample AI News Title",
        "url": "https://example.com/news/1",
        "source": "Example Feed",
        "category": "Tech News",
        "content": "A" * content_len,
        "published": "2027-01-02T00:00:00+00:00",
        "scraped_at": "2027-01-02T01:00:00+00:00",
    }


def test_config_uses_current_flash_model():
    config = yaml.safe_load((REPO_ROOT / "config.yaml").read_text(encoding="utf-8"))
    model = config["ai"]["gemini_model"]
    assert model != "gemini-2.0-flash"
    assert model == "gemini-3.8-flash"


def test_processor_requires_model_in_config():
    with pytest.raises(ValueError, match="gemini_model"):
        processor.AIProcessor({"ai": {"provider": "other"}})


def test_processor_uses_configured_model_and_parses_json(monkeypatch):
    mock_client = MagicMock()
    payload = {
        "title": "中文標題",
        "summary": "中文摘要",
        "content": "## 內文\n內容文字",
        "tags": ["AI"],
        "meta_description": "摘要描述",
    }
    mock_client.models.generate_content.return_value = SimpleNamespace(
        text=f"```json\n{json.dumps(payload, ensure_ascii=False)}\n```"
    )
    monkeypatch.setattr(processor.genai, "Client", MagicMock(return_value=mock_client))

    config = {
        "ai": {
            "provider": "gemini",
            "gemini_api_key": "test-key",
            "gemini_model": "gemini-custom-test",
        }
    }
    proc = processor.AIProcessor(config)
    result = proc.process_article(_sample_article())

    assert result is not None
    assert result["title"] == "中文標題"
    assert result["tags"] == ["AI"]

    call_kwargs = mock_client.models.generate_content.call_args.kwargs
    assert call_kwargs["model"] == "gemini-custom-test"
    assert call_kwargs["config"].system_instruction == processor.SYSTEM_PROMPT


def test_processor_logs_and_returns_none_on_api_error_or_bad_json(monkeypatch, caplog):
    mock_client = MagicMock()
    monkeypatch.setattr(processor.genai, "Client", MagicMock(return_value=mock_client))

    config = {
        "ai": {
            "provider": "gemini",
            "gemini_api_key": "test-key",
            "gemini_model": "gemini-3.8-flash",
        }
    }
    proc = processor.AIProcessor(config)

    mock_client.models.generate_content.side_effect = genai_errors.ClientError(
        404, {"error": {"message": "model not found"}}
    )
    with caplog.at_level(logging.ERROR):
        assert proc.process_article(_sample_article("art1")) is None
    assert "API failed" in caplog.text

    caplog.clear()
    mock_client.models.generate_content.side_effect = None
    mock_client.models.generate_content.return_value = SimpleNamespace(text="not json")
    with caplog.at_level(logging.ERROR):
        assert proc.process_article(_sample_article("art2")) is None
    assert "Unparseable" in caplog.text

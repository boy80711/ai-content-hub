from datetime import datetime, timezone
import json
import logging
from pathlib import Path
import shutil
from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest
import yaml
from google.genai import errors as genai_errors

import main
import processor
import scraper

REPO_ROOT = Path(__file__).resolve().parent.parent


def _build_rss_bytes(entries):
    now_rfc = datetime.now(timezone.utc).strftime("%a, %d %b %Y %H:%M:%S GMT")
    items_xml = "\n".join(
        f"""
        <item>
            <title>{e['title']}</title>
            <link>{e['link']}</link>
            <description>{e['content']}</description>
            <pubDate>{now_rfc}</pubDate>
        </item>
        """
        for e in entries
    )
    return f"""<?xml version="1.0" encoding="UTF-8"?>
    <rss version="2.0">
      <channel>
        <title>Mock AI Feed</title>
        <link>https://example.com</link>
        {items_xml}
      </channel>
    </rss>""".encode("utf-8")


def _setup_workspace(tmp_path, seen_ids=None, articles=None):
    shutil.copytree(REPO_ROOT / "templates", tmp_path / "templates")
    config = yaml.safe_load((REPO_ROOT / "config.yaml").read_text(encoding="utf-8"))
    config["feeds"] = [{"url": "https://example.com/rss.xml", "category": "Tech News"}]
    (tmp_path / "config.yaml").write_text(
        yaml.safe_dump(config, allow_unicode=True), encoding="utf-8"
    )
    data_dir = tmp_path / "data"
    data_dir.mkdir()
    if seen_ids is not None:
        (data_dir / "seen_ids.json").write_text(json.dumps(seen_ids), encoding="utf-8")
    if articles is not None:
        (data_dir / "articles.json").write_text(json.dumps(articles), encoding="utf-8")
    return data_dir


def _mock_rss_response(entries):
    resp = MagicMock()
    resp.content = _build_rss_bytes(entries)
    resp.raise_for_status = MagicMock()
    return resp


def test_pipeline_exits_nonzero_when_all_processing_fails(tmp_path, monkeypatch):
    data_dir = _setup_workspace(tmp_path, seen_ids=["pre-existing-id"])
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("GEMINI_API_KEY", "AIzaSyFakeKeyForPipelineFailureTest123")
    monkeypatch.setattr(processor.time, "sleep", lambda _s: None)

    entries = [
        {
            "title": "Article One",
            "link": "https://example.com/a1",
            "content": "Detailed content about AI models and benchmarks " * 4,
        },
        {
            "title": "Article Two",
            "link": "https://example.com/a2",
            "content": "Detailed content about inference optimizations " * 4,
        },
    ]
    monkeypatch.setattr(
        scraper.requests, "get", MagicMock(return_value=_mock_rss_response(entries))
    )

    mock_client = MagicMock()
    mock_client.models.generate_content.side_effect = genai_errors.ClientError(
        404, {"error": {"message": "model not found"}}
    )
    monkeypatch.setattr(processor.genai, "Client", MagicMock(return_value=mock_client))

    with pytest.raises(SystemExit) as exc_info:
        main.main()

    assert exc_info.value.code != 0
    saved_seen = json.loads((data_dir / "seen_ids.json").read_text(encoding="utf-8"))
    assert saved_seen == ["pre-existing-id"]


def test_seen_ids_preserved_when_api_key_missing(tmp_path, monkeypatch):
    data_dir = _setup_workspace(tmp_path, seen_ids=["keep-this-id"])
    monkeypatch.chdir(tmp_path)
    monkeypatch.delenv("GEMINI_API_KEY", raising=False)

    with pytest.raises(SystemExit) as exc_info:
        main.main()

    assert exc_info.value.code != 0
    seen_file = data_dir / "seen_ids.json"
    assert seen_file.exists()
    assert json.loads(seen_file.read_text(encoding="utf-8")) == ["keep-this-id"]


def test_marks_seen_only_after_successful_save(tmp_path, monkeypatch):
    data_dir = _setup_workspace(tmp_path, seen_ids=["pre-existing-id"], articles=[])
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("GEMINI_API_KEY", "AIzaSyFakeKeyForPartialSuccessTest123")
    monkeypatch.setattr(processor.time, "sleep", lambda _s: None)

    entries = [
        {
            "title": "Good Article",
            "link": "https://example.com/good",
            "content": "Valid article body with plenty of content for rewriting " * 4,
        },
        {
            "title": "Bad Article",
            "link": "https://example.com/bad",
            "content": "Another valid article body that will fail AI parsing " * 4,
        },
    ]
    monkeypatch.setattr(
        scraper.requests, "get", MagicMock(return_value=_mock_rss_response(entries))
    )

    good_payload = json.dumps(
        {
            "title": "成功文章",
            "summary": "摘要",
            "content": "## 內容\n測試內文",
            "tags": ["AI"],
            "meta_description": "描述",
        },
        ensure_ascii=False,
    )
    mock_client = MagicMock()
    mock_client.models.generate_content.side_effect = [
        SimpleNamespace(text=good_payload),
        SimpleNamespace(text="unparseable garbage"),
    ]
    monkeypatch.setattr(processor.genai, "Client", MagicMock(return_value=mock_client))

    main.main()

    articles = json.loads((data_dir / "articles.json").read_text(encoding="utf-8"))
    assert len(articles) == 1
    good_id = articles[0]["id"]

    seen_ids = set(json.loads((data_dir / "seen_ids.json").read_text(encoding="utf-8")))
    assert "pre-existing-id" in seen_ids
    assert good_id in seen_ids
    assert len(seen_ids) == 2


def test_api_key_never_logged(tmp_path, monkeypatch, caplog, capsys):
    _setup_workspace(tmp_path, seen_ids=[], articles=[])
    monkeypatch.chdir(tmp_path)
    secret_key = "AIzaSySecretKeyNeverLogThisValue9876"
    monkeypatch.setenv("GEMINI_API_KEY", secret_key)
    monkeypatch.setattr(processor.time, "sleep", lambda _s: None)

    entries = [
        {
            "title": "Secret Check Article",
            "link": "https://example.com/secret-check",
            "content": "Long enough article body so it gets processed by Gemini " * 4,
        }
    ]
    monkeypatch.setattr(
        scraper.requests, "get", MagicMock(return_value=_mock_rss_response(entries))
    )

    payload = json.dumps(
        {
            "title": "測試文章",
            "summary": "摘要",
            "content": "內文",
            "tags": ["AI"],
            "meta_description": "描述",
        },
        ensure_ascii=False,
    )
    mock_client = MagicMock()
    mock_client.models.generate_content.return_value = SimpleNamespace(text=payload)
    monkeypatch.setattr(processor.genai, "Client", MagicMock(return_value=mock_client))

    with caplog.at_level(logging.DEBUG):
        main.main()

    captured = capsys.readouterr()
    all_output = caplog.text + captured.out + captured.err
    assert secret_key not in all_output
    assert secret_key[:8] not in all_output

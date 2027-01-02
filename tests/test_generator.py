from html.parser import HTMLParser
import json
from pathlib import Path
import shutil
import xml.etree.ElementTree as ET

import pytest
import yaml

from generator import SiteGenerator

REPO_ROOT = Path(__file__).resolve().parent.parent


class LinkExtractor(HTMLParser):
    def __init__(self):
        super().__init__()
        self.hrefs = []

    def handle_starttag(self, tag, attrs):
        if tag == "a":
            for name, value in attrs:
                if name == "href" and value is not None:
                    self.hrefs.append(value)


def _sample_articles():
    return [
        {
            "id": "article001",
            "title": "第一篇 AI 新聞",
            "summary": "第一篇摘要",
            "content": "## 重點\n這是第一篇文章內容。",
            "tags": ["LLM", "OpenAI"],
            "meta_description": "第一篇描述",
            "original_title": "First AI News",
            "original_url": "https://example.com/first",
            "original_source": "Example Source",
            "category": "OpenAI",
            "scraped_at": "2027-01-02T08:00:00+00:00",
        },
        {
            "id": "article002",
            "title": "第二篇 AI 新聞",
            "summary": "第二篇摘要",
            "content": "## 重點\n這是第二篇文章內容。",
            "tags": ["Security"],
            "meta_description": "第二篇描述",
            "original_title": "Second AI News",
            "original_url": "https://example.com/second",
            "original_source": "Security Feed",
            "category": "Security",
            "scraped_at": "2027-01-01T08:00:00+00:00",
        },
    ]


def _prepare_site_dir(tmp_path):
    shutil.copytree(REPO_ROOT / "templates", tmp_path / "templates")
    data_dir = tmp_path / "data"
    data_dir.mkdir()
    (data_dir / "articles.json").write_text(
        json.dumps(_sample_articles(), ensure_ascii=False), encoding="utf-8"
    )


def _assert_internal_links_resolve(output_dir, base_path):
    html_files = sorted(output_dir.rglob("*.html"))
    assert len(html_files) == 3

    expected_prefix = f"{base_path}/" if base_path else "/"
    for html_file in html_files:
        parser = LinkExtractor()
        parser.feed(html_file.read_text(encoding="utf-8"))
        internal_links = [
            href
            for href in parser.hrefs
            if not href.startswith(("http://", "https://", "mailto:", "#"))
        ]
        assert internal_links, f"No internal links found in {html_file}"

        for href in internal_links:
            assert href.startswith(expected_prefix), (
                f"Internal link {href!r} in {html_file} missing base path {expected_prefix!r}"
            )
            rel = href.removeprefix(base_path).lstrip("/") if base_path else href.lstrip("/")
            target = (
                output_dir / rel / "index.html"
                if rel == "" or rel.endswith("/")
                else output_dir / rel
            )
            assert target.is_file(), (
                f"Internal link {href!r} in {html_file} does not resolve to {target}"
            )


def test_all_internal_links_include_base_path_and_resolve(tmp_path, monkeypatch):
    _prepare_site_dir(tmp_path)
    config = yaml.safe_load((REPO_ROOT / "config.yaml").read_text(encoding="utf-8"))
    monkeypatch.chdir(tmp_path)

    SiteGenerator(config).generate()

    output_dir = tmp_path / "output"
    _assert_internal_links_resolve(output_dir, "/ai-content-hub")

    rss_root = ET.fromstring((output_dir / "rss.xml").read_text(encoding="utf-8"))
    for link_el in rss_root.findall(".//link"):
        assert link_el.text.startswith("https://boy80711.github.io/ai-content-hub")

    sm_root = ET.fromstring((output_dir / "sitemap.xml").read_text(encoding="utf-8"))
    ns = {"sm": "http://www.sitemaps.org/schemas/sitemap/0.9"}
    for loc_el in sm_root.findall(".//sm:loc", ns):
        assert loc_el.text.startswith("https://boy80711.github.io/ai-content-hub/")


def test_custom_and_root_base_path(tmp_path, monkeypatch):
    _prepare_site_dir(tmp_path)
    monkeypatch.chdir(tmp_path)

    root_config = {
        "site": {
            "title": "Test Hub",
            "subtitle": "Sub",
            "url": "https://example.com",
            "base_path": "",
            "articles_per_page": 12,
        }
    }
    SiteGenerator(root_config).generate()
    _assert_internal_links_resolve(tmp_path / "output", "")

    subpath_config = {
        "site": {
            "title": "Test Hub",
            "subtitle": "Sub",
            "url": "https://example.com",
            "base_path": "/nested/path/",
            "articles_per_page": 12,
        }
    }
    SiteGenerator(subpath_config).generate()
    _assert_internal_links_resolve(tmp_path / "output", "/nested/path")


def test_date_filters_handle_valid_and_invalid_inputs(tmp_path, monkeypatch):
    shutil.copytree(REPO_ROOT / "templates", tmp_path / "templates")
    monkeypatch.chdir(tmp_path)
    gen = SiteGenerator({"site": {"title": "Test"}})

    assert gen._format_date("2027-01-02T08:00:00+00:00") == "2027-01-02"
    assert gen._format_date("not-a-date") == "not-a-date"
    assert gen._format_date("") == ""
    assert gen._time_ago("not-a-date") == ""
    assert gen._time_ago("") == ""

    class _BoomStr(str):
        def replace(self, *args, **kwargs):
            raise RuntimeError("unexpected error")

    with pytest.raises(RuntimeError, match="unexpected error"):
        gen._time_ago(_BoomStr("2027-01-02T08:00:00Z"))

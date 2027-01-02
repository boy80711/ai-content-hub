import json
import logging
import re
import time

from google import genai
from google.genai import errors as genai_errors
from google.genai import types as genai_types
import httpx2

logger = logging.getLogger(__name__)

SYSTEM_PROMPT = "You are a top AI content editor. Rewrite articles into Traditional Chinese. Return ONLY valid JSON with keys: title, summary, content (markdown), tags (1-3 from list), meta_description."

USER_PROMPT = "Title: {title}\nSource: {source}\nURL: {url}\nContent:\n{content}\nRewrite into Traditional Chinese. Return JSON only."


class AIProcessor:
    def __init__(self, config):
        ai = config.get("ai", {})
        self.provider = ai.get("provider", "gemini")
        self.gemini_key = ai.get("gemini_api_key", "")
        self.gemini_model = ai.get("gemini_model")
        if not self.gemini_model:
            raise ValueError("Missing required config value: ai.gemini_model")
        if self.provider == "gemini":
            self.client = genai.Client(api_key=self.gemini_key)

    def _call_gemini(self, prompt):
        response = self.client.models.generate_content(
            model=self.gemini_model,
            contents=prompt,
            config=genai_types.GenerateContentConfig(
                system_instruction=SYSTEM_PROMPT,
            ),
        )
        return response.text or ""

    def _extract_json(self, text):
        if not text:
            return None
        try:
            return json.loads(text)
        except json.JSONDecodeError:
            pass
        match = re.search(r"```(?:json)?\s*\n?(.*?)\n?```", text, re.DOTALL)
        if match:
            try:
                return json.loads(match.group(1))
            except json.JSONDecodeError:
                pass
        start = text.find("{")
        end = text.rfind("}") + 1
        if start != -1 and end > start:
            try:
                return json.loads(text[start:end])
            except json.JSONDecodeError:
                pass
        return None

    def process_article(self, article):
        article_id = article.get("id", "unknown")
        content = article.get("content", "")
        if len(content) < 50:
            logger.warning("Skipping article %s: content too short (%d chars)", article_id, len(content))
            return None
        prompt = USER_PROMPT.format(
            title=article["title"],
            source=article.get("source", ""),
            url=article.get("url", ""),
            content=content[:2500],
        )
        try:
            raw = self._call_gemini(prompt)
        except (genai_errors.APIError, httpx2.HTTPError, OSError) as e:
            logger.error("API failed for article %s: %s", article_id, e)
            return None
        result = self._extract_json(raw)
        if not isinstance(result, dict):
            logger.error("Unparseable AI output for article %s", article_id)
            return None
        return {
            "id": article["id"],
            "original_title": article["title"],
            "original_url": article["url"],
            "original_source": article.get("source", ""),
            "category": article.get("category", ""),
            "scraped_at": article.get("scraped_at"),
            "published": article.get("published"),
            "title": result.get("title", article["title"]),
            "summary": result.get("summary", ""),
            "content": result.get("content", ""),
            "tags": result.get("tags", []),
            "meta_description": result.get("meta_description", ""),
        }

    def process_batch(self, articles):
        results = []
        for i, article in enumerate(articles, 1):
            logger.info("processing %d/%d", i, len(articles))
            processed = self.process_article(article)
            if processed:
                results.append(processed)
            if i < len(articles):
                time.sleep(2)
        return results

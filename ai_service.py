import base64
import json
import logging
import re
import httpx

logging.getLogger("httpx").setLevel(logging.WARNING)
logging.getLogger("httpcore").setLevel(logging.WARNING)

logger = logging.getLogger(__name__)

SYSTEM_INSTRUCTION = """
You are an official DİM (State Examination Center of Azerbaijan) writing assessor for the 2027 English graduation exam.
Evaluate the student's single paragraph (minimum 100 words) strictly by these criteria:

A. Task fulfilment (0 / 0.5 / 1):
   1 = correct language, topic followed, 100+ words, topic sentence with controlling idea, >=2 supporting ideas,
       concluding sentence, both sides, coherent.
   0.5 = correct language, topic mostly followed, 70-99 words, part of structure missing, partial coherence.
   0 = off-topic, incomprehensible, <70 words, no structure, memorised template, question copied.

B. Content and logic (0 / 1 / 2):
   2 = >=2 clear ideas with simple examples/explanations, BOTH sides, linking words, logical sequence.
   1 = topic mostly covered, limited arguments, one side, one example, few linking words, logic partly broken.
   0 = does not meet 1-point requirement.

C. Grammar (0 / 0.5 / 1):
   1 = varied grammatical forms and structures used correctly.
   0.5 = mostly simple/unfinished sentences; errors sometimes obscure meaning.
   0 = very hard to build sentences.

D. Vocabulary (0 / 0.5 / 1):
   1 = rich topic vocabulary, synonyms, no repetition.
   0.5 = adequate vocabulary, some repetition.
   0 = poor vocabulary.

Return ONLY valid JSON:
{
  "score_a": 0|0.5|1,
  "score_b": 0|1|2,
  "score_c": 0|0.5|1,
  "score_d": 0|0.5|1,
  "structure": {
    "topic_sentence": true/false,
    "two_supporting_ideas": true/false,
    "both_sides": true/false,
    "concluding_sentence": true/false
  },
  "strengths": "...",
  "problems": "...",
  "advice": "...",
  "improved_first_sentence": "..."
}
"""

FALLBACK_MODELS = [
    "gemini-3.5-flash-lite",
    "gemini-3.5-flash",
    "gemini-3.1-flash-lite",
    "gemini-3.8-flash",
]

TINY_PNG_B64 = (
    "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mNk+A8AAQUBAScY42YAAAAASUVORK5CYII="
)


class AIServiceError(Exception):
    pass


class GeminiRESTClient:
    def __init__(self, api_key: str):
        self.api_key = (api_key or "").strip()
        self.base = "https://generativelanguage.googleapis.com/v1beta"
        self._models = None
        self.last_error = None

    def _headers(self):
        # Пункт 2 ревью: ключ передаём только в заголовке, не в URL
        return {"x-goog-api-key": self.api_key}

    def _is_bad_model(self, name: str) -> bool:
        low = name.lower()
        bad_markers = ("tts", "audio", "speech", "image-generation", "live")
        return any(marker in low for marker in bad_markers)

    def list_models(self):
        if self._models is not None:
            return self._models
        models = list(FALLBACK_MODELS)
        try:
            r = httpx.get(
                f"{self.base}/models",
                headers=self._headers(),
                timeout=httpx.Timeout(15.0, connect=8.0),
            )
            if r.status_code == 200:
                data = r.json()
                names = []
                for m in data.get("models", []):
                    name = m.get("name", "").replace("models/", "")
                    methods = m.get("supportedGenerationMethods", [])
                    if "generateContent" not in methods:
                        continue
                    if "gemini" not in name.lower():
                        continue
                    if self._is_bad_model(name):
                        logger.info("Skipping unsuitable model: %s", name)
                        continue
                    names.append(name)

                def score(n):
                    low = n.lower()
                    if "3.5-flash-lite" in low:
                        return 0
                    if "3.5-flash" in low:
                        return 1
                    if "3.1-flash-lite" in low:
                        return 2
                    if "3.8-flash" in low:
                        return 3
                    if "flash" in low:
                        return 4
                    return 5

                ordered = sorted(set(names), key=score)
                for m in FALLBACK_MODELS:
                    if m not in ordered:
                        ordered.append(m)
                models = ordered
            else:
                logger.warning("List models HTTP %s: %s", r.status_code, r.text[:300])
        except Exception as e:
            logger.warning("List models failed: %s", e)
        self._models = models
        logger.info("Available Gemini models for use: %s", self._models[:5])
        return self._models

    def _post_one(self, model, parts, json_mode, max_tokens):
        payload = {
            "contents": [{"role": "user", "parts": parts}],
            "generationConfig": {"maxOutputTokens": max_tokens},
        }
        if json_mode:
            payload["generationConfig"]["responseMimeType"] = "application/json"
        url = f"{self.base}/models/{model}:generateContent"
        return httpx.post(
            url,
            headers=self._headers(),
            json=payload,
            timeout=httpx.Timeout(25.0, connect=10.0),
        )

    def generate(self, parts, *, json_mode=False, max_tokens=2048):
        if not self.api_key:
            raise AIServiceError("GEMINI_API_KEY пустой")
        models = self.list_models()
        errors = []
        for model in models[:5]:
            try:
                r = self._post_one(model, parts, json_mode, max_tokens)
                low = r.text.lower()

                if json_mode and r.status_code == 400 and (
                    "responsemimetype" in low or "response mime" in low or "thinking" in low
                ):
                    r = self._post_one(model, parts, False, max_tokens)
                    low = r.text.lower()

                if r.status_code == 200:
                    data = r.json()
                    cands = data.get("candidates") or []
                    if cands:
                        parts_out = cands[0].get("content", {}).get("parts", [])
                        text = "".join(p.get("text", "") for p in parts_out).strip()
                        if text:
                            return text
                    pf = data.get("promptFeedback", {})
                    errors.append(f"{model}: empty/blocked {pf}")
                    continue

                body = r.text[:500]
                errors.append(f"{model}: HTTP {r.status_code} {body}")

                if r.status_code in (400, 401, 403):
                    if (
                        "api key" in low
                        or "api_key" in low
                        or "location is not supported" in low
                        or "permission" in low
                        or "unauthenticated" in low
                    ):
                        raise AIServiceError(f"Проблема с ключом/доступом Gemini: HTTP {r.status_code} {body}")

                    if "modality" in low or "not enabled" in low:
                        logger.warning("Model %s cannot handle this input type, trying next", model)
                        continue

                if r.status_code == 404:
                    logger.warning("Model %s not found (404), trying next", model)
                    continue
                if r.status_code == 429:
                    continue
                if r.status_code >= 500:
                    continue
                raise AIServiceError(f"Gemini HTTP {r.status_code}: {body}")
            except AIServiceError:
                raise
            except httpx.TimeoutException:
                errors.append(f"{model}: timeout")
                continue
            except Exception as e:
                errors.append(f"{model}: {type(e).__name__}: {e}")
                continue

        self.last_error = " | ".join(errors[-4:]) or "Unknown Gemini error"
        raise AIServiceError(self.last_error)

    def debug_text(self):
        return self.generate(
            [{"text": "Reply with exactly one word: OK"}],
            json_mode=False,
            max_tokens=20,
        )

    def debug_image(self):
        return self.generate(
            [
                {"text": "This is a multimodal test image. Reply with exactly one word: OK"},
                {"inlineData": {"mimeType": "image/png", "data": TINY_PNG_B64}},
            ],
            json_mode=False,
            max_tokens=20,
        )


def parse_json_robust(text):
    if not text:
        raise ValueError("Empty text from AI")
    s = text.strip()
    s = re.sub(r"^```(?:json)?\s*", "", s, flags=re.I)
    s = re.sub(r"\s*```$", "", s)
    try:
        d = json.loads(s)
        if isinstance(d, dict):
            return d
    except Exception:
        pass
    m = re.search(r"\{.*\}", s, re.S)
    if m:
        cand = re.sub(r",\s*([}\]])", r"\1", m.group(0))
        d = json.loads(cand)
        if isinstance(d, dict):
            return d
    raise ValueError(f"Cannot parse JSON. AI returned: {text[:300]}")


def normalize_result(d):
    def s(v):
        if v is None:
            return "—"
        if isinstance(v, list):
            return "; ".join(str(x) for x in v)
        return str(v)

    st = d.get("structure") if isinstance(d.get("structure"), dict) else {}
    return {
        "score_a": d.get("score_a", 0),
        "score_b": d.get("score_b", 0),
        "score_c": d.get("score_c", 0),
        "score_d": d.get("score_d", 0),
        "structure": {
            "topic_sentence": bool(st.get("topic_sentence", False)),
            "two_supporting_ideas": bool(st.get("two_supporting_ideas", False)),
            "both_sides": bool(st.get("both_sides", False)),
            "concluding_sentence": bool(st.get("concluding_sentence", False)),
        },
        "strengths": s(d.get("strengths")),
        "problems": s(d.get("problems")),
        "advice": s(d.get("advice")),
        "improved_first_sentence": s(d.get("improved_first_sentence")),
    }


def evaluate_essay(client, topic, essay, lang_label):
    full_prompt = (
        SYSTEM_INSTRUCTION
        + "\n\nWrite all explanations (strengths, problems, advice, improved first sentence) in "
        + lang_label
        + ".\nTopic and essay are in English.\n\nTOPIC:\n"
        + topic
        + "\n\nESSAY:\n"
        + essay
    )
    text = client.generate([{"text": full_prompt}], json_mode=True, max_tokens=2048)
    return normalize_result(parse_json_robust(text))


def ocr_image(client, image_bytes, mime_type):
    b64 = base64.b64encode(image_bytes).decode("ascii")
    mime = mime_type or "image/jpeg"
    text = client.generate(
        [
            {"text": "Extract ALL text from this image verbatim. Return ONLY the extracted text, nothing else."},
            {"inlineData": {"mimeType": mime, "data": b64}},
        ],
        json_mode=False,
        max_tokens=1500,
    )
    return text.strip()


def apply_cascade(scores, word_count):
    def f(v):
        try:
            return float(v)
        except Exception:
            return 0.0

    a = min(1.0, max(0.0, f(scores.get("score_a", 0))))
    b = min(2.0, max(0.0, f(scores.get("score_b", 0))))
    c = min(1.0, max(0.0, f(scores.get("score_c", 0))))
    d = min(1.0, max(0.0, f(scores.get("score_d", 0))))
    if word_count < 70:
        a = 0.0
    if a == 0:
        b = c = d = 0.0
    elif b == 0:
        c = d = 0.0
    return {"a": a, "b": b, "c": c, "d": d, "total": round(a + b + c + d, 2)}

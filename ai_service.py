import json
import logging
import re
from google import genai
from google.genai import types

logger = logging.getLogger(__name__)

MODELS = [
    "gemini-2.5-flash",
    "gemini-2.0-flash",
    "gemini-2.5-flash-lite",
    "gemini-flash-latest",
]

SYSTEM_INSTRUCTION = """
You are an official DİM (State Examination Center of Azerbaijan) writing assessor for the 2027 English graduation exam.
Evaluate the student's single paragraph (minimum 100 words) strictly by these criteria:

A. Task fulfilment (0 / 0.5 / 1):
   1 = correct language, topic followed, 100+ words, topic sentence with controlling idea, at least two supporting ideas,
       concluding sentence, both sides of the argument, coherent.
   0.5 = correct language, topic mostly followed, 70–99 words, part of structure missing, partial coherence.
   0 = off-topic, incomprehensible, fewer than 70 words, no structure, memorised template, or question copied.

B. Content and logic (0 / 1 / 2):
   2 = at least two clear ideas with simple examples/explanations, BOTH sides (for and against), linking words,
       logical sequence.
   1 = topic mostly covered, limited arguments, only one side, one example, few linking words, logic partly broken.
   0 = does not meet the 1-point requirement.

C. Grammar (0 / 0.5 / 1):
   1 = varied grammatical forms and sentence structures (simple AND complex) used correctly.
   0.5 = mostly simple, template-like or unfinished sentences; errors sometimes obscure meaning.
   0 = very hard to build sentences; text looks like a word list.

D. Vocabulary (0 / 0.5 / 1):
   1 = rich topic vocabulary, synonyms and paraphrase, no repetition.
   0.5 = adequate vocabulary, some repetition.
   0 = poor vocabulary, inappropriate repetition.

Cascade rules (the code will also enforce these, but respect them):
- If A = 0, B/C/D are not assessed and total = 0.
- If B = 0, C and D are not assessed.

Return ONLY valid JSON with exactly these keys:
{
  "score_a": 0 | 0.5 | 1,
  "score_b": 0 | 1 | 2,
  "score_c": 0 | 0.5 | 1,
  "score_d": 0 | 0.5 | 1,
  "structure": {
    "topic_sentence": true/false,
    "two_supporting_ideas": true/false,
    "both_sides": true/false,
    "concluding_sentence": true/false
  },
  "strengths": "2-4 concrete strengths",
  "problems": "2-4 concrete problems with examples from the student's text",
  "advice": "2-4 concrete, actionable tips",
  "improved_first_sentence": "a better version of the student's first sentence"
}
"""


class GeminiClient:
    def __init__(self, api_key: str):
        try:
            self.client = genai.Client(
                api_key=api_key,
                http_options=types.HttpOptions(timeout=60000)
            )
        except Exception:
            self.client = genai.Client(api_key=api_key)

    def _build_configs(self, *, system_instruction: str | None, json_mode: bool, max_output_tokens: int):
        configs = []
        for use_thinking_zero in (True, False):
            kwargs = {"max_output_tokens": max_output_tokens}
            if system_instruction:
                kwargs["system_instruction"] = system_instruction
            if json_mode:
                kwargs["response_mime_type"] = "application/json"
            if use_thinking_zero:
                try:
                    kwargs["thinking_config"] = types.ThinkingConfig(thinking_budget=0)
                except Exception:
                    continue
            try:
                configs.append(types.GenerateContentConfig(**kwargs))
            except Exception:
                if "thinking_config" in kwargs:
                    kwargs.pop("thinking_config")
                    try:
                        configs.append(types.GenerateContentConfig(**kwargs))
                    except Exception:
                        pass
        if not configs:
            configs = [types.GenerateContentConfig(max_output_tokens=max_output_tokens)]
        return configs

    def generate_content(self, contents, *, system_instruction=None, json_mode=False, max_output_tokens=2048):
        configs = self._build_configs(
            system_instruction=system_instruction,
            json_mode=json_mode,
            max_output_tokens=max_output_tokens,
        )
        last_error = None
        for model in MODELS:
            for config in configs:
                try:
                    logger.info("Trying Gemini model=%s", model)
                    response = self.client.models.generate_content(
                        model=model,
                        contents=contents,
                        config=config,
                    )
                    try:
                        text = response.text
                    except Exception:
                        text = None
                    if text and text.strip():
                        return response
                    logger.warning("Empty response from %s, trying next variant", model)
                    last_error = ValueError("Empty response")
                except Exception as exc:
                    if isinstance(exc, (TypeError, AttributeError, NameError, KeyError)):
                        logger.exception("Programming/SDK error in Gemini call")
                        raise
                    logger.warning("Gemini error model=%s: %s", model, exc)
                    last_error = exc
        raise last_error or RuntimeError("All Gemini models failed")


def parse_json_robust(text: str) -> dict:
    if not text:
        raise ValueError("Empty JSON text")
    cleaned = text.strip()
    if cleaned.startswith("```"):
        cleaned = re.sub(r"^```(?:json)?\s*", "", cleaned, flags=re.I)
        cleaned = re.sub(r"\s*```$", "", cleaned)
    try:
        data = json.loads(cleaned)
        if isinstance(data, dict):
            return data
    except Exception:
        pass
    match = re.search(r"\{.*\}", cleaned, re.S)
    if match:
        candidate = match.group(0)
        candidate = re.sub(r",\s*([}\]])", r"\1", candidate)
        data = json.loads(candidate)
        if isinstance(data, dict):
            return data
    raise ValueError(f"Could not parse JSON: {text[:200]}")


def normalize_result(data: dict) -> dict:
    def as_str(v):
        if v is None:
            return "—"
        if isinstance(v, list):
            return "; ".join(str(x) for x in v)
        return str(v)

    structure = data.get("structure") if isinstance(data.get("structure"), dict) else {}
    return {
        "score_a": data.get("score_a", 0),
        "score_b": data.get("score_b", 0),
        "score_c": data.get("score_c", 0),
        "score_d": data.get("score_d", 0),
        "structure": {
            "topic_sentence": bool(structure.get("topic_sentence", False)),
            "two_supporting_ideas": bool(structure.get("two_supporting_ideas", False)),
            "both_sides": bool(structure.get("both_sides", False)),
            "concluding_sentence": bool(structure.get("concluding_sentence", False)),
        },
        "strengths": as_str(data.get("strengths")),
        "problems": as_str(data.get("problems")),
        "advice": as_str(data.get("advice")),
        "improved_first_sentence": as_str(data.get("improved_first_sentence")),
    }


def evaluate_essay(client: GeminiClient, topic: str, essay: str, language_label: str) -> dict:
    prompt = (
        f"Write all explanations (strengths, problems, advice, improved first sentence) in {language_label}.\n"
        f"The topic and essay are in English.\n\n"
        f"TOPIC:\n{topic}\n\nESSAY:\n{essay}"
    )
    response = client.generate_content(
        contents=[types.Part(text=prompt)],
        system_instruction=SYSTEM_INSTRUCTION,
        json_mode=True,
        max_output_tokens=2048,
    )
    text = response.text
    if not text:
        raise ValueError("AI returned an empty response")
    data = parse_json_robust(text)
    return normalize_result(data)


def ocr_image(client: GeminiClient, image_bytes: bytes, mime_type: str) -> str:
    prompt = "Extract all text from this image. Return only the extracted text, nothing else."
    contents = [
        types.Part(text=prompt),
        types.Part.from_bytes(data=image_bytes, mime_type=mime_type),
    ]
    response = client.generate_content(
        contents=contents,
        max_output_tokens=1500,
    )
    return (response.text or "").strip()


def _to_float(v, default=0.0) -> float:
    try:
        return float(v)
    except Exception:
        return default


def apply_cascade(scores: dict, word_count: int) -> dict:
    a = _to_float(scores.get("score_a", 0))
    b = _to_float(scores.get("score_b", 0))
    c = _to_float(scores.get("score_c", 0))
    d = _to_float(scores.get("score_d", 0))

    a = min(1.0, max(0.0, a))
    b = min(2.0, max(0.0, b))
    c = min(1.0, max(0.0, c))
    d = min(1.0, max(0.0, d))

    if word_count < 70:
        a = 0.0
    if a == 0:
        b = c = d = 0.0
    elif b == 0:
        c = d = 0.0

    return {"a": a, "b": b, "c": c, "d": d, "total": round(a + b + c + d, 2)}

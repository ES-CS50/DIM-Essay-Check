import json
import logging
import re
from google import genai
from google.genai import types

logger = logging.getLogger(__name__)

MODELS = ["gemini-2.5-flash", "gemini-2.0-flash", "gemini-flash-latest"]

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
   1 = varied grammatical forms and structures (simple AND complex) used correctly.
   0.5 = mostly simple/template/unfinished sentences; errors sometimes obscure meaning.
   0 = very hard to build sentences; text looks like a word list.

D. Vocabulary (0 / 0.5 / 1):
   1 = rich topic vocabulary, synonyms/paraphrase, no repetition.
   0.5 = adequate vocabulary, some repetition.
   0 = poor vocabulary, inappropriate repetition.

Cascade rules (code also enforces):
- If A = 0, B/C/D not assessed, total = 0.
- If B = 0, C and D not assessed.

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
  "problems": "2-4 concrete problems with examples from text",
  "advice": "2-4 concrete tips",
  "improved_first_sentence": "a better version of the first sentence"
}
"""


class GeminiClient:
    def __init__(self, api_key):
        self.client = genai.Client(api_key=api_key)

    def _try_models(self, contents, *, system_instruction=None, json_mode=False, max_output=2048):
        last_err = None
        for model in MODELS:
            for use_thinking_zero in (True, False):
                kwargs = {"max_output_tokens": max_output}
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
                    config = types.GenerateContentConfig(**kwargs)
                except Exception:
                    continue
                try:
                    logger.info("Gemini try model=%s thinking_zero=%s", model, use_thinking_zero)
                    resp = self.client.models.generate_content(
                        model=model, contents=contents, config=config
                    )
                    text = getattr(resp, "text", None)
                    if text and text.strip():
                        return text
                    last_err = ValueError("Empty response")
                except Exception as e:
                    if isinstance(e, (TypeError, AttributeError, NameError)):
                        raise
                    logger.warning("Gemini error model=%s: %s", model, e)
                    last_err = e
                    err = str(e).lower()
                    if "400" in err and "thinking" in err:
                        continue
                    if any(x in err for x in ("404", "429", "403", "quota", "invalid_argument")):
                        break
        raise last_err or RuntimeError("All Gemini models failed")


def parse_json_robust(text):
    if not text:
        raise ValueError("Empty JSON")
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
    raise ValueError(f"Cannot parse JSON: {text[:200]}")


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
    prompt = (
        f"Write all explanations (strengths, problems, advice, improved first sentence) in {lang_label}.\n"
        f"Topic and essay are in English.\n\nTOPIC:\n{topic}\n\nESSAY:\n{essay}"
    )
    text = client._try_models(
        [prompt], system_instruction=SYSTEM_INSTRUCTION, json_mode=True, max_output=2048
    )
    return normalize_result(parse_json_robust(text))


def ocr_image(client, image_bytes, mime_type):
    prompt = "Extract all text from this image verbatim. Return only extracted text, nothing else."
    part = types.Part.from_bytes(data=image_bytes, mime_type=mime_type or "image/jpeg")
    text = client._try_models([prompt, part], max_output=1500)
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

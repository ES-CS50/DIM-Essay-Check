import json
import logging
from google import genai
from google.genai import types

MODELS = [
    "gemini-2.5-flash",
    "gemini-2.0-flash",
    "gemini-flash-latest",
]

RETRYABLE_MARKERS = ("404", "429", "403", "not found", "quota", "permission", "exhausted")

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
        self.client = genai.Client(api_key=api_key)

    def generate_with_fallback(self, contents, config):
        last_error = None
        for model in MODELS:
            try:
                logging.info("Trying Gemini model: %s", model)
                return self.client.models.generate_content(
                    model=model, contents=contents, config=config
                )
            except Exception as exc:
                err = str(exc).lower()
                if any(marker in err for marker in RETRYABLE_MARKERS):
                    logging.warning("Model %s failed with retryable error: %s", model, exc)
                    last_error = exc
                    continue
                logging.exception("Non-retryable Gemini error on model %s", model)
                raise
        raise last_error or RuntimeError("All Gemini models failed")


def evaluate_essay(client: GeminiClient, topic: str, essay: str, language_label: str) -> dict:
    prompt = (
        f"Write all explanations (strengths, problems, advice, improved first sentence) in {language_label}.\n"
        f"The topic and essay are in English.\n\n"
        f"TOPIC:\n{topic}\n\nESSAY:\n{essay}"
    )
    config = types.GenerateContentConfig(
        system_instruction=SYSTEM_INSTRUCTION,
        response_mime_type="application/json",
        thinking_config=types.ThinkingConfig(thinking_budget=0),
        max_output_tokens=2000,
    )

    response = client.generate_with_fallback([prompt], config)
    text = response.text
    if not text:
        logging.warning("Empty AI response, retrying once")
        response = client.generate_with_fallback([prompt], config)
        text = response.text
    if not text:
        raise ValueError("AI returned an empty response")

    return json.loads(text)


def ocr_image(client: GeminiClient, image_bytes: bytes, mime_type: str) -> str:
    prompt = "Extract all text from this image. Return only the extracted text, nothing else."
    config = types.GenerateContentConfig(
        thinking_config=types.ThinkingConfig(thinking_budget=0),
        max_output_tokens=1500,
    )
    contents = [prompt, types.Part.from_bytes(data=image_bytes, mime_type=mime_type)]
    response = client.generate_with_fallback(contents, config)
    return (response.text or "").strip()


def apply_cascade(scores: dict, word_count: int) -> dict:
    a = float(scores.get("score_a", 0))
    b = float(scores.get("score_b", 0))
    c = float(scores.get("score_c", 0))
    d = float(scores.get("score_d", 0))

    if word_count < 70:
        a = 0.0
    if a == 0:
        b = c = d = 0.0
    elif b == 0:
        c = d = 0.0

    return {"a": a, "b": b, "c": c, "d": d, "total": round(a + b + c + d, 2)}

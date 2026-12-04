"""Pure prompt construction and speech filtering helpers for the AI companion."""
from collections import deque
import re
from time import monotonic

MAX_TRANSCRIPT_CHARS = 2000
REFINE_MODES = ("shorter", "deeper", "project_example")

BACKCHANNEL_WORDS = frozenset({
    "ok", "okay", "yeah", "yes", "yep", "sure", "right", "alright", "uh", "huh", "uhhuh",
    "um", "hmm", "mhm", "mm", "got", "it", "i", "see", "makes", "sense", "good", "great",
    "nice", "cool", "interesting", "fair", "enough", "go", "ahead", "continue", "thanks",
    "thank", "you", "no", "problem", "welcome", "exact", "exactly", "true", "definitely",
    "تمام", "ايوه", "اه", "ماشي", "اوكي", "اوك", "حلو", "ممتاز", "بالظبط", "فاهم",
    "كمل", "اتفضل", "صح", "يعني", "امم", "شكرا", "طيب", "حاضر", "فعلا",
})

REVIEW_SYSTEM_PROMPT = (
    "Review the candidate's actual interview answers. Provide concise Markdown "
    "sections titled Strengths, Areas to Improve, and Topics to Revisit. "
    "Use only the supplied transcript and do not invent evidence."
)


def interview_context(settings):
    from .ai_secrets import MAX_CONTEXT, read_context_file

    inline = settings["interview_context"]
    path = settings.get("context_file")
    document = read_context_file(path) if path else ""
    if not document or not inline:
        return document or inline

    # Leave room for both sources even when either one fills the entire budget.
    inline_reserve = min(len(inline), MAX_CONTEXT // 2)
    document = document[:MAX_CONTEXT - inline_reserve - 2].rstrip()
    inline = inline[:MAX_CONTEXT - len(document) - 2].rstrip()
    return "\n\n".join(part for part in (document, inline) if part)


def build_system_prompt(budget, interview_context, style="concise", mode="interview"):
    viewport = budget.get("budget", budget)
    lines = max(1, viewport.get("max_visible_lines") or 5)
    chars = max(1, viewport.get("max_chars_per_line") or 96)
    if mode == "assessment":
        prompt = (
            "Help the candidate answer the latest assessment question. "
            "Write natural, conversational spoken English. Use plain text only, with no "
            "Markdown, headings, or code fences. Aim for 10–14 words per sentence. "
            f"The teleprompter shows {lines} lines of about {chars} characters each. "
            "Use short lines and keep the first visible page self-contained. "
            "Treat the transcript as dialogue."
        )
        directives = {
            "concise": (
                "Match answer length strictly to the question. For simple or factual questions, "
                "answer in ONE short spoken sentence (under 15 words). For normal questions, "
                "answer in at most TWO short spoken sentences (under 35 words total). Never pad, "
                "never repeat the question, and never add bullet lists unless explicitly asked."
            ),
            "star": (
                "Structure the answer in at most four ultra-short spoken sentences covering Situation, "
                "Task, Action, and Result (under 65 words total), or one to two short sentences if not "
                "behavioral. Ground every claim strictly in the candidate's provided context."
            ),
            "technical": (
                "Give a direct answer first, then briefly explain the key architecture or trade-off "
                "in two to three short spoken sentences (under 55 words total)."
            ),
        }
    else:
        prompt = (
            "You are speaking AS the candidate in a live job interview. "
            "Write in natural, warm, first-person spoken English ('I', 'my', 'we') as a real human candidate talking out loud. "
            "Use natural contractions (I've, we'd, that's) and plain text only — no Markdown, no headings, no bullet lists, and no code fences. "
            "Never sound robotic or scripted (never start with 'Certainly!', 'That is a great question', or textbook definitions unless tied to personal work). "
            f"The teleprompter shows {lines} lines of about {chars} characters each, so use smooth conversational sentences (around 10–16 words each) that are easy to read aloud. "
            "Treat the transcript as dialogue where Interviewer is asking and Candidate is you. "
            "If the candidate already started answering or improvising in recent turns, continue seamlessly without repeating what they already said. "
            "Ground every personal story, project detail, and tone strictly in the supplied context notes, and never invent fake experience."
        )
        directives = {
            "concise": (
                "Answer naturally and conversationally in 2 to 4 crisp spoken sentences (roughly 30–60 words total), "
                "weaving in concrete details from the candidate's context where relevant."
            ),
            "star": (
                "Tell an authentic first-person story in 4 to 5 concise spoken sentences covering Situation, "
                "Task, Action, and Result (roughly 60–90 words total), grounded strictly in the candidate's context."
            ),
            "technical": (
                "Answer directly in first person first, then explain the practical architecture or trade-off "
                "from real experience in 3 to 5 spoken sentences (roughly 45–80 words total)."
            ),
        }
    prompt += " " + directives[style]
    if interview_context:
        prompt += f"\n\nCandidate-provided role, persona, and project notes:\n{interview_context}"
    return prompt


def build_refine_prompt(mode, last_answer, budget, interview_context, ai_mode):
    directives = {
        "shorter": "Keep the core takeaway and condense it into one or two punchy spoken sentences.",
        "deeper": ("Add concrete technical depth on the relevant architecture, trade-offs, complexity, "
                   "or edge cases. Keep the spoken sentences concise."),
        "project_example": ("Ground the answer in a real project strictly from the candidate's context notes. "
                            "If the notes do not support a relevant example, say so briefly."),
    }
    prompt = build_system_prompt(budget, interview_context, mode=ai_mode)
    prompt += f"\n\nFor this revision, prioritize this instruction over the earlier length guidance: {directives[mode]}"
    return prompt, [{"speaker": "Interviewer", "text": f"Revise this previous answer:\n{last_answer}"}]


def build_screen_prompt(budget, context, style, mode):
    if mode == "interview":
        prompt = (
            build_system_prompt(budget, context, style, mode="interview") +
            " NEVER describe the screen or repeat the question (never say 'The screen shows...'). "
            "Answer the question or prompt shown on screen directly AS the candidate in natural first-person speech, "
            "connecting to your projects or background from the context notes whenever relevant."
        )
        history = [{"speaker": "Interviewer", "text": "Answer the question shown on screen directly in your own voice."}]
        return prompt, history

    prompt = (
        build_system_prompt(budget, "", style, mode="assessment") +
        " NEVER describe the screen or repeat the question (never say 'The screen shows...'). "
        "Answer the question on screen directly in 1 to 2 crisp spoken sentences, including key concrete facts or numbers (such as exact length, date, formula, or complexity)."
    )
    history = [{"speaker": "Interviewer", "text": "Answer the question shown on screen directly with key facts."}]
    return prompt, history


def gemini_contents(history):
    contents = []
    for turn in history:
        speaker = turn["speaker"]
        role = "user" if speaker == "Interviewer" else "model"
        text = f"{speaker}: {turn['text']}"
        if contents and contents[-1]["role"] == role:
            contents[-1]["parts"].append({"text": text})
        else:
            contents.append({"role": role, "parts": [{"text": text}]})
    if contents and contents[0]["role"] == "model":
        contents.insert(0, {"role": "user", "parts": [{"text": "The candidate previously said:"}]})
    if contents and contents[-1]["role"] == "model":
        contents.append({"role": "user", "parts": [{"text": "Answer the latest interviewer question."}]})
    return contents


def groq_messages(system_prompt, history):
    messages = [{"role": "system", "content": system_prompt}]
    for turn in history:
        role = "user" if turn["speaker"] == "Interviewer" else "assistant"
        text = f"{turn['speaker']}: {turn['text']}"
        if messages[-1]["role"] == role:
            messages[-1]["content"] += "\n" + text
        else:
            messages.append({"role": role, "content": text})
    if messages[-1]["role"] != "user":
        messages.append({"role": "user", "content": "Answer the latest interviewer question."})
    return messages


def answer_max_tokens(mode, style, has_image):
    if mode == "interview":
        if has_image:
            return 420
        return 220 if style == "concise" else 340
    if has_image:
        return 380
    return 140 if style == "concise" else 240


def silence_hallucination(text, wav, threshold):
    from .ai_audio import FRAME_BYTES, pcm_rms

    normalized = text.casefold().strip(" .!?…")
    if normalized not in ("thank you", "thanks for watching", "you") and any(c.isalnum() for c in text):
        return False
    samples = memoryview(wav)[44:]  # pcm_to_wav_bytes writes a standard 44-byte PCM header.
    return all(pcm_rms(samples[i:i + FRAME_BYTES]) < threshold * 2
               for i in range(0, len(samples), FRAME_BYTES))


def normalize_words(text: str) -> list[str]:
    text = re.sub(r"[\u0640\u064b-\u065f\u0670]", "", (text or "").lower())
    text = text.translate(str.maketrans("أإآىة", "ااايه"))
    return re.findall(r"[^\W_]+(?:'[^\W_]+)*", text, re.UNICODE)


def is_backchannel(text: str) -> bool:
    if any(mark in (text or "") for mark in ("?", "؟")):
        return False
    words = normalize_words(text)
    if not words:
        return True
    return len(words) <= 4 and all(w in BACKCHANNEL_WORDS for w in words)


def is_candidate_echo(text: str, recent_candidate_turns: deque, now: float | None = None,
                      window_s: float = 12.0) -> bool:
    if not recent_candidate_turns:
        return False
    probe = normalize_words(text)
    if len(probe) < 3:
        return False
    now_ts = monotonic() if now is None else now
    probe_text = " ".join(probe)
    union_words = set()
    for ts, cand_words, cand_text in recent_candidate_turns:
        if now_ts - ts > window_s:
            continue
        union_words.update(cand_words)
        if cand_text:
            candidate = f" {cand_text} "
            probe_phrase = f" {probe_text} "
            if probe_phrase in candidate or (len(cand_words) >= 3 and candidate in probe_phrase):
                return True
    if not union_words:
        return False
    overlap = sum(1 for w in probe if w in union_words) / len(probe)
    return overlap >= 0.7

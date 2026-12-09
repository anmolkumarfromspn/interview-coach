"""AI Interview Coach backend.

Run from the backend folder:
    .venv/bin/uvicorn main:app --reload
Then open http://127.0.0.1:8000/ (the frontend is served from the same address).
"""

import json
import logging
import math
import re
import secrets
import threading
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Optional

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel
from starlette.exceptions import HTTPException as StarletteHTTPException

import llm_service
import prompts

MAX_QUESTIONS = 6
TOPIC_MAX = 80
ANSWER_MAX = 2000
DIFFICULTIES = ("Easy", "Medium", "Hard")
PASS_MARK = 60
SESSION_TTL_SECONDS = 3 * 60 * 60

FRONTEND_DIR = Path(__file__).resolve().parent.parent / "frontend"

# What the user sees when something goes wrong.
MSG_TOPIC = f"Enter a topic between 1 and {TOPIC_MAX} characters."
MSG_DIFFICULTY = "Choose Easy, Medium or Hard."
MSG_ANSWER_EMPTY = "Type an answer before you press Send."
MSG_ANSWER_LONG = f"Your answer is too long. Keep it under {ANSWER_MAX} characters."
MSG_BAD_REQUEST = "That request was not accepted. Check what you typed and try again."
MSG_LOST = "This interview was lost because the server restarted. Reload the page to start a new one."
MSG_FINISHED = "This interview is already finished. Press See my report."
MSG_IN_PROGRESS = "Your last answer is still being processed. Wait a moment."
MSG_NO_ANSWERS = "Answer at least one question before asking for your report."
MSG_BUSY = "The interviewer is busy right now. Wait a few seconds and try again."
MSG_NOT_SET_UP = "The interviewer is not set up on this server yet. Please try again later."
MSG_LLM_FAILED = "The interviewer could not reply just now. Try again."
MSG_REPORT_FAILED = "Your report could not be written this time. Press the button again to retry."
MSG_SERVER = "Something went wrong on the server. Try again."

logging.basicConfig(level=logging.INFO)
log = logging.getLogger("interview_coach")

app = FastAPI(title="AI Interview Coach")


# ---------- Sessions (in memory: they are lost when the server restarts) ----------

@dataclass
class Session:
    topic: str
    difficulty: str
    history: list = field(default_factory=list)  # chat messages sent to the model
    transcript: list = field(default_factory=list)  # (speaker, text) pairs for the report
    question_number: int = 0
    answered: int = 0
    done: bool = False
    report: Optional[dict] = None
    created: float = field(default_factory=time.time)
    lock: threading.Lock = field(default_factory=threading.Lock)


sessions: dict[str, Session] = {}


def get_session(session_id: str) -> Session:
    session = sessions.get(session_id)
    if session is None:
        raise ApiError(404, MSG_LOST)
    return session


def prune_old_sessions():
    cutoff = time.time() - SESSION_TTL_SECONDS
    for session_id in [sid for sid, s in sessions.items() if s.created < cutoff]:
        sessions.pop(session_id, None)


# ---------- Errors: always JSON {"error": "<message for the user>"} ----------

class ApiError(Exception):
    def __init__(self, status: int, message: str):
        super().__init__(message)
        self.status = status
        self.message = message


@app.exception_handler(ApiError)
async def on_api_error(request: Request, exc: ApiError):
    return JSONResponse(status_code=exc.status, content={"error": exc.message})


@app.exception_handler(RequestValidationError)
async def on_validation_error(request: Request, exc: RequestValidationError):
    fields = {str(err["loc"][-1]) for err in exc.errors() if err.get("loc")}
    if "topic" in fields:
        message = MSG_TOPIC
    elif "difficulty" in fields:
        message = MSG_DIFFICULTY
    elif "answer" in fields:
        message = MSG_ANSWER_EMPTY
    elif "sessionId" in fields:
        message = MSG_LOST
    else:
        message = MSG_BAD_REQUEST
    return JSONResponse(status_code=400, content={"error": message})


@app.exception_handler(StarletteHTTPException)
async def on_http_error(request: Request, exc: StarletteHTTPException):
    message = exc.detail if isinstance(exc.detail, str) else MSG_SERVER
    return JSONResponse(status_code=exc.status_code, content={"error": message})


@app.exception_handler(Exception)
async def on_unexpected_error(request: Request, exc: Exception):
    log.exception("Unexpected error on %s", request.url.path)
    return JSONResponse(status_code=500, content={"error": MSG_SERVER})


# ---------- Talking to the model ----------

def ask_model(messages: list) -> str:
    try:
        return llm_service.complete(messages)
    except llm_service.LLMBusyError as exc:
        log.warning("Model busy: %s", exc)
        raise ApiError(503, MSG_BUSY) from None
    except llm_service.LLMConfigError as exc:
        log.error("Model not set up: %s", exc)
        raise ApiError(500, MSG_NOT_SET_UP) from None
    except llm_service.LLMError as exc:
        log.error("Model failed: %s", exc)
        raise ApiError(502, MSG_LLM_FAILED) from None


def extract_json(text: str) -> Optional[dict]:
    """Find a JSON object in the model's text, allowing for code fences or extra words."""
    text = text.strip()
    fenced = re.search(r"```(?:json)?\s*(.*?)```", text, re.DOTALL)
    if fenced:
        text = fenced.group(1).strip()
    start, end = text.find("{"), text.rfind("}")
    if start == -1 or end <= start:
        return None
    try:
        data = json.loads(text[start : end + 1])
    except json.JSONDecodeError:
        return None
    return data if isinstance(data, dict) else None


def parse_turn(raw: str, first: bool) -> dict:
    """Turn the interviewer's reply into feedback, tone and message."""
    data = extract_json(raw)
    if data is None:
        # The model ignored the JSON format: show its text as the message.
        message, feedback, tone = raw.strip(), None, "neutral"
    else:
        message = data.get("message")
        message = message.strip() if isinstance(message, str) else ""
        feedback = data.get("feedback")
        feedback = feedback.strip()[:40] if isinstance(feedback, str) and feedback.strip() else None
        tone = data.get("tone") if data.get("tone") in ("good", "neutral") else "neutral"
    if not message:
        log.error("Interviewer reply had no message: %r", raw[:300])
        raise ApiError(502, MSG_LLM_FAILED)
    if first:
        feedback = None
    return {"feedback": feedback, "tone": tone, "message": message}


def parse_report(raw: str) -> Optional[dict]:
    """Check the report: a score from 0 to 100, a verdict and three lists. None if unusable."""
    data = extract_json(raw)
    if data is None:
        return None
    score = data.get("score")
    if isinstance(score, str):
        try:
            score = float(score.strip())
        except ValueError:
            return None
    if isinstance(score, bool) or not isinstance(score, (int, float)) or not math.isfinite(score):
        return None
    score = max(0, min(100, round(score)))

    lists = {}
    for key in ("strengths", "improvements", "revise"):
        items = data.get(key)
        if not isinstance(items, list):
            return None
        lists[key] = [item.strip()[:300] for item in items if isinstance(item, str) and item.strip()][:5]

    # The verdict always follows the score, whatever the model wrote.
    verdict = "Pass" if score >= PASS_MARK else "Fail"
    return {"score": score, "verdict": verdict, **lists}


def assistant_message(turn: dict) -> dict:
    return {"role": "assistant", "content": json.dumps(turn)}


def turn_reply(session: Session, turn: dict) -> dict:
    return {
        "feedback": turn["feedback"],
        "tone": turn["tone"],
        "message": turn["message"],
        "questionNumber": session.question_number,
        "maxQuestions": MAX_QUESTIONS,
        "done": session.done,
    }


# ---------- API ----------

class StartRequest(BaseModel):
    topic: str
    difficulty: str


class AnswerRequest(BaseModel):
    sessionId: str
    answer: str


class ReportRequest(BaseModel):
    sessionId: str


@app.get("/api/health")
def health():
    return {"status": "ok", "llmConfigured": llm_service.is_configured()}


@app.post("/api/start")
def start(req: StartRequest):
    topic = " ".join(req.topic.split())
    if not 1 <= len(topic) <= TOPIC_MAX:
        raise ApiError(400, MSG_TOPIC)
    if req.difficulty not in DIFFICULTIES:
        raise ApiError(400, MSG_DIFFICULTY)

    prune_old_sessions()
    session = Session(topic=topic, difficulty=req.difficulty)
    session.history = [
        {
            "role": "system",
            "content": prompts.INTERVIEWER_PROMPT.format(
                topic=topic, difficulty=req.difficulty, max_questions=MAX_QUESTIONS
            ),
        },
        {"role": "user", "content": prompts.FIRST_TURN.format(max_questions=MAX_QUESTIONS)},
    ]

    turn = parse_turn(ask_model(session.history), first=True)
    session.history.append(assistant_message(turn))
    session.transcript.append(("Interviewer", turn["message"]))
    session.question_number = 1

    session_id = secrets.token_urlsafe(16)
    sessions[session_id] = session
    return {"sessionId": session_id, **turn_reply(session, turn)}


@app.post("/api/answer")
def answer(req: AnswerRequest):
    session = get_session(req.sessionId)
    text = req.answer.strip()
    if not text:
        raise ApiError(400, MSG_ANSWER_EMPTY)
    if len(text) > ANSWER_MAX:
        raise ApiError(400, MSG_ANSWER_LONG)

    if not session.lock.acquire(blocking=False):
        raise ApiError(409, MSG_IN_PROGRESS)
    try:
        if session.done:
            raise ApiError(409, MSG_FINISHED)

        # The server, not the model, decides when the interview ends.
        is_last = session.question_number >= MAX_QUESTIONS
        if is_last:
            note = prompts.FINAL_TURN
        else:
            note = prompts.NEXT_TURN.format(number=session.question_number + 1, max_questions=MAX_QUESTIONS)

        user_message = {"role": "user", "content": text}
        raw = ask_model(session.history + [user_message, {"role": "system", "content": note}])
        turn = parse_turn(raw, first=False)

        # Only save the answer once the model has replied, so a failed call can simply be retried.
        session.history += [user_message, assistant_message(turn)]
        session.transcript += [("Candidate", text), ("Interviewer", turn["message"])]
        session.answered += 1
        if is_last:
            session.done = True
        else:
            session.question_number += 1
        return turn_reply(session, turn)
    finally:
        session.lock.release()


@app.post("/api/report")
def report(req: ReportRequest):
    session = get_session(req.sessionId)

    if not session.lock.acquire(blocking=False):
        raise ApiError(409, MSG_IN_PROGRESS)
    try:
        if session.report is not None:
            return session.report
        if session.answered == 0:
            raise ApiError(400, MSG_NO_ANSWERS)

        transcript = "\n\n".join(f"{speaker}: {text}" for speaker, text in session.transcript)
        messages = [
            {
                "role": "system",
                "content": prompts.REPORT_PROMPT.format(
                    topic=session.topic,
                    difficulty=session.difficulty,
                    answered=session.answered,
                    max_questions=MAX_QUESTIONS,
                    pass_mark=PASS_MARK,
                ),
            },
            {"role": "user", "content": f"Transcript:\n\n{transcript}"},
        ]

        # If the report is not valid JSON, ask once more before giving up.
        result = None
        for attempt in range(2):
            raw = ask_model(messages)
            result = parse_report(raw)
            if result is not None:
                break
            log.warning("Report was not valid JSON (attempt %d): %r", attempt + 1, raw[:300])
            messages = messages + [
                {"role": "assistant", "content": raw},
                {"role": "user", "content": prompts.REPORT_RETRY},
            ]
        if result is None:
            raise ApiError(502, MSG_REPORT_FAILED)

        session.report = result
        session.done = True
        return result
    finally:
        session.lock.release()


# Serve the frontend from the same address, so its fetch("/api/...") calls work.
if FRONTEND_DIR.is_dir():
    app.mount("/", StaticFiles(directory=FRONTEND_DIR, html=True), name="frontend")

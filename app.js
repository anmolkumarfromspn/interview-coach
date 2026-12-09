'use strict';

// There is no backend yet: when true, all replies are faked in this file.
const USE_MOCK = false;

const TOPIC_MAX = 80;
const DIFFICULTIES = ['Easy', 'Medium', 'Hard'];
const DEFAULT_MAX_QUESTIONS = 6;

// ---------- Page elements ----------

const byId = (id) => document.getElementById(id);

const els = {
  banner: byId('error-banner'),
  bannerText: byId('error-text'),
  bannerClose: byId('error-close'),
  headerMeta: byId('header-meta'),
  screens: {
    setup: byId('screen-setup'),
    interview: byId('screen-interview'),
    report: byId('screen-report'),
  },
  setupForm: byId('setup-form'),
  topic: byId('topic'),
  topicCount: byId('topic-count'),
  startBtn: byId('start-btn'),
  status: byId('status-text'),
  progress: byId('progress-bar'),
  chat: byId('chat'),
  answerForm: byId('answer-form'),
  answer: byId('answer'),
  sendBtn: byId('send-btn'),
  endEarly: byId('end-early'),
  finished: byId('finished'),
  reportBtn: byId('report-btn'),
  scoreCard: byId('score-card'),
  scoreValue: byId('score-value'),
  verdict: byId('verdict'),
  scoreBar: byId('score-bar'),
  reportMeta: byId('report-meta'),
  strengths: byId('strengths'),
  improvements: byId('improvements'),
  revise: byId('revise'),
  newBtn: byId('new-btn'),
  retryBtn: byId('retry-btn'),
};

// ---------- State ----------

function freshState() {
  return { sessionId: null, topic: '', difficulty: '', questionNumber: 0, maxQuestions: 0, done: false };
}

let state = freshState();
let waiting = false;

// ---------- Fake backend (USE_MOCK) ----------

function mockApi() {
  const MAX = 3;
  const wait = () => new Promise((resolve) => setTimeout(resolve, 600 + Math.random() * 600));

  const followUps = [
    {
      feedback: 'Good start',
      tone: 'good',
      message: 'Thanks. Now give a concrete example where that idea solves a real problem, and walk me through it step by step.',
      questionNumber: 2,
      done: false,
    },
    {
      feedback: 'Partly right',
      tone: 'neutral',
      message: 'You covered the main steps but skipped the edge cases. Last question: what is a common mistake people make here, and how would you avoid it?',
      questionNumber: 3,
      done: false,
    },
    {
      feedback: 'Strong answer',
      tone: 'good',
      message: 'Clear and practical. That was the last question, thank you.',
      questionNumber: 3,
      done: true,
    },
  ];

  const report = {
    score: 72,
    verdict: 'Pass',
    strengths: [
      'Explained the core idea clearly and in your own words.',
      'Gave a concrete example and walked through it in order.',
      'Named a real mistake and a sensible way to avoid it.',
    ],
    improvements: [
      'Cover edge cases before you are asked about them.',
      'Back up claims about speed or cost with a number or a short example.',
      'Lead with the answer, then explain. Some answers ran long.',
    ],
    revise: ['Edge cases', 'Common mistakes', 'Trade-offs', 'Worked examples', 'Core definitions'],
  };

  let turn = 0;

  return {
    async start(topic, difficulty) {
      await wait();
      turn = 0;
      return {
        sessionId: 'mock-' + Date.now(),
        feedback: null,
        message: `Let's begin with a ${difficulty.toLowerCase()} question on ${topic}. What is one core idea you would explain to a beginner, and why does it matter?`,
        questionNumber: 1,
        maxQuestions: MAX,
        done: false,
      };
    },
    async answer() {
      await wait();
      const reply = followUps[Math.min(turn, followUps.length - 1)];
      turn += 1;
      return { ...reply, maxQuestions: MAX };
    },
    async report() {
      await wait();
      return JSON.parse(JSON.stringify(report));
    },
  };
}

// ---------- Real backend (used when USE_MOCK is false) ----------

function messageForStatus(status) {
  if (status === 429 || status === 503) return 'The interviewer is busy right now. Wait a few seconds and try again.';
  if (status === 404) return 'This interview was lost, probably because the server restarted. Please start a new one.';
  if (status === 400) return 'That request was not accepted. Check what you typed and try again.';
  return 'Something went wrong on the server. Try again.';
}

function realApi() {
  async function post(path, body) {
    let res;
    try {
      res = await fetch(path, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify(body),
      });
    } catch {
      throw new Error('Could not reach the server. Check your connection and try again.');
    }
    let data = null;
    try {
      data = await res.json();
    } catch {
      // Handled below.
    }
    if (!res.ok) {
      throw new Error(data && typeof data.error === 'string' ? data.error : messageForStatus(res.status));
    }
    if (!data) throw new Error('The server sent a reply that could not be read. Try again.');
    return data;
  }

  return {
    start: (topic, difficulty) => post('/api/start', { topic, difficulty }),
    answer: (sessionId, answer) => post('/api/answer', { sessionId, answer }),
    report: (sessionId) => post('/api/report', { sessionId }),
  };
}

const api = USE_MOCK ? mockApi() : realApi();

// ---------- Checking replies ----------

function checkReply(data, needsSession) {
  const ok =
    data &&
    typeof data.message === 'string' &&
    Number.isInteger(data.questionNumber) &&
    typeof data.done === 'boolean' &&
    (!needsSession || typeof data.sessionId === 'string');
  if (!ok) throw new Error('The interviewer sent a reply that could not be read. Try again.');
  return data;
}

function checkReport(r) {
  const isList = (x) => Array.isArray(x) && x.every((item) => typeof item === 'string');
  const ok =
    r &&
    typeof r.score === 'number' &&
    r.score >= 0 &&
    r.score <= 100 &&
    (r.verdict === 'Pass' || r.verdict === 'Fail') &&
    isList(r.strengths) &&
    isList(r.improvements) &&
    isList(r.revise);
  if (!ok) throw new Error('The report could not be read. Try again.');
  return r;
}

// ---------- Screens and banner ----------

function showScreen(name) {
  for (const [key, el] of Object.entries(els.screens)) {
    el.hidden = key !== name;
  }
  window.scrollTo(0, 0);
}

function showError(message) {
  els.bannerText.textContent = message;
  els.banner.hidden = false;
}

function clearError() {
  els.banner.hidden = true;
  els.bannerText.textContent = '';
}

// Disables every action button while a reply is on its way.
function setWaiting(on) {
  waiting = on;
  els.startBtn.disabled = on;
  els.sendBtn.disabled = on;
  els.endEarly.disabled = on;
  els.reportBtn.disabled = on;
  els.retryBtn.disabled = on;
  els.newBtn.disabled = on;
  els.answer.readOnly = on;
}

async function runWhileWaiting(button, busyText, task) {
  if (waiting) return;
  clearError();
  const label = button.textContent;
  setWaiting(true);
  button.textContent = busyText;
  try {
    await task();
  } catch (err) {
    showError(err && err.message ? err.message : 'Something went wrong. Try again.');
  } finally {
    setWaiting(false);
    button.textContent = label;
  }
}

// ---------- Rendering (text only, never HTML) ----------

function addMessage(who, text, feedback, tone) {
  const msg = document.createElement('div');
  msg.className = who === 'ai' ? 'msg msg-ai' : 'msg msg-user';

  const label = document.createElement('div');
  label.className = 'msg-who';
  label.textContent = who === 'ai' ? 'Interviewer' : 'You';

  const bubble = document.createElement('div');
  bubble.className = 'bubble';

  if (typeof feedback === 'string' && feedback) {
    const tag = document.createElement('span');
    tag.className = tone === 'neutral' ? 'feedback feedback-neutral' : 'feedback';
    tag.textContent = feedback;
    bubble.append(tag);
  }

  const p = document.createElement('p');
  p.textContent = text;
  bubble.append(p);

  msg.append(label, bubble);
  els.chat.append(msg);
  msg.scrollIntoView({ block: 'nearest', behavior: 'smooth' });
  return msg;
}

function updateStatus() {
  if (state.done) {
    els.status.textContent = 'Interview finished';
    els.progress.style.width = '100%';
    return;
  }
  els.status.textContent = `Question ${state.questionNumber} of ${state.maxQuestions}`;
  els.progress.style.width = `${Math.min(100, (state.questionNumber / state.maxQuestions) * 100)}%`;
}

function applyReply(data) {
  state.questionNumber = data.questionNumber;
  state.maxQuestions = Number.isInteger(data.maxQuestions) ? data.maxQuestions : DEFAULT_MAX_QUESTIONS;
  state.done = data.done;
  addMessage('ai', data.message, data.feedback, data.tone);
  updateStatus();
  els.answerForm.hidden = state.done;
  els.finished.hidden = !state.done;
}

function fillList(container, items, tag) {
  const list = items.length ? items : ['Nothing noted.'];
  container.replaceChildren(
    ...list.map((text) => {
      const el = document.createElement(tag);
      el.textContent = text;
      return el;
    })
  );
}

function bandFor(score) {
  if (score < 33) return 'score-low';
  if (score <= 66) return 'score-mid';
  return 'score-high';
}

function renderReport(r) {
  const score = Math.round(r.score);
  els.scoreValue.textContent = String(score);
  els.scoreCard.classList.remove('score-low', 'score-mid', 'score-high');
  els.scoreCard.classList.add(bandFor(score));
  els.verdict.textContent = r.verdict;
  els.scoreBar.style.width = `${score}%`;

  const answered = state.done ? state.questionNumber : Math.max(0, state.questionNumber - 1);
  fillList(els.reportMeta, [state.topic, state.difficulty, `${answered} question${answered === 1 ? '' : 's'} answered`], 'span');
  fillList(els.strengths, r.strengths, 'li');
  fillList(els.improvements, r.improvements, 'li');
  fillList(els.revise, r.revise, 'li');
  els.headerMeta.textContent = 'Step 3 of 3';
}

// ---------- Actions ----------

function updateTopicCount() {
  els.topicCount.textContent = `${els.topic.value.trim().length} / ${TOPIC_MAX}`;
}

function startInterview(topic, difficulty, button) {
  return runWhileWaiting(button, 'Starting…', async () => {
    const data = checkReply(await api.start(topic, difficulty), true);
    state = { ...freshState(), sessionId: data.sessionId, topic, difficulty };
    els.chat.replaceChildren();
    els.answer.value = '';
    els.headerMeta.textContent = `${topic} · ${difficulty}`;
    showScreen('interview');
    applyReply(data);
    els.answer.focus();
  });
}

function sendAnswer() {
  if (waiting) return;
  const raw = els.answer.value;
  const answer = raw.trim();
  if (!answer) {
    showError('Type an answer before you press Send.');
    return;
  }
  runWhileWaiting(els.sendBtn, 'Sending…', async () => {
    const mine = addMessage('user', answer);
    els.answer.value = '';
    const typing = addMessage('ai', 'Thinking…');
    typing.classList.add('typing');
    try {
      const data = checkReply(await api.answer(state.sessionId, answer), false);
      typing.remove();
      applyReply(data);
      if (state.done) els.reportBtn.focus();
      else els.answer.focus();
    } catch (err) {
      // Put the answer back so nothing is lost and the user can send it again.
      typing.remove();
      mine.remove();
      els.answer.value = raw;
      throw err;
    }
  });
}

function loadReport(button) {
  runWhileWaiting(button, 'Writing report…', async () => {
    const report = checkReport(await api.report(state.sessionId));
    renderReport(report);
    showScreen('report');
  });
}

// ---------- Events ----------

els.bannerClose.addEventListener('click', clearError);

els.topic.addEventListener('input', updateTopicCount);

document.querySelectorAll('[data-topic]').forEach((chip) => {
  chip.addEventListener('click', () => {
    els.topic.value = chip.dataset.topic;
    updateTopicCount();
    els.topic.focus();
  });
});

els.setupForm.addEventListener('submit', (event) => {
  event.preventDefault();
  if (waiting) return;
  const topic = els.topic.value.trim();
  const difficulty = new FormData(els.setupForm).get('difficulty');
  if (topic.length < 1 || topic.length > TOPIC_MAX) {
    showError(`Enter a topic between 1 and ${TOPIC_MAX} characters.`);
    return;
  }
  if (!DIFFICULTIES.includes(difficulty)) {
    showError('Choose Easy, Medium or Hard.');
    return;
  }
  startInterview(topic, difficulty, els.startBtn);
});

els.answerForm.addEventListener('submit', (event) => {
  event.preventDefault();
  sendAnswer();
});

els.answer.addEventListener('keydown', (event) => {
  if (event.key === 'Enter' && (event.ctrlKey || event.metaKey)) {
    event.preventDefault();
    sendAnswer();
  }
});

els.endEarly.addEventListener('click', () => loadReport(els.endEarly));
els.reportBtn.addEventListener('click', () => loadReport(els.reportBtn));

els.newBtn.addEventListener('click', () => {
  clearError();
  state = freshState();
  els.headerMeta.textContent = 'Step 1 of 3';
  showScreen('setup');
  els.topic.focus();
});

els.retryBtn.addEventListener('click', () => {
  startInterview(state.topic, state.difficulty, els.retryBtn);
});

updateTopicCount();

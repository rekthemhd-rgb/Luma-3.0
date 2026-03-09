const WAKE_WORD = 'hey jarvis';
const proto = location.protocol === 'https:' ? 'wss' : 'ws';
const ws = new WebSocket(`${proto}://${location.host}/ws`);
ws.onmessage = ev => {
  try {
    const msg = JSON.parse(ev.data);
    const hud = document.getElementById('hud');
    hud.textContent = msg.message || '';
    hud.classList.remove('hidden');
  } catch (e) {
    console.error('WS message error', e);
  }
};

const sessionId = self.crypto.randomUUID();
let videoEl;

function startWakeListener() {
  const SpeechRecognition = window.SpeechRecognition || window.webkitSpeechRecognition;
  if (!SpeechRecognition) return;
  const rec = new SpeechRecognition();
  rec.lang = 'en-US';
  rec.continuous = true;
  rec.onresult = e => {
    const text = e.results[e.resultIndex][0].transcript.toLowerCase();
    if (text.includes(WAKE_WORD)) {
      rec.stop();
      startCommandRecognition();
    }
  };
  rec.onend = () => rec.start();
  rec.start();
}

function startCommandRecognition() {
  const SpeechRecognition = window.SpeechRecognition || window.webkitSpeechRecognition;
  if (!SpeechRecognition) return;
  const rec = new SpeechRecognition();
  rec.lang = 'en-US';
  rec.continuous = false;
  rec.onresult = async e => {
    const text = e.results[0][0].transcript;
    try {
      const resp = await fetch('/assistant/command', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ text, channel: 'voice', push_to_talk: true }),
      });
      const data = await resp.json();
      const hud = document.getElementById('hud');
      hud.textContent = data.text || '';
      hud.classList.remove('hidden');
    } catch (err) {
      console.error('assistant error', err);
    } finally {
      startWakeListener();
    }
  };
  rec.onend = () => startWakeListener();
  rec.start();
}

startWakeListener();
startCamera();

if ('serviceWorker' in navigator) {
  navigator.serviceWorker.register('sw.js');
}

async function startCamera() {
  try {
    const stream = await navigator.mediaDevices.getUserMedia({ video: true });
    videoEl = document.getElementById('camera');
    videoEl.srcObject = stream;
    setInterval(captureFrame, 5000);
  } catch (e) {
    console.error('camera error', e);
  }
}

function captureFrame() {
  if (!videoEl) return;
  const canvas = document.createElement('canvas');
  canvas.width = videoEl.videoWidth;
  canvas.height = videoEl.videoHeight;
  const ctx = canvas.getContext('2d');
  ctx.drawImage(videoEl, 0, 0);
  canvas.toBlob(async blob => {
    const form = new FormData();
    form.append('file', blob, 'frame.jpg');
    try {
      const resp = await fetch('/vision/identify', { method: 'POST', body: form });
      const data = await resp.json();
      if (data.label) {
        const hud = document.getElementById('hud');
        hud.textContent = data.info || data.label;
        hud.classList.remove('hidden');
      }
    } catch (err) {
      console.error('vision error', err);
    }
  }, 'image/jpeg', 0.7);
}


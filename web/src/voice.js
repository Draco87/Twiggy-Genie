/** Speech in and out with the browser's own speech service: no keys, no audio on our server. */
const Recognition = window.SpeechRecognition || window.webkitSpeechRecognition;
const synth = window.speechSynthesis;
export const canListen = Boolean(Recognition);
export const canSpeak = Boolean(synth);
synth?.getVoices(); // the list loads in the background, so ask early

const PROBLEMS = {
  "not-allowed": "The microphone is blocked. Allow it for this site in your browser, then try again.",
  "service-not-allowed": "This browser has speech recognition turned off. Try Chrome, Edge or Safari, or type instead.",
  "audio-capture": "No microphone was found. Connect one, or type instead.",
  "no-speech": "I didn't hear anything. Tap the mic and speak, or type instead.",
  "language-not-supported": "This browser can't listen in that language. Pick the other one, or type instead.",
  network: "Speech recognition isn't reachable in this browser. Try Chrome or Edge, or type instead.",
};

/**
 * Listen to one sentence. onText gets the words so far; onEnd gets {text, final, problem} once.
 * Only `final` words are certain enough to send. Returns {stop, abort}; abort never calls onEnd.
 */
export function listen(lang, { onText, onEnd }) {
  const rec = new Recognition();
  rec.lang = lang;
  rec.interimResults = true;
  let text = "", final = false, problem = "", over = false;
  const finish = () => {
    if (over) return;
    over = true;
    onEnd({ text, final: final && !problem, problem });
  };
  rec.onresult = (e) => {
    if (over) return;
    const results = Array.from(e.results);
    text = results.map((r) => r[0].transcript.trim()).filter(Boolean).join(" ");
    final = results.every((r) => r.isFinal);
    onText(text);
  };
  rec.onerror = (e) => { problem = PROBLEMS[e.error] || "Listening stopped. Try again, or type instead."; };
  rec.onend = finish;
  try {
    rec.start();
  } catch {
    problem = PROBLEMS["service-not-allowed"];
    setTimeout(finish);
  }
  return { stop: () => rec.stop(), abort: () => { over = true; rec.abort(); } };
}

const HINDI = /[\u0900-\u097F]/;

function voiceFor(hindi) {
  const lang = (v) => v.lang.replace("_", "-").toLowerCase();
  const voices = synth.getVoices();
  if (hindi) return voices.find((v) => lang(v).startsWith("hi"));
  return voices.find((v) => lang(v) === "en-in") || voices.find((v) => lang(v).startsWith("en"));
}

export const hush = () => synth?.cancel();

/** iPhones only allow speech that starts from a tap, so the mic tap unlocks the reply that comes later. */
export const unlock = () => synth?.speak(new SpeechSynthesisUtterance(""));

/** Read text aloud. Returns a problem to show, or "". */
export function speak(text) {
  if (!synth || !text.trim()) return "";
  hush();
  const hindi = HINDI.test(text);
  const voice = voiceFor(hindi);
  if (hindi && !voice && synth.getVoices().length) return "This device has no Hindi voice, so this reply can't be read aloud.";
  const spoken = text.replace(/₹\s?([\d,]+)/g, (_, n) => `${n.replace(/,/g, "")} ${hindi ? "रुपये" : "rupees"}`);
  // Chrome goes silent partway through long speech, so queue it a sentence at a time.
  for (const part of spoken.split(/(?<=[.!?।])\s+|\n+/).filter((s) => s.trim())) {
    const u = new SpeechSynthesisUtterance(part);
    u.lang = voice?.lang || (hindi ? "hi-IN" : "en-IN");
    if (voice) u.voice = voice;
    synth.speak(u);
  }
  return "";
}

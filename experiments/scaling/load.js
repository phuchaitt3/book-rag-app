// Chat and read users as in experiments/load/k6/chat_reads.js, in steps: STEPS="20:45,160:150"
// is 20 + 20 users held for 45 s, then 160 + 160 for 150 s, each after a 15 s rise. One line per
// request goes to the console log: kind, start (ms), response start (ms), total (ms), ok.
import http from 'k6/http';
import { sleep } from 'k6';

const API = __ENV.API;
const books = JSON.parse(open('/load/.data/books.json'));
const H = { headers: { 'X-Dev-User': 'load-user', 'Content-Type': 'application/json' }, timeout: '60s' };
const QUESTIONS = ['Người dân sống bằng nghề gì?', 'Mùa màng phụ thuộc vào đâu?',
  'Đê điều được xây để làm gì?', 'Thương mại ở làng xã ra sao?', 'Chữ Nôm là gì?'];
const stages = __ENV.STEPS.split(',').flatMap((s) => {
  const [n, hold] = s.split(':').map(Number);
  return [{ duration: '15s', target: n }, { duration: `${hold}s`, target: n }];
});
const users = (exec) => ({ executor: 'ramping-vus', exec, startVUs: 0, stages, gracefulStop: '40s',
  gracefulRampDown: '40s' });
export const options = { scenarios: { chat: users('chat'), reads: users('reads') } };
// Random pauses, half to one and a half times the mean: with equal ones, readers held up together
// ask again together, in waves (PREREG-512.md, "Changes").
const pause = (mean) => sleep(mean * (0.5 + Math.random()));
const pick = (a) => a[Math.floor(Math.random() * a.length)];
const row = (kind, t, r, ok) => console.log(
  [kind, t, r.timings.waiting.toFixed(2), r.timings.duration.toFixed(2), ok ? 1 : 0, r.status].join(','));

export function setup() { console.log(`start,${Date.now()}`); }

export function chat() {
  const t = Date.now();
  const r = http.post(`${API}/books/${pick(books)}/chat`,
    JSON.stringify({ question: pick(QUESTIONS), top_k: 6 }), H);
  row('chat', t, r, r.status === 200 && String(r.body).includes('event: done') &&
    !String(r.body).includes('"abstained": true'));
  pause(10);
}

export function reads() {
  for (const path of ['/books', `/books/${pick(books)}`]) {
    const t = Date.now();
    const r = http.get(API + path, H);
    row('read', t, r, r.status === 200);
  }
  pause(3);
}

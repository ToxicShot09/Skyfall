// Skyfall's site. No libraries and no requests: the page asks nothing of anyone.
{
const $ = s => document.querySelector(s), $$ = s => [...document.querySelectorAll(s)];
const calm = matchMedia('(prefers-reduced-motion: reduce)').matches;

// ---- The logo: squares inside squares, each turned by one angle, the twist.
// The same maths as host/Sources/Skyfall/Mark.swift and desktop/skyfall_desktop/mark.py.
const draw = (svg, twist, turn = 0, scale = 1, count = 5) => {
  while (svg.childElementCount < count) svg.append(document.createElementNS('http://www.w3.org/2000/svg', 'polygon'));
  const a = twist * Math.PI / 180, shrink = 1 / (Math.cos(a) + Math.sin(a));
  let edge = 80 * scale;
  for (let n = 0; n < count; n++) {
    const h = edge / 2, r = a * n + turn * Math.PI / 180, c = Math.cos(r), s = Math.sin(r);
    svg.children[n].setAttribute('points', [[-h, -h], [h, -h], [h, h], [-h, h]].map(([x, y]) => `${(x * c - y * s).toFixed(2)},${(x * s + y * c).toFixed(2)}`).join(' '));
    edge *= shrink;
  }
};
const voice = t => Math.max(0, Math.min(1, .42 + .3 * Math.sin(t * 6.1) * Math.sin(t * 1.7) + .22 * Math.sin(t * 11.3) * Math.sin(t * .9)));
const REST = { starting: 8, thinking: 42, listening: 36 }; // how it is drawn when nothing may move
class Mark {
  constructor(svg, mode = 'still') {
    Object.assign(this, { svg, twist: 20, turn: 0, goal: 0, scale: 1, seen: true });
    this.set(mode); draw(svg, calm ? REST[mode] || 20 : 20);
    Mark.all.push(this); Mark.eye.observe(svg);
  }
  set(mode) {
    if (mode === 'acting') this.goal += 90;
    if (mode === this.mode) return;
    this.mode = mode; this.t = 0;
    if (mode === 'done') this.twist = 58;
    if (calm) draw(this.svg, REST[mode] || 20);
  }
  step(dt) {
    const t = this.t += dt, level = voice(t);
    const [goal, size, speed] = { thinking: [27 + 17 * Math.sin(t * 2.4 - .4), 1, 9], listening: [14 + 40 * level, .94 + .14 * level, 18], acting: [24, 1, 9], waiting: [20, 1 + .06 * Math.sin(t * 3), 9] }[this.mode] || [20, 1, 6];
    const ease = (from, to, k) => from + (to - from) * (1 - Math.exp(-dt * k));
    this.twist = ease(this.twist, goal, speed); this.scale = ease(this.scale, size, 12); this.turn = ease(this.turn, this.goal, 11);
    draw(this.svg, this.twist, this.turn, this.scale);
  }
}
Mark.all = [];
Mark.eye = new IntersectionObserver(all => all.forEach(e => { const m = Mark.all.find(m => m.svg === e.target); if (m) m.seen = e.isIntersecting; }));
let last = 0, beat = 0;
const frame = now => {
  const dt = Math.min((now - last) / 1000, .1); last = now;
  for (const m of Mark.all) if (m.seen) m.step(dt);
  if (now - beat > 50) { beat = now; for (const w of $$('.wave')) { w.append(w.firstElementChild); w.lastElementChild.style.height = 4 + 22 * voice(now / 1000) + 'px'; } }
  requestAnimationFrame(frame);
};
if (!calm) requestAnimationFrame(now => { last = now; frame(now); });

// ---- The panel: the app's own window, drawn live.
const icon = (d, full) => `<svg class="i" viewBox="0 0 24 24" aria-hidden="true">${full ? `<path class="f" d="${d}"/>` : `<path d="${d}"/>`}</svg>`;
const I = {
  more: icon('M4 10.5h3v3H4zM10.5 10.5h3v3h-3zM17 10.5h3v3h-3z', 1), less: icon('M5 12h14'), close: icon('M6 6l12 12M18 6L6 18'),
  pause: icon('M6 5h4v14H6zM14 5h4v14h-4z', 1), stop: icon('M5 5h14v14H5z', 1), mic: icon('M12 3a3 3 0 0 0-3 3v5a3 3 0 0 0 6 0V6a3 3 0 0 0-3-3zM6 11a6 6 0 0 0 12 0M12 17v4'),
  check: icon('M5 13l4.5 4.5L19 7'), eye: icon('M2.5 12S6 5.5 12 5.5 21.5 12 21.5 12 18 18.5 12 18.5 2.5 12 2.5 12zM12 9.5a2.5 2.5 0 1 0 0 5 2.5 2.5 0 0 0 0-5'), click: icon('M10 10l10 4-4.5 1.8L13.5 20zM4 10h2M10 4v2M5.5 5.5L7 7'), app: icon('M4 5h16v14H4zM4 9h16'),
  next: icon('M9 6l6 6-6 6'), updown: icon('M8 10l4-4 4 4M8 14l4 4 4-4'), again: icon('M20 12a8 8 0 1 1-2.6-5.9M20 4v4h-4'),
};
const KEYS = /Mac|iP(hone|ad)/.test(navigator.userAgent) ? 'right ⌥' : 'right Ctrl';
const away = I.more + I.less + I.close, busy = I.pause + I.stop + I.less;
const keys = '<span><kbd>esc</kbd><kbd>esc</kbd> to stop</span>';
const button = (live, text, what, solid) => live ? `<button type="button" class="pb${solid ? ' solid' : ''}" data-do="${what}">${text}</button>` : `<span class="pb${solid ? ' solid' : ''}">${text}</span>`;
// name: (what it needs) => [title, colour, what the logo does, buttons, the rest]
const CARD = {
  ready: () => ['Skyfall', '', 'still', away, `<div class="field">What should I do?${I.mic}</div><div class="row"><b>Act for me</b><span>Hold <kbd>${KEYS}</kbd> to talk</span></div>`],
  listening: o => ['Listening', 'blue', 'listening', '', `<p class="words">${o.words || ''}</p><div class="row"><div class="wave">${Array.from({ length: 40 }, (_, n) => `<i style="height:${4 + 22 * voice(n * .05)}px"></i>`).join('')}</div>Let go to send</div>`],
  working: o => ['Working', '', o.acting ? 'acting' : 'thinking', busy, `<p class="task">${o.task}</p><ul class="steps">${(o.done || []).slice(-1).map(s => `<li>${I.check}${s}</li>`).join('')}<li class="${o.acting ? 'now' : 'wait'}">${o.acting ? (o.icon || I.click) + o.acting : I.eye + (o.done ? 'Choosing the next step' : 'Looking at your screen')}</li></ul><div class="row"><span>${I.next}Step ${o.n || 1} · ${o.time || '2 s'}</span>${keys}</div>`],
  approval: o => ['Needs your OK', 'amber', 'waiting', 'Stop task', `<p class="ask">${o.ask}</p><p class="why">${o.why}</p><div class="two">${button(o.live, 'Don’t allow', 'no')}${button(o.live, 'Allow', 'yes', 1)}</div>`],
  guide: o => ['Your turn', 'amber', 'waiting', 'Stop task', `<p class="ask">${o.ask}</p><p class="why">Do this step yourself. Skyfall will not click or type.</p><div class="two">${button(0, 'Skip')}${button(0, 'I did it', '', 1)}</div>`],
  done: o => ['Done', 'green', 'done', away, `<p class="why" style="margin:0">${o.task}</p><p class="said">${o.said}</p><div class="row"><span>${I.next}${o.steps}</span>${o.live ? `<button type="button" class="again" data-do="again">${I.again}Run again</button>` : `<span class="again">${I.again}Run again</span>`}</div><div class="field">Ask a follow-up, or something new${I.mic}</div>`],
};
class Panel {
  constructor(box, label) {
    this.box = box;
    if (label) { box.setAttribute('role', 'img'); box.setAttribute('aria-label', label); }
    box.innerHTML = '<div class="in"><div class="ph"><svg class="mark" viewBox="-50 -50 100 100" aria-hidden="true"></svg><b></b><span></span></div><div class="body"></div></div>';
    this.mark = new Mark(box.querySelector('.mark'));
    box.addEventListener('transitionend', e => { if (e.propertyName === 'height') box.style.height = ''; });
  }
  show(name, o = {}) {
    const [title, tone, mode, buttons, rest] = CARD[name](o), { box } = this, body = box.querySelector('.body'), from = box.offsetHeight;
    box.querySelector('b').textContent = title; box.querySelector('.ph span').innerHTML = buttons;
    box.dataset.tone = tone; box.classList.toggle('quietly', name === 'ready'); this.mark.set(mode);
    body.innerHTML = rest; body.classList.remove('new');
    const first = !this.name;
    if (this.name !== name) { void body.offsetWidth; body.classList.add('new'); }
    this.name = name;
    // from the old height to the new one, so it stays one window that changes shape
    box.style.height = ''; const to = box.offsetHeight;
    if (!calm && !first && from !== to) { box.style.height = from + 'px'; void box.offsetHeight; box.style.height = to + 'px'; }
  }
}

// ---- The opening: one real kind of task, up to the moment it needs the visitor.
const TASK = 'Tell Ruth that Thursday works', REPLY = 'Hi Ruth, Thursday at ten works for me.';
const TYPE = `Click the “Message” field and type “${REPLY}”`, SEND = 'Click the “Send” button', WHY = 'Asking because the target mentions “send”.';
{
  const stage = $('#stage'), hit = $('#hit'), edge = $('#edge'), mail = $('#mail'), reply = $('#reply'), typed = $('#typed'), demo = new Panel($('#demo'));
  draw(hit.firstElementChild, 20, 0, 1, 2);
  let seen = true, run = 0;
  const eye = new IntersectionObserver(([e]) => { seen = e.isIntersecting; }); eye.observe(stage);
  // waits only while the demo is on screen, and gives up when a newer run has begun
  const wait = (ms, me) => new Promise((ok, stop) => { const t = setInterval(() => { if (me !== run) { clearInterval(t); stop(); } else if (seen && !document.hidden && (ms -= 50) <= 0) { clearInterval(t); ok(); } }, 50); });
  const light = c => edge.style.setProperty('--glow', c);
  const mark = (el, text, box) => {
    const a = el.getBoundingClientRect(), b = stage.getBoundingClientRect();
    hit.style.transform = `translate(${a.left - b.left + a.width / 2}px,${a.top - b.top + a.height / 2}px)`;
    hit.style.setProperty('--w', a.width + 'px'); hit.style.setProperty('--h', (box ? a.height + 6 : 56) + 'px');
    hit.lastElementChild.textContent = text; hit.className = 'hit on' + (box ? ' box' : '');
  };
  const unmark = () => { hit.className = 'hit'; };
  const asks = () => { typed.textContent = REPLY; reply.classList.remove('typing'); demo.show('approval', { ask: SEND, why: WHY, live: 1 }); light('#ffad1fcc'); mark($('#send'), SEND, 1); };
  const play = async () => {
    const me = ++run;
    mail.classList.remove('gone'); typed.textContent = ''; unmark(); light('transparent');
    if (calm) return asks();
    demo.show('ready'); await wait(900, me);
    demo.show('listening');
    const words = $('#demo .words');
    for (const w of TASK.split(' ')) { words.textContent += (words.textContent ? ' ' : '') + w; await wait(260, me); }
    await wait(450, me);
    light('#4d8fffb0'); demo.show('working', { task: TASK }); await wait(1300, me);
    demo.show('working', { task: TASK, acting: TYPE, time: '4 s' }); mark(typed.parentElement, 'Click the “Message” field'); await wait(650, me);
    reply.classList.add('typing');
    for (const c of REPLY) { typed.textContent += c; await wait(0, me); }
    unmark(); await wait(350, me);
    demo.show('working', { task: TASK, done: [TYPE], n: 2, time: '6 s' }); await wait(1200, me);
    asks();
  };
  $('#demo').addEventListener('click', async e => {
    const what = e.target.closest('[data-do]')?.dataset.do;
    if (!what) return;
    if (what === 'again') return play().catch(() => {});
    const me = ++run, yes = what === 'yes';
    try {
      unmark(); light(yes ? '#4d8fffb0' : 'transparent');
      if (yes && !calm) { demo.show('working', { task: TASK, done: [TYPE], acting: SEND, n: 2, time: '7 s' }); mark($('#send'), SEND); await wait(750, me); unmark(); }
      if (yes) mail.classList.add('gone');
      light('transparent');
      demo.show('done', { task: TASK, said: yes ? 'I told Ruth that Thursday at ten works for you.' : 'I wrote the reply but did not send it. It is still in the message field.', steps: yes ? '2 steps · 8 s' : '1 step · 7 s', live: 1 });
      $('#demo [data-do=again]').focus({ preventScroll: true });
    } catch {}
  });
  addEventListener('resize', () => { if (demo.name === 'approval') mark($('#send'), SEND, 1); });
  play().catch(() => {});
}

// ---- A task, moment by moment.
const tones = { blue: ['#005cd1', '#ffffff'], ink: ['#121214', '#f7f7fa'], amber: ['#ffad1f', '#121214'], green: ['#0d6e30', '#ffffff'] };
const S = [
  ['Listening', 'blue', 'Hold a key and talk', 'Your words appear as you say them. You can type the task too.', 'listening', { words: TASK }],
  ['Thinking', 'ink', 'It picks one step at a time', 'The logo winds in and out while the model looks at your screen and decides.', 'working', { task: TASK }],
  ['Acting', 'ink', 'It points, then clicks', 'Two squares close in on the spot, and the logo makes a quarter turn.', 'working', { task: TASK, acting: TYPE, time: '4 s' }],
  ['Needs your OK', 'amber', 'It stops and asks you', 'You read the whole question, then allow it or say no.', 'approval', { ask: SEND, why: WHY }],
  ['Done', 'green', 'You get the answer', 'Open the list to see every step, run it again, or ask for something else.', 'done', { task: TASK, said: 'I told Ruth that Thursday at ten works for you.', steps: '2 steps · 8 s' }],
];
const nav = new Mark($('#navmark')), tint = { blue: '#66b3ff', amber: '#ffb34d', green: '#5cd687' };
let here = 'top', follow;
{
  const big = new Mark($('#big')), live = new Panel($('#live'), 'The Skyfall window'), sec = $('#states'), seg = $('#seg'), tour = $('#tour');
  let at = 0, timer, touring = !calm, over = false, seen = false;
  seg.innerHTML = S.map((s, n) => `<button type="button" data-n="${n}">${s[0]}</button>`).join('');
  const show = n => {
    at = n; const [, tone, title, text, card, o] = S[n];
    sec.style.setProperty('--field', tones[tone][0]); sec.style.setProperty('--on', tones[tone][1]);
    $('#st').textContent = title; $('#sp').textContent = text; live.show(card, o); big.set(live.mark.mode);
    [...seg.children].forEach((b, i) => b.setAttribute('aria-pressed', i === n));
    if (here === 'states') follow();
  };
  const plan = ms => { clearTimeout(timer); if (touring) timer = setTimeout(() => { if (seen && !over && !document.hidden) show((at + 1) % S.length); plan(2500); }, ms); };
  const label = () => { tour.setAttribute('aria-label', touring ? 'Pause the tour' : 'Play the tour'); tour.innerHTML = `<svg viewBox="0 0 24 24" aria-hidden="true"><path d="${touring ? 'M6 4h4v16H6zM14 4h4v16h-4z' : 'M7 4l13 8-13 8z'}"/></svg>`; };
  seg.addEventListener('click', e => { const b = e.target.closest('button'); if (b) { show(+b.dataset.n); plan(5000); } });
  tour.addEventListener('click', () => { touring = !touring; label(); plan(400); });
  $('#show').addEventListener('pointerenter', () => { over = true; }); $('#show').addEventListener('pointerleave', () => { over = false; });
  const eye = new IntersectionObserver(([e]) => { if (e.isIntersecting && !seen) plan(2500); seen = e.isIntersecting; }, { threshold: .4 }); eye.observe(sec);
  follow = () => {
    const [mode, c] = { private: ['thinking'], control: ['waiting', 'amber'], commands: ['listening', 'blue'], get: ['done', 'green'], states: [big.mode, S[at][1]] }[here] || ['still'];
    nav.set(mode); $('#navmark').style.color = tint[c] || '';
  };
  show(0); label();
}
// the logo in the bar shows the state of the part being read
const reading = new IntersectionObserver(all => all.forEach(e => { if (e.isIntersecting) { here = e.target.id; follow(); } }), { rootMargin: '-45% 0px -54% 0px' });
$$('main > section').forEach(s => reading.observe(s));

// ---- One task, three ways.
{
  const task = 'Turn on Do Not Disturb', open = 'Open System Settings', row = 'Click the “Focus” row in the sidebar';
  $('#modes').innerHTML = [['Act for me', 'Skyfall does the clicking and typing.'], ['Ask before each step', 'Nothing happens until you allow it.'], ['Guide me', 'Skyfall points and you click.']].map(([h, p]) => `<li><h3>${h}</h3><p>${p}</p><div class="panel"></div></li>`).join('');
  [['working', { task, done: [open], acting: row, n: 2, time: '6 s' }], ['approval', { ask: open, why: 'Asking because you asked to approve every step.' }], ['guide', { ask: row }]].forEach(([card, o], n) => new Panel($$('#modes .panel')[n], 'The Skyfall window in this mode').show(card, o));
}

// ---- Short commands, on a small browser.
{
  const pages = [
    ['Packing list', [['Passport', 'in the drawer'], ['Charger', 'kitchen'], ['Rain jacket', 'hall'], ['Walking shoes', 'hall'], ['Reading glasses', 'desk'], ['Sun cream', 'bathroom'], ['Water bottle', 'kitchen'], ['Camera', 'desk'], ['Spare socks', 'bedroom'], ['Toothbrush', 'bathroom'], ['Notebook', 'desk'], ['House keys', 'hall']]],
    ['Train times', [['07:12', 'platform 3'], ['07:42', 'platform 3'], ['08:12', 'platform 1'], ['08:42', 'platform 3'], ['09:12', 'platform 3'], ['10:12', 'platform 1'], ['11:12', 'platform 3'], ['12:12', 'platform 3'], ['13:12', 'platform 1'], ['14:12', 'platform 3'], ['15:12', 'platform 3']]],
    ['Soup recipe', [['Onions', '2'], ['Carrots', '3'], ['Red lentils', '200 g'], ['Stock', '1 litre'], ['Cumin', '1 spoon'], ['Lemon', '1'], ['Olive oil', '2 spoons'], ['Garlic', '2 cloves'], ['Salt', 'to taste'], ['Bread', 'to serve'], ['Yoghurt', 'to serve']]],
  ];
  const page = $('#page'), find = $('#find'), cmds = $('#cmds');
  let tab = 0, y = 0, zoom = 1, before;
  const move = () => { page.style.width = 100 / zoom + '%'; const room = Math.max(0, page.offsetHeight * zoom - page.parentElement.clientHeight); y = Math.max(0, Math.min(y, room)); page.style.transform = `translateY(${-y}px) scale(${zoom})`; };
  const turn = () => { $('#tabs').innerHTML = pages.map(([name], n) => `<span class="${n === tab ? 'on' : ''}">${name}</span>`).join(''); page.innerHTML = `<h3>${pages[tab][0]}</h3><ul>${pages[tab][1].map(([a, b]) => `<li>${a}<span>${b}</span></li>`).join('')}</ul>`; y = 0; zoom = 1; find.textContent = ''; move(); };
  const does = {
    'Scroll down': () => { y += 150; move(); }, 'Scroll up': () => { y -= 150; move(); }, 'Next tab': () => { tab = (tab + 1) % pages.length; turn(); }, 'Previous tab': () => { tab = (tab + pages.length - 1) % pages.length; turn(); },
    'Zoom in': () => { zoom = Math.min(1.75, zoom * 1.15); move(); }, 'Zoom out': () => { zoom = Math.max(.75, zoom / 1.15); move(); }, 'Type hello': () => { find.textContent += 'hello'; },
    'Again': () => { if (before) does[before](); },
  };
  cmds.innerHTML = Object.keys(does).map(c => `<button type="button" data-c="${c}">“${c}”</button>`).join('');
  cmds.addEventListener('click', e => { const b = e.target.closest('button'); if (!b) return; const c = b.dataset.c; does[c](); if (c !== 'Again') before = c; [...cmds.children].forEach(x => x.classList.toggle('ran', x === b)); });
  turn();
}

// ---- Get it.
{
  const raw = 'https://raw.githubusercontent.com/ToxicShot09/skyfall/main/install', sh = `curl -fsSL ${raw}.sh | bash`;
  const OS = {
    Mac: ['Paste this into Terminal', sh, 'You need an Apple silicon Mac with 16 GB of memory and macOS 14 or later.', [['Open it from any app', 'Shift Option Space'], ['Talk', 'hold right Option'], ['Stop', 'Esc twice']], 'mac.webp', 288],
    Windows: ['Paste this into PowerShell', `irm ${raw}.ps1 | iex`, 'You need Windows 10 or later, 16 GB of memory and Git. A graphics card makes it much faster. This version is new, so tell us what you find.', [['Open it from any app', 'Ctrl Alt Space'], ['Talk', 'hold right Ctrl'], ['Stop', 'Esc twice']], 'windows.webp', 296],
    Linux: ['Paste this into a terminal', sh, 'You need 16 GB of memory and Ubuntu 22.04, Debian 12, Fedora 36 or later. This version is new, so tell us what you find. Keys on Wayland differ.', [['Open it from any app', 'Ctrl Alt Space'], ['Talk', 'hold right Ctrl'], ['Stop', 'Esc twice']], 'linux.webp', 500],
  };
  const os = $('#os'), img = $('#osimg'), copy = $('#copy');
  os.innerHTML = Object.keys(OS).map(n => `<button type="button">${n}</button>`).join('');
  const choose = n => {
    const [title, cmd, text, list, pic, height] = OS[n];
    $('#ost').textContent = title; $('#cmd').innerHTML = cmd.replace(/\/(?=\w)/g, '/<wbr>'); $('#osp').textContent = text;
    $('#keys').innerHTML = list.map(([a, b]) => `<div><dt>${a}</dt><dd>${b}</dd></div>`).join('');
    img.height = height; img.src = 'img/' + pic; copy.textContent = 'Copy command';
    [...os.children].forEach(b => b.setAttribute('aria-pressed', b.textContent === n));
  };
  os.addEventListener('click', e => { const b = e.target.closest('button'); if (b) choose(b.textContent); });
  copy.addEventListener('click', async () => {
    try { await navigator.clipboard.writeText($('#cmd').textContent); copy.textContent = 'Copied'; }
    catch { getSelection().selectAllChildren($('#cmd')); copy.textContent = 'Selected, now copy it'; }
    setTimeout(() => { copy.textContent = 'Copy command'; }, 2500);
  });
  choose(/Windows/.test(navigator.userAgent) ? 'Windows' : /Linux|X11/.test(navigator.userAgent) && !/Android/.test(navigator.userAgent) ? 'Linux' : 'Mac');
}

// ---- The rest.
$$('svg[data-m]').forEach(s => new Mark(s, s.dataset.m));
const bar = $('#nav'), burger = $('#burger'), menu = open => { bar.classList.toggle('open', open); burger.setAttribute('aria-expanded', open); };
burger.addEventListener('click', () => menu(!bar.classList.contains('open')));
$('#menu').addEventListener('click', () => menu(false));
addEventListener('keydown', e => { if (e.key === 'Escape' && bar.classList.contains('open')) { menu(false); burger.focus(); } });
}

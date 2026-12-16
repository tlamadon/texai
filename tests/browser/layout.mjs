// Layout regression checks, driven over the Chrome DevTools Protocol.
//
// These exist because every layout bug this project has hit was invisible to
// the Python tests and to DOM-property assertions alike: a flex child without
// min-height:0 that pushed the page taller than the viewport, a `hidden`
// attribute outranked by `display:flex`, and turn cards squashing to slivers
// instead of scrolling. All three only show up in measured geometry.
//
// Run with tests/browser/run.sh — it starts texai and headless Chrome.

const PORT = Number(process.env.TEXAI_PORT || 8795);
const DEBUG_PORT = Number(process.env.CHROME_DEBUG_PORT || 9223);
const sleep = (ms) => new Promise((r) => setTimeout(r, ms));

const results = [];
const check = (name, ok, detail = '') => {
  results.push({ name, ok });
  console.log(`${ok ? 'PASS' : 'FAIL'}  ${name}${detail ? ` — ${detail}` : ''}`);
};

async function findPageTarget() {
  for (let i = 0; i < 60; i += 1) {
    try {
      const list = await (await fetch(`http://127.0.0.1:${DEBUG_PORT}/json/list`)).json();
      const page = list.find((t) => t.type === 'page' && t.url.includes(String(PORT)));
      if (page?.webSocketDebuggerUrl) return page;
    } catch {}
    await sleep(250);
  }
  throw new Error('no page target found — is Chrome running with --remote-debugging-port?');
}

class CDP {
  constructor(ws) {
    this.ws = ws;
    this.id = 0;
    this.pending = new Map();
    ws.addEventListener('message', (ev) => {
      const msg = JSON.parse(ev.data);
      const entry = this.pending.get(msg.id);
      if (!entry) return;
      this.pending.delete(msg.id);
      msg.error ? entry.reject(new Error(JSON.stringify(msg.error))) : entry.resolve(msg.result);
    });
  }
  send(method, params = {}) {
    const id = ++this.id;
    this.ws.send(JSON.stringify({ id, method, params }));
    return new Promise((resolve, reject) => {
      this.pending.set(id, { resolve, reject });
      setTimeout(() => reject(new Error(`${method} timed out`)), 30000);
    });
  }
  async eval(expression) {
    const r = await this.send('Runtime.evaluate', {
      expression,
      awaitPromise: true,
      returnByValue: true,
    });
    if (r.exceptionDetails) {
      const d = r.exceptionDetails;
      throw new Error(`${d.text}: ${d.exception?.description || d.exception?.value || ''}`);
    }
    return r.result.value;
  }
  json(expression) {
    // Await first: JSON.stringify of a pending promise is just '{}'.
    return this.eval(`Promise.resolve(${expression}).then(v => JSON.stringify(v))`).then(JSON.parse);
  }
}

const target = await findPageTarget();
const ws = new WebSocket(target.webSocketDebuggerUrl);
await new Promise((r) => ws.addEventListener('open', r, { once: true }));
const cdp = new CDP(ws);
await cdp.send('Runtime.enable');

for (let i = 0; i < 40; i += 1) {
  if (await cdp.eval(`document.querySelectorAll('#viewer canvas').length > 0`)) break;
  await sleep(500);
}

/* ---------------- the shell fits the viewport ---------------- */

const shell = await cdp.json(`(() => {
  // The window's own bar is over the panes: together they are the window.
  const app = document.querySelector('.shell');
  const vc = document.getElementById('viewer-container');
  return {
    window: window.innerHeight,
    appH: Math.round(app.getBoundingClientRect().height),
    rootScrollH: document.documentElement.scrollHeight,
    rootClientH: document.documentElement.clientHeight,
    viewerH: Math.round(vc.getBoundingClientRect().height),
    viewerScrolls: vc.scrollHeight > vc.clientHeight,
    sidewaysScroll: document.body.scrollWidth > document.body.clientWidth,
  };
})()`);
console.log('shell:', shell);
check('app fills but does not exceed the viewport', shell.appH === shell.window, `${shell.appH} vs ${shell.window}`);
check(
  'the page itself never scrolls (only the panes do)',
  shell.rootScrollH <= shell.rootClientH,
  `${shell.rootScrollH} vs ${shell.rootClientH}`
);
check('no horizontal scroll', !shell.sidewaysScroll);
check('the PDF pane scrolls internally', shell.viewerScrolls);

/* ---------------- chat cards scroll rather than squash ---------------- */

await cdp.eval(`(() => {
  const messages = document.getElementById('messages');
  document.getElementById('chat-placeholder')?.remove();
  for (let i = 0; i < 25; i += 1) {
    const turn = document.createElement('div');
    turn.className = 'turn';
    const head = document.createElement('div');
    head.className = 'turn-user';
    head.textContent = 'Turn ' + i + ': tighten this paragraph and drop the hedging';
    const body = document.createElement('div');
    body.className = 'turn-body';
    body.textContent = 'Edited sections/model.tex. Build succeeded.';
    turn.append(head, body);
    messages.append(turn);
  }
  return true;
})()`);
await sleep(300);

const chat = await cdp.json(`(() => {
  const m = document.getElementById('messages');
  m.scrollTop = 1e6;
  const heights = [...document.querySelectorAll('.turn')].map((n) => n.getBoundingClientRect().height);
  return {
    clientH: m.clientHeight,
    scrollH: m.scrollHeight,
    canScroll: m.scrollHeight > m.clientHeight,
    scrolledTo: Math.round(m.scrollTop),
    minCard: Math.round(Math.min(...heights)),
    composerVisible:
      document.querySelector('.composer').getBoundingClientRect().bottom <= window.innerHeight + 1,
  };
})()`);
console.log('chat with 25 cards:', chat);
check('chat scrolls when cards overflow', chat.canScroll, `scrollH ${chat.scrollH} vs clientH ${chat.clientH}`);
check('chat can reach the bottom', chat.scrolledTo > 0, String(chat.scrolledTo));
check('cards keep their natural height', chat.minCard > 30, `${chat.minCard}px`);
check('the composer stays on screen', chat.composerVisible);

/* ---------------- chips scroll inside the composer ---------------- */

await cdp.eval(`(() => {
  const chips = document.getElementById('chips');
  for (let i = 0; i < 15; i += 1) {
    const chip = document.createElement('div');
    chip.className = 'chip';
    const head = document.createElement('div');
    head.className = 'chip-head';
    const ref = document.createElement('span');
    ref.className = 'chip-ref';
    ref.textContent = 'sections/model.tex:' + i;
    head.append(ref);
    const input = document.createElement('input');
    input.type = 'text';
    chip.append(head, input);
    chips.append(chip);
  }
  return true;
})()`);
await sleep(300);

const chips = await cdp.json(`(() => {
  const c = document.getElementById('chips');
  return {
    clientH: c.clientHeight,
    scrollH: c.scrollHeight,
    canScroll: c.scrollHeight > c.clientHeight,
    firstChipH: Math.round(c.firstElementChild.getBoundingClientRect().height),
    composerVisible:
      document.querySelector('.composer').getBoundingClientRect().bottom <= window.innerHeight + 1,
  };
})()`);
console.log('composer with 15 chips:', chips);
check('chips scroll inside the composer', chips.canScroll);
check('chips keep their height', chips.firstChipH > 20, `${chips.firstChipH}px`);
check('many chips do not push the composer off screen', chips.composerVisible);

/* ---------------- the inactive tab is really gone ---------------- */

await cdp.eval(`document.getElementById('tab-transcript').click(); true`);
await sleep(200);
const tabs = await cdp.json(`(() => {
  const m = document.getElementById('messages');
  const t = document.getElementById('transcript');
  for (let i = 0; i < 200; i += 1) t.append(document.createTextNode('line ' + i + '\\n'));
  t.scrollTop = 1e6;
  return {
    chatBox: Math.round(m.getBoundingClientRect().height),
    transcriptVisible: getComputedStyle(t).display !== 'none',
    transcriptScrolls: t.scrollHeight > t.clientHeight,
    transcriptScrolledTo: Math.round(t.scrollTop),
  };
})()`);
console.log('transcript tab:', tabs);
check('the chat pane takes no space when hidden', tabs.chatBox === 0, `${tabs.chatBox}px`);
check('the transcript is visible', tabs.transcriptVisible);
check('the transcript scrolls', tabs.transcriptScrolls && tabs.transcriptScrolledTo > 0);

/* ---------------- change markers: the coordinate round trip ---------------- */

const toggle = await cdp.json(`(() => {
  const b = document.getElementById('toggle-marks');
  return { exists: !!b, active: b?.classList.contains('active') ?? null };
})()`);
check('the Show changes toggle exists', toggle.exists);
check('markers are off until asked for', toggle.active === false);

// A marker is placed by running the click transform backwards. Feed a known
// point through both directions and it must come back where it started —
// this is the arithmetic that decides whether a marker lands on the right line.
const roundTrip = await cdp.json(`(() => {
  const { viewer } = window.__texai;
  const entry = viewer.pageEntry(1);
  const span = entry.el.querySelector('.textLayer span');
  const r = span.getBoundingClientRect();
  const clientX = r.left + r.width / 2;
  const clientY = r.top + r.height / 2;

  const pdf = viewer.clientPointToPdf(entry, clientX, clientY);
  const back = viewer.pdfRectToPageRect(entry, { x: pdf.x, y: pdf.y, width: 0, height: 0 });
  const pageRect = entry.el.getBoundingClientRect();
  return {
    dx: Math.abs(pageRect.left + back.left - clientX),
    dy: Math.abs(pageRect.top + back.top - clientY),
    scale: viewer.scale,
  };
})()`);
console.log('coordinate round trip:', roundTrip);
check(
  'pdf point -> page rect is the exact inverse of page point -> pdf point',
  roundTrip.dx < 1.5 && roundTrip.dy < 1.5,
  `off by ${roundTrip.dx.toFixed(2)}, ${roundTrip.dy.toFixed(2)} px`
);

// And it must stay true after a zoom, since markers are redrawn on every render.
const afterZoom = await cdp.json(`(() => {
  const { viewer } = window.__texai;
  viewer.zoomIn();
  const entry = viewer.pageEntry(1);
  const box = { x: 72, y: 100, width: 468, height: 10 };
  const rect = viewer.pdfRectToPageRect(entry, box);
  return {
    scale: viewer.scale,
    width: Math.round(rect.width),
    expected: Math.round(box.width * viewer.scale),
    inside: rect.left >= -1 && rect.top >= -1,
  };
})()`);
console.log('marker geometry after zoom:', afterZoom);
check('marker width tracks the zoom level', Math.abs(afterZoom.width - afterZoom.expected) <= 2,
  `${afterZoom.width} vs ${afterZoom.expected}`);
check('marker stays inside the page box', afterZoom.inside);

/* ---------------- moving the view ---------------- */

// A line deep in the document, on a later page: scrolling to it has to both
// move the container and land on the right page.
const jumpTarget = await cdp.eval(
  `fetch('/api/locate?file=sections/results.tex&line=3').then(r => r.json()).then(JSON.stringify)`
).then(JSON.parse);
console.log('locate results.tex:3 ->', { found: jumpTarget.found, page: jumpTarget.page });
check('a source line locates to a page', jumpTarget.found === true && jumpTarget.page > 1, `page ${jumpTarget.page}`);

const jump = await cdp.json(`(() => {
  const { viewer } = window.__texai;
  const c = document.getElementById('viewer-container');
  c.scrollTop = 0;
  const before = c.scrollTop;
  const loc = ${JSON.stringify(jumpTarget)};
  const moved = viewer.scrollToBox(loc.page, loc.boxes[0]);
  viewer.flashBox(loc.page, loc.boxes[0]);
  const entry = viewer.pageEntry(loc.page);
  const flash = entry.el.querySelector('.flash');
  const box = flash ? flash.getBoundingClientRect() : null;
  const bounds = c.getBoundingClientRect();
  return {
    moved,
    before,
    after: Math.round(c.scrollTop),
    currentPage: viewer.currentPage,
    flashDrawn: !!flash,
    flashOnScreen: box ? box.top >= bounds.top - 2 && box.bottom <= bounds.bottom + 2 : false,
  };
})()`);
console.log('jump:', jump);
check('scrollToBox reports success', jump.moved === true);
check('the view actually scrolled', jump.after > jump.before, `${jump.before} -> ${jump.after}`);
check('the target page becomes current', jump.currentPage === jumpTarget.page, `page ${jump.currentPage}`);
check('a flash highlight is drawn', jump.flashDrawn);
check('the flash lands inside the viewport', jump.flashOnScreen);

// The flash is transient; it must clean itself up.
await sleep(2600);
check(
  'the flash removes itself',
  (await cdp.eval(`document.querySelectorAll('.flash').length`)) === 0
);

// SyncTeX answers leniently for a line past the end of a file — it matches the
// nearest record rather than reporting nothing — so assert the response is
// coherent rather than empty.
const outOfRange = await cdp.eval(
  `fetch('/api/locate?file=sections/model.tex&line=99999').then(r => r.json()).then(JSON.stringify)`
).then(JSON.parse);
console.log('out-of-range line ->', { found: outOfRange.found, page: outOfRange.page });
check(
  'an out-of-range line still answers coherently',
  outOfRange.found === false || (outOfRange.page >= 1 && outOfRange.boxes.length > 0),
  `found=${outOfRange.found} page=${outOfRange.page}`
);

// A path outside the project must be refused, not located.
const escaped = await cdp.eval(
  `fetch('/api/locate?file=' + encodeURIComponent('../../etc/passwd') + '&line=1').then(r => r.status)`
);
check('locate refuses paths outside the root', escaped === 404, String(escaped));

/* ---------------- the inline before/after card ---------------- */

// Drive the real drawing code with synthetic marks: no agent turn needed, and
// it exercises exactly the path a real change takes.
const card = await cdp.json(`(() => {
  const { marks, viewer } = window.__texai;
  const entry = viewer.pageEntry(1);
  // A multi-line change: two rendered lines, as a wrapped paragraph produces.
  const box = { page: 1, x: 72, y: 300, width: 468, height: 10 };
  const box2 = { page: 1, x: 72, y: 313, width: 468, height: 10 };
  const near = { page: 1, x: 72, y: 340, width: 468, height: 10 };

  marks.enabled = true;
  marks.state.clear();
  marks.anchors.clear();
  marks.marks = [
    { id: 'aaa', file: 'sections/model.tex', newStart: 9, kind: 'replace',
      before: 'the parameter a reader is most likely to argue with, which makes this good.',
      after: 'the parameter most often contested, which makes this good.',
      beforeParts: [
        { text: 'the parameter ', changed: false },
        { text: 'a reader is most likely to argue with, ', changed: true },
        { text: 'which makes this good.', changed: false }],
      afterParts: [
        { text: 'the parameter ', changed: false },
        { text: 'most often contested, ', changed: true },
        { text: 'which makes this good.', changed: false }],
      accepted: false, boxes: [box, box2] },
    { id: 'bbb', file: 'sections/model.tex', newStart: 11, kind: 'insert',
      before: '', after: 'A newly added sentence.', accepted: false, boxes: [near] },
  ];
  marks.draw();

  const cards = [...entry.el.querySelectorAll('.mark-card')];
  const first = cards[0];
  const del = first.querySelector('.mark-del');
  const add = first.querySelector('.mark-add');
  const rects = cards.map(c => c.getBoundingClientRect());
  return {
    count: cards.length,
    delText: del?.textContent ?? '',
    addText: add?.textContent ?? '',
    delLine: del ? getComputedStyle(del.querySelector('.w-changed')).textDecorationLine : '',
    addLine: add ? getComputedStyle(add.querySelector('.w-changed')).textDecorationLine : '',
    delStruck: del ? [...del.querySelectorAll('.w-changed')].map(n => n.textContent).join('') : '',
    delPlain: del ? [...del.querySelectorAll('.w-same')].map(n => n.textContent).join('') : '',
    addMarked: add ? [...add.querySelectorAll('.w-changed')].map(n => n.textContent).join('') : '',
    delColor: del ? getComputedStyle(del).backgroundColor : '',
    addColor: add ? getComputedStyle(add).backgroundColor : '',
    buttons: [...first.querySelectorAll('button')].map(b => b.textContent),
    overlap: rects.length === 2 ? Math.round(rects[0].bottom - rects[1].top) : null,
    insertNote: cards[1]?.querySelector('.mark-none')?.textContent ?? '',
    bandCount: entry.el.querySelectorAll('.mark').length,
    cardTop: Math.round(first.getBoundingClientRect().top),
    lastBandBottom: Math.round(Math.max(...[...entry.el.querySelectorAll('.mark')]
      .slice(0, 2).map(n => n.getBoundingClientRect().bottom))),
    cardBelowLastBand: first.getBoundingClientRect().top >=
      Math.max(...[...entry.el.querySelectorAll('.mark')].slice(0, 2).map(n => n.getBoundingClientRect().bottom)) - 1,
  };
})()`);
console.log('card:', card);

check('a card is drawn per change', card.count === 2, String(card.count));
check('every rendered line of a change gets a band', card.bandCount === 3, `${card.bandCount} bands for 3 boxes`);
check('the card hangs below the last band, not the first', card.cardBelowLastBand === true,
  `card top ${card.cardTop}, last band bottom ${card.lastBandBottom}`);
check('unchanged context is kept', /which makes this good/.test(card.delText), card.delText.slice(0, 40));
check('only the changed words are struck', card.delLine.includes('line-through') && /argue with/.test(card.delStruck), card.delStruck);
check('surrounding words are not struck', !/which makes this good/.test(card.delStruck), card.delPlain.slice(0, 45));
check('only the new words are emphasised', /often contested/.test(card.addMarked) && !/which makes this good/.test(card.addMarked), card.addMarked);
check('added words are not struck through', !card.addLine.includes('line-through'), card.addLine);
check('the two are different colours', card.delColor !== card.addColor, `${card.delColor} vs ${card.addColor}`);
// The location label is a button too (it opens the editor), so match by name
// rather than by position.
check('accept and reject are on the card', ['Accept', 'Reject'].every(l => card.buttons.includes(l)),
  card.buttons.join(','));
check('the card links to its line in the source', card.buttons.some(l => /\.tex:\d+$/.test(l)),
  card.buttons.join(','));

// Clicking that label opens the editor at exactly that line.
const fromCard = await cdp.json(`(async () => {
  const label = [...document.querySelectorAll('.mark-card .mark-where')][0];
  const wanted = label.textContent;
  label.click();
  await new Promise(r => setTimeout(r, 1200));
  const ed = window.__texai.editor;
  return {
    wanted,
    view: window.__texai.chat.view,
    landed: ed.file ? ed.file + ':' + (ed.cm.getCursor().line + 1) : null,
  };
})()`);
console.log('edit from card:', fromCard);
check('clicking the location opens the editor there', fromCard.landed === fromCard.wanted,
  `${fromCard.landed} vs ${fromCard.wanted}`);
check('and it switches to the Source view', fromCard.view === 'source', fromCard.view);
await cdp.eval(`(() => { window.__texai.chat.setView('chat'); return true; })()`);
check('overlapping cards are pushed apart', card.overlap !== null && card.overlap <= 0, `${card.overlap}px overlap`);
check('a pure insertion says so', /new/.test(card.insertNote), card.insertNote);

// Clicking a highlight must always show its card, never hide one; the x hides.
const clicking = await cdp.json(`(() => {
  const { marks, viewer } = window.__texai;
  const entry = viewer.pageEntry(1);
  const band = () => entry.el.querySelector('.mark');
  const cards = () => entry.el.querySelectorAll('.mark-card').length;

  band().click();
  const afterFirstClick = cards();
  band().click();
  const afterSecondClick = cards();

  entry.el.querySelector('.mark-hide').click();
  const afterHide = cards();
  band().click();
  const afterReopen = cards();

  // An accepted change starts collapsed but must still open on click.
  marks.marks.forEach(m => { m.accepted = true; });
  marks.state.clear();
  marks.anchors.clear();
  marks.draw();
  const whenAccepted = cards();
  band().click();
  const acceptedReopened = cards();

  return { afterFirstClick, afterSecondClick, afterHide, afterReopen, whenAccepted, acceptedReopened };
})()`);
console.log('clicking:', clicking);
check('clicking a highlight keeps its card open', clicking.afterFirstClick >= 1 && clicking.afterSecondClick >= 1,
  `${clicking.afterFirstClick} then ${clicking.afterSecondClick}`);
check('the x button hides it', clicking.afterHide < clicking.afterFirstClick, String(clicking.afterHide));
check('clicking again brings it back', clicking.afterReopen >= 1, String(clicking.afterReopen));
check('an accepted change starts collapsed', clicking.whenAccepted === 0, String(clicking.whenAccepted));
check('an accepted change can still be opened', clicking.acceptedReopened >= 1, String(clicking.acceptedReopened));

await cdp.eval(`(() => { const m = window.__texai.marks; m.marks = []; m.enabled = false; m.draw(); return true; })()`);

/* ---------------- word-precise highlighting ---------------- */

// Back to the top first: the jump test above scrolled to page 4, and the viewer
// discards the text layer of pages far off screen, so page 1 would have no
// spans left to match against.
await cdp.eval(`(() => { document.getElementById('viewer-container').scrollTop = 0; return true; })()`);
for (let i = 0; i < 20; i += 1) {
  const spans = await cdp.eval(
    `window.__texai.viewer.pageEntry(1).el.querySelectorAll('.textLayer span').length`
  );
  if (spans > 20) break;
  await sleep(300);
}

// SyncTeX only reports the line box, so a one-word change would band the whole
// line. The changed words are matched against the rendered text layer instead.
const narrow = await cdp.json(`(() => {
  const { marks, viewer } = window.__texai;
  const entry = viewer.pageEntry(1);

  // Pick real rendered text off the page and pretend it is what changed.
  // The text layer splits into small spans, so take the widest short one.
  const pageRect = entry.el.getBoundingClientRect();
  const span = [...entry.el.querySelectorAll('.textLayer span')]
    .filter(s => s.textContent.trim().length >= 6 &&
                 s.getBoundingClientRect().width < pageRect.width * 0.4)
    .sort((a, b) => b.getBoundingClientRect().width - a.getBoundingClientRect().width)[0];
  if (!span) return { skip: true };
  const phrase = span.textContent.trim();
  const spanRect = span.getBoundingClientRect();
  // The band covers the whole line this word sits on.
  const lineTop = spanRect.top - pageRect.top;
  const [bx0, , , by1] = entry.viewport.viewBox;
  const topPdf = entry.viewport.convertToPdfPoint(0, lineTop);
  const box = { page: 1, x: 0, y: by1 - topPdf[1], width: 468, height: 12 };

  marks.enabled = true;
  marks.state.clear();
  marks.anchors.clear();
  marks.marks = [{
    id: 'narrow1', file: 'a.tex', newStart: 1, kind: 'replace',
    before: 'x', after: phrase, accepted: false,
    afterParts: [{ text: phrase, changed: true }],
    boxes: [box],
  }];
  marks.draw();

  const bands = [...entry.el.querySelectorAll('.mark')];
  const widths = bands.map(b => Math.round(b.getBoundingClientRect().width));
  return {
    phrase,
    bands: bands.length,
    narrowCount: bands.filter(b => b.classList.contains('narrow')).length,
    widths,
    lineWidth: Math.round(entry.viewport.width * (468 / (entry.viewport.viewBox[2] - entry.viewport.viewBox[0]))),
    spanWidth: Math.round(spanRect.width),
  };
})()`);
console.log('narrow:', narrow);
check('a test phrase was found on the page', !narrow.skip);
check('the changed words are found in the text layer', narrow.narrowCount > 0, `${narrow.narrowCount} of ${narrow.bands}`);
check(
  'the highlight is narrower than the whole line',
  narrow.widths.length > 0 && Math.max(...narrow.widths) < narrow.lineWidth * 0.9,
  `${Math.max(...narrow.widths)}px vs a ${narrow.lineWidth}px line`
);

// A rewrapped paragraph spans several lines while only a few words differ.
// The lines that match nothing must stay clean, not fall back to a line band.
const spread = await cdp.json(`(() => {
  const { marks, viewer } = window.__texai;
  const entry = viewer.pageEntry(1);
  const pageRect = entry.el.getBoundingClientRect();
  const span = [...entry.el.querySelectorAll('.textLayer span')]
    .filter(s => s.textContent.trim().length >= 6 &&
                 s.getBoundingClientRect().width < pageRect.width * 0.4)
    .sort((a, b) => b.getBoundingClientRect().width - a.getBoundingClientRect().width)[0];
  if (!span) return { skip: true };

  const phrase = span.textContent.trim();
  const lineTop = span.getBoundingClientRect().top - pageRect.top;
  const [, , , by1] = entry.viewport.viewBox;
  const onLine = by1 - entry.viewport.convertToPdfPoint(0, lineTop)[1];
  const lineHeight = 12;

  // Three lines: the words live on the middle one only.
  marks.enabled = true;
  marks.state.clear();
  marks.anchors.clear();
  marks.marks = [{
    id: 'spread1', file: 'a.tex', newStart: 1, kind: 'replace',
    before: 'x', after: phrase, accepted: false,
    afterParts: [{ text: phrase, changed: true }],
    boxes: [
      { page: 1, x: 0, y: onLine - 26, width: 468, height: lineHeight },
      { page: 1, x: 0, y: onLine, width: 468, height: lineHeight },
      { page: 1, x: 0, y: onLine + 26, width: 468, height: lineHeight },
    ],
  }];
  marks.draw();

  const bands = [...entry.el.querySelectorAll('.mark')];
  const widths = bands.map(b => Math.round(b.getBoundingClientRect().width));
  return {
    bands: bands.length,
    widths,
    wide: widths.filter(w => w > pageRect.width * 0.6).length,
    narrowCount: bands.filter(b => b.classList.contains('narrow')).length,
  };
})()`);
console.log('spread:', spread);
check('lines with no changed words are left clean', spread.wide === 0,
  `${spread.wide} full-width band(s) among ${JSON.stringify(spread.widths)}`);
check('only the matched words are banded', spread.narrowCount === spread.bands && spread.bands > 0,
  `${spread.narrowCount} narrow of ${spread.bands}`);

// Words that cannot be matched must keep the full-line band, not vanish.
const fallback = await cdp.json(`(() => {
  const { marks, viewer } = window.__texai;
  const entry = viewer.pageEntry(1);
  marks.marks = [{
    id: 'nope', file: 'a.tex', newStart: 1, kind: 'replace',
    before: 'x', after: 'zzqq unmatchable gibberish', accepted: false,
    afterParts: [{ text: 'zzqq unmatchable gibberish', changed: true }],
    boxes: [{ page: 1, x: 72, y: 300, width: 468, height: 10 }],
  }];
  marks.draw();
  const bands = [...entry.el.querySelectorAll('.mark')];
  return { bands: bands.length, narrow: bands.filter(b => b.classList.contains('narrow')).length };
})()`);
console.log('fallback:', fallback);
check('unmatchable text falls back to the line band', fallback.bands === 1 && fallback.narrow === 0,
  JSON.stringify(fallback));

// Math and macros never appear literally in the render, so they are not searched for.
const mathOnly = await cdp.eval(`(() => {
  const { marks, viewer } = window.__texai;
  marks.marks = [{
    id: 'math', file: 'a.tex', newStart: 1, kind: 'replace',
    before: 'x', after: '$\\\\alpha$', accepted: false,
    afterParts: [{ text: '$\\\\alpha$', changed: true }],
    boxes: [{ page: 1, x: 72, y: 300, width: 468, height: 10 }],
  }];
  marks.draw();
  return viewer.pageEntry(1).el.querySelectorAll('.mark').length;
})()`);
check('a purely mathematical change still gets its line band', mathOnly === 1, String(mathOnly));

await cdp.eval(`(() => { const m = window.__texai.marks; m.marks = []; m.enabled = false; m.draw(); return true; })()`);

/* ---------------- the source editor ---------------- */

// Nothing here saves: these are geometry checks, and a save would rebuild the
// example out from under the rest of the suite.

const editorOpen = await cdp.json(`(async () => {
  window.__texai.chat.setView('source');
  await window.__texai.editor.open('main.tex');
  await new Promise(r => setTimeout(r, 400));

  const pane = document.getElementById('editor-pane');
  const host = document.getElementById('editor-host');
  const scroller = host.querySelector('.CodeMirror-scroll');
  const status = document.getElementById('editor-status');
  const paneRect = pane.getBoundingClientRect();
  const hostRect = host.getBoundingClientRect();

  return {
    paneH: Math.round(paneRect.height),
    paneBottom: Math.round(paneRect.bottom),
    hostH: Math.round(hostRect.height),
    hostW: Math.round(hostRect.width),
    lineH: Math.round(host.querySelector('.CodeMirror-line')?.getBoundingClientRect().height || 0),
    gutter: !!host.querySelector('.CodeMirror-linenumber'),
    scrollH: scroller ? scroller.scrollHeight : 0,
    clientH: scroller ? scroller.clientHeight : 0,
    statusBottom: Math.round(status.getBoundingClientRect().bottom),
    windowH: window.innerHeight,
    rootScrollH: document.documentElement.scrollHeight,
    rootClientH: document.documentElement.clientHeight,
    messagesVisible: document.getElementById('messages').getBoundingClientRect().height > 0,
    transcriptVisible: document.getElementById('transcript').getBoundingClientRect().height > 0,
    composerVisible: document.getElementById('composer').getBoundingClientRect().height > 0,
  };
})()`);
console.log('editor:', editorOpen);

check('the editor pane fills the panel', editorOpen.paneH > 200, `${editorOpen.paneH}px`);
check('the editor itself has height', editorOpen.hostH > 150, `${editorOpen.hostH}px`);
check('the editor itself has width', editorOpen.hostW > 200, `${editorOpen.hostW}px`);
check('CodeMirror laid its lines out', editorOpen.lineH > 5, `${editorOpen.lineH}px`);
check('the gutter is rendered', editorOpen.gutter);
check('the chat list is really hidden behind the tab', !editorOpen.messagesVisible);
check('the transcript is really hidden behind the tab', !editorOpen.transcriptVisible);
check('the composer is out of the way while editing', !editorOpen.composerVisible);
check('the status line sits inside the window', editorOpen.statusBottom <= editorOpen.windowH + 1,
  `${editorOpen.statusBottom} vs ${editorOpen.windowH}`);
check('the editor does not make the page scroll', editorOpen.rootScrollH <= editorOpen.rootClientH + 1,
  `${editorOpen.rootScrollH} vs ${editorOpen.rootClientH}`);
check('a long file scrolls inside the editor', editorOpen.scrollH > editorOpen.clientH,
  `${editorOpen.scrollH} vs ${editorOpen.clientH}`);

// Jumping to a line must move the editor's own scroller, not the document.
const jumped = await cdp.json(`(async () => {
  const ed = window.__texai.editor;
  const scroller = document.querySelector('#editor-host .CodeMirror-scroll');
  const before = scroller.scrollTop;
  ed.goToLine(ed.cm.lineCount());
  await new Promise(r => setTimeout(r, 300));
  return {
    moved: scroller.scrollTop > before,
    cursor: ed.cm.getCursor().line + 1,
    lines: ed.cm.lineCount(),
    rootScrollTop: document.documentElement.scrollTop,
    pdfStillThere: document.querySelectorAll('#viewer canvas').length > 0,
  };
})()`);
console.log('jump to line:', jumped);
check('jumping scrolls the editor', jumped.moved);
check('the cursor lands on the requested line', jumped.cursor === jumped.lines,
  `${jumped.cursor} of ${jumped.lines}`);
check('the page itself did not scroll', jumped.rootScrollTop === 0, String(jumped.rootScrollTop));
check('the PDF is untouched by editing', jumped.pdfStillThere);

// CodeMirror measures nothing while hidden, so coming back must re-measure.
const editorRoundTrip = await cdp.json(`(async () => {
  window.__texai.chat.setView('chat');
  await new Promise(r => setTimeout(r, 250));
  const hidden = document.getElementById('editor-host').getBoundingClientRect().height;
  const composerBack = document.getElementById('composer').getBoundingClientRect().height > 0;
  window.__texai.chat.setView('source');
  await new Promise(r => setTimeout(r, 400));
  const host = document.getElementById('editor-host');
  return {
    hidden: Math.round(hidden),
    composerBack,
    shown: Math.round(host.getBoundingClientRect().height),
    lineH: Math.round(host.querySelector('.CodeMirror-line')?.getBoundingClientRect().height || 0),
    lineW: Math.round(host.querySelector('.CodeMirror-line')?.getBoundingClientRect().width || 0),
  };
})()`);
console.log('tab round trip:', editorRoundTrip);
check('the editor collapses on other tabs', editorRoundTrip.hidden === 0, `${editorRoundTrip.hidden}px`);
check('the composer returns with the chat', editorRoundTrip.composerBack);
check('the editor comes back with height', editorRoundTrip.shown > 150, `${editorRoundTrip.shown}px`);
check('and its lines are measured again', editorRoundTrip.lineH > 5 && editorRoundTrip.lineW > 50,
  `${editorRoundTrip.lineW}x${editorRoundTrip.lineH}`);

// A dirty buffer must announce itself before you navigate away and lose it.
const editorDirty = await cdp.json(`(() => {
  const ed = window.__texai.editor;
  ed.cm.replaceRange('% scratch\\n', { line: 0, ch: 0 });
  const marked = {
    dirty: ed.dirty,
    dot: document.getElementById('editor-dirty').getBoundingClientRect().height > 0,
  };
  ed.cm.undo();
  ed._setDirty(false);
  return marked;
})()`);
check('typing raises the unsaved marker', editorDirty.dirty && editorDirty.dot, JSON.stringify(editorDirty));

/* ---------------- reloading keeps your place ---------------- */

// The agent rewrites the file you have open and the editor picks up its
// version; that must not throw away where you were reading in it.
const keptPlace = await cdp.json(`(async () => {
  const ed = window.__texai.editor;
  await ed.open('sections/model.tex');
  await new Promise(r => setTimeout(r, 400));
  ed.goToLine(40);
  await new Promise(r => setTimeout(r, 400));

  const before = { line: ed.cm.getCursor().line, top: Math.round(ed.cm.getScrollInfo().top) };
  await ed.reload({ force: true });
  await new Promise(r => setTimeout(r, 600));

  return {
    before,
    after: { line: ed.cm.getCursor().line, top: Math.round(ed.cm.getScrollInfo().top) },
    file: ed.file,
  };
})()`);
console.log('reload keeps its place:', keptPlace);
check('reloading a file keeps the cursor where it was',
  keptPlace.after.line === keptPlace.before.line && keptPlace.before.line > 0,
  JSON.stringify(keptPlace));
check('and does not scroll back to the top',
  Math.abs(keptPlace.after.top - keptPlace.before.top) <= 4 && keptPlace.before.top > 0,
  `${keptPlace.after.top} vs ${keptPlace.before.top}`);

// Opening a different file is not a reload: that starts at the top.
const otherFile = await cdp.json(`(async () => {
  const ed = window.__texai.editor;
  await ed.open('sections/results.tex');
  await new Promise(r => setTimeout(r, 500));
  return { file: ed.file, line: ed.cm.getCursor().line, top: Math.round(ed.cm.getScrollInfo().top) };
})()`);
console.log('opening another file:', otherFile);
check('opening a different file starts at its top',
  otherFile.file === 'sections/results.tex' && otherFile.line === 0 && otherFile.top === 0,
  JSON.stringify(otherFile));

/* ---------------- the outline column ---------------- */

const outline = await cdp.json(`(async () => {
  await window.__texai.editor.open('main.tex');
  await new Promise(r => setTimeout(r, 300));
  const panel = document.getElementById('outline');
  const host = document.getElementById('editor-host');
  const rows = [...document.querySelectorAll('#outline-list .outline-row')];
  const p = panel.getBoundingClientRect();
  const h = host.getBoundingClientRect();
  const list = document.getElementById('outline-list');
  return {
    titles: rows.map(r => r.textContent),
    inputs: rows.filter(r => r.classList.contains('kind-input')).length,
    panelW: Math.round(p.width),
    panelH: Math.round(p.height),
    hostW: Math.round(h.width),
    sideBySide: Math.abs(p.top - h.top) <= 1 && p.right <= h.left + 1,
    listScrolls: list.scrollHeight <= list.clientHeight || list.clientHeight > 0,
    insidePane: p.bottom <= document.getElementById('editor-pane').getBoundingClientRect().bottom + 1,
    rootScrollH: document.documentElement.scrollHeight,
    rootClientH: document.documentElement.clientHeight,
  };
})()`);
console.log('outline:', outline);

check("the outline lists the document's headings", outline.titles.includes('Introduction')
  && outline.titles.includes('Conclusion'), outline.titles.join(' | '));
check('and the files it pulls in', outline.inputs === 4, String(outline.inputs));
check('the outline sits beside the code, not over it', outline.sideBySide);
check('the editor keeps a usable width', outline.hostW > 150, `${outline.hostW}px`);
check('the outline stays inside the pane', outline.insidePane && outline.panelH > 100,
  `${outline.panelH}px`);
check('the outline does not make the page scroll',
  outline.rootScrollH <= outline.rootClientH + 1,
  `${outline.rootScrollH} vs ${outline.rootClientH}`);

// A heading is a place in the source: clicking it goes there.
const outlinePick = await cdp.json(`(async () => {
  [...document.querySelectorAll('#outline-list .outline-row')].find(r => r.textContent === 'Conclusion').click();
  await new Promise(r => setTimeout(r, 400));
  const ed = window.__texai.editor;
  const scroller = document.querySelector('#editor-host .CodeMirror-scroll');
  return {
    line: ed.cm.getCursor().line + 1,
    text: ed.cm.getLine(ed.cm.getCursor().line),
    active: document.querySelector('#outline-list .outline-row.active')?.textContent,
    scrolled: scroller.scrollTop > 0,
    rootScrollTop: document.documentElement.scrollTop,
  };
})()`);
console.log('outline pick:', outlinePick);
check('clicking a heading lands on it', outlinePick.text === '\\section{Conclusion}',
  JSON.stringify(outlinePick.text));
check('the editor scrolls there', outlinePick.scrolled && outlinePick.rootScrollTop === 0);
check('and the outline marks where the cursor is', outlinePick.active === 'Conclusion',
  String(outlinePick.active));

// An \input is a link to the file it pulls in.
const outlineInput = await cdp.json(`(async () => {
  document.querySelector('#outline-list .outline-row.kind-input').click();
  await new Promise(r => setTimeout(r, 600));
  return {
    file: window.__texai.editor.file,
    first: document.querySelector('#outline-list .outline-row')?.textContent,
    titles: [...document.querySelectorAll('#outline-list .outline-row')].map(r => r.textContent),
  };
})()`);
console.log('outline input:', outlineInput);
check('an \\input row opens the file it pulls in', outlineInput.file === 'sections/model.tex',
  String(outlineInput.file));
check('and the outline follows the file that opened', outlineInput.first === 'Model',
  outlineInput.titles.join(' | '));

// The outline is read from the buffer, not from disk, so unsaved headings are
// in it — and at the line they are really on.
const outlineLive = await cdp.json(`(async () => {
  const ed = window.__texai.editor;
  ed.cm.replaceRange('\\\\section{Scratch}\\n', { line: 0, ch: 0 });
  await new Promise(r => setTimeout(r, 500));
  const typed = [...document.querySelectorAll('#outline-list .outline-row')].map(r => r.textContent);
  ed.cm.undo();
  ed._setDirty(false);
  await new Promise(r => setTimeout(r, 500));
  return { typed, after: [...document.querySelectorAll('#outline-list .outline-row')].map(r => r.textContent) };
})()`);
console.log('outline while typing:', outlineLive);
check('a heading typed just now is in the outline', outlineLive.typed[0] === 'Scratch',
  outlineLive.typed.join(' | '));
check('and leaves again when it is undone', !outlineLive.after.includes('Scratch'),
  outlineLive.after.join(' | '));

// A caption is long prose on one nowrap line: the column must clip it, not
// grow to fit it and shove the editor out of the pane.
const outlineLong = await cdp.json(`(async () => {
  await window.__texai.editor.open('sections/results.tex', 27);
  await new Promise(r => setTimeout(r, 500));
  const panel = document.getElementById('outline');
  const host = document.getElementById('editor-host');
  const row = document.querySelector('#outline-list .outline-row.active');
  const pane = document.getElementById('editor-pane').getBoundingClientRect();
  return {
    panelW: Math.round(panel.getBoundingClientRect().width),
    hostW: Math.round(host.getBoundingClientRect().width),
    hostRight: Math.round(host.getBoundingClientRect().right),
    paneRight: Math.round(pane.right),
    active: row?.textContent.slice(0, 20),
    rowClipped: row ? row.scrollWidth > row.clientWidth : false,
    paneScrolledSideways: document.querySelector('.chat-pane').scrollLeft,
  };
})()`);
console.log('outline with a long caption:', outlineLong);
check('a long caption does not widen the outline', outlineLong.panelW <= 200,
  `${outlineLong.panelW}px`);
check('and the editor stays inside the pane',
  outlineLong.hostRight <= outlineLong.paneRight + 1 && outlineLong.hostW > 150,
  `${outlineLong.hostRight} vs ${outlineLong.paneRight}, ${outlineLong.hostW}px wide`);
check('the caption is clipped, not wrapped or spilled', outlineLong.rowClipped,
  outlineLong.active);
check('the panel is not scrolled sideways', outlineLong.paneScrolledSideways === 0,
  String(outlineLong.paneScrolledSideways));

const outlineToggle = await cdp.json(`(() => {
  const button = document.getElementById('outline-toggle');
  button.click();
  const folded = {
    panelW: document.getElementById('outline').getBoundingClientRect().width,
    hostW: Math.round(document.getElementById('editor-host').getBoundingClientRect().width),
  };
  button.click();
  return { folded, backW: document.getElementById('outline').getBoundingClientRect().width };
})()`);
console.log('outline toggle:', outlineToggle);
check('the outline folds away', outlineToggle.folded.panelW === 0, `${outlineToggle.folded.panelW}px`);
check('and the editor takes the space', outlineToggle.folded.hostW > outline.hostW,
  `${outlineToggle.folded.hostW} vs ${outline.hostW}`);
check('and it comes back', outlineToggle.backW > 0, `${outlineToggle.backW}px`);

/* ---------------- what the outline finds ---------------- */

// The parser, against a document with every shape it is meant to pick up.
// Run in the page, on the module the page actually loads.
const parsed = await cdp.json(`(async () => {
  const { parseOutline } = await import('/static/outline.js');
  const doc = [
    '\\\\newtheorem{ass}{Assumption}',
    '% \\\\section{Commented out}',
    '\\\\section{Theory}',
    '\\\\begin{ass}[Regularity]',
    'It holds.',
    '\\\\end{ass}',
    '\\\\begin{lemma}\\\\label{lem:key}',
    '\\\\end{lemma}',
    '\\\\subsection{Evidence}',
    '\\\\begin{table}[ht]',
    '\\\\begin{tabular}{cc} a & b \\\\end{tabular}',
    '\\\\caption{Summary of the \\\\textit{estimates}.}',
    '\\\\end{table}',
    '\\\\begin{verbatim}',
    '\\\\section{Not a section}',
    '\\\\end{verbatim}',
    '\\\\begin{proof} skipped \\\\end{proof}',
    '\\\\input{sections/data}',
  ].join('\\n');
  return parseOutline(doc).map(e => [e.line, e.level, e.kind, e.title]);
})()`);
console.log('parsed:', parsed);

const titles = parsed.map((e) => e[3]);
check('a declared \\newtheorem is listed under its printed name and title',
  titles.includes('Assumption: Regularity'), titles.join(' | '));
check('a statement the file never declares is recognised anyway, by its label',
  titles.includes('Lemma: lem:key'), titles.join(' | '));
check('a float is listed under its caption, at the line it starts on',
  parsed.some((e) => e[3] === 'Table: Summary of the estimates.' && e[0] === 10 && e[2] === 'float'),
  JSON.stringify(parsed.filter((e) => e[2] === 'float')));
check('floats and statements hang under their heading',
  parsed.find((e) => e[2] === 'float')[1] > parsed.find((e) => e[3] === 'Evidence')[1]);
check('a commented-out heading is not in the outline', !titles.includes('Commented out'));
check('nor is one inside verbatim', !titles.includes('Not a section'));
check('a proof is not a statement worth listing', !titles.some((t) => t.startsWith('Proof')));

/* ---------------- the go-to palette ---------------- */

const palette = await cdp.json(`(async () => {
  await window.__texai.editor.open('main.tex');
  window.__texai.jump.invalidate();
  window.__texai.jump.show();
  await new Promise(r => setTimeout(r, 1500));   // the project scan is a fetch per file
  const input = document.getElementById('jump-input');
  const focused = document.activeElement === input;
  input.value = 'househ';
  input.dispatchEvent(new Event('input'));
  await new Promise(r => setTimeout(r, 150));
  const rows = [...document.querySelectorAll('.jump-row')];
  const box = document.querySelector('.jump-box').getBoundingClientRect();
  return {
    focused,
    visible: !document.getElementById('jump').hidden,
    count: rows.length,
    top: rows[0]?.querySelector('.jump-label')?.textContent,
    detail: rows[0]?.querySelector('.jump-detail')?.textContent,
    marked: rows[0]?.querySelectorAll('.jump-label b').length ?? 0,
    insideWindow: box.right <= window.innerWidth + 1 && box.bottom <= window.innerHeight + 1
      && box.left >= -1 && box.top >= -1,
  };
})()`);
console.log('palette:', palette);
check('the palette opens with the field focused', palette.visible && palette.focused);
check('it fits in the window', palette.insideWindow);
check('a fuzzy query finds a heading in another file', palette.top === 'Households',
  `${palette.top} — ${palette.detail}`);
check('and says which file and line it is on', palette.detail === 'sections/model.tex:17',
  String(palette.detail));
check('the matched letters are marked', palette.marked > 0, String(palette.marked));

// Floats are indexed too, and the example keeps its tables in another file.
const paletteFloat = await cdp.json(`(async () => {
  const input = document.getElementById('jump-input');
  input.value = 'summary';
  input.dispatchEvent(new Event('input'));
  await new Promise(r => setTimeout(r, 150));
  const row = document.querySelector('.jump-row');
  return {
    top: row?.querySelector('.jump-label')?.textContent,
    detail: row?.querySelector('.jump-detail')?.textContent,
  };
})()`);
console.log('palette float:', paletteFloat);
check('a table is findable by its caption, across files',
  paletteFloat.top === 'Table: Summary statistics for the estimation sample, 1980--2019.'
    && paletteFloat.detail === 'sections/data.tex:20',
  `${paletteFloat.top} — ${paletteFloat.detail}`);

const paletteEnter = await cdp.json(`(async () => {
  const container = document.getElementById('viewer-container');
  container.scrollTop = 0;
  const input = document.getElementById('jump-input');
  input.value = 'househ';
  input.dispatchEvent(new Event('input'));
  await new Promise(r => setTimeout(r, 150));
  document.getElementById('jump-input').dispatchEvent(
    new KeyboardEvent('keydown', { key: 'Enter', bubbles: true, cancelable: true }));
  await new Promise(r => setTimeout(r, 1200));
  const ed = window.__texai.editor;
  return {
    hidden: document.getElementById('jump').hidden,
    file: ed.file,
    text: ed.cm.getLine(ed.cm.getCursor().line),
    active: document.querySelector('#outline-list .outline-row.active')?.textContent,
    scrolled: Math.round(container.scrollTop),
    flashes: document.querySelectorAll('#viewer .flash').length,
  };
})()`);
console.log('palette pick:', paletteEnter);
check('Enter moves the PDF to the heading', paletteEnter.scrolled > 0 && paletteEnter.flashes > 0,
  `scrollTop ${paletteEnter.scrolled}, ${paletteEnter.flashes} flashes`);
check('and the open editor follows it into its own file',
  paletteEnter.file === 'sections/model.tex' && paletteEnter.text === '\\subsection{Households}',
  JSON.stringify(paletteEnter));
check('the palette closes behind it', paletteEnter.hidden);
check('and the outline lands on the same heading', paletteEnter.active === 'Households',
  String(paletteEnter.active));

// Reading rather than editing: a jump must move the page and leave the panel
// showing whatever it was showing.
const paletteFromChat = await cdp.json(`(async () => {
  window.__texai.chat.setView('chat');
  const container = document.getElementById('viewer-container');
  container.scrollTop = 0;
  await new Promise(r => setTimeout(r, 400));
  const openFile = window.__texai.editor.file;

  window.__texai.jump.show();
  await new Promise(r => setTimeout(r, 500));
  const input = document.getElementById('jump-input');
  input.value = 'transiti';
  input.dispatchEvent(new Event('input'));
  await new Promise(r => setTimeout(r, 150));
  const top = document.querySelector('.jump-row .jump-label')?.textContent;
  input.dispatchEvent(new KeyboardEvent('keydown', { key: 'Enter', bubbles: true, cancelable: true }));
  await new Promise(r => setTimeout(r, 1200));

  return {
    top,
    openFile,
    view: window.__texai.chat.view,
    file: window.__texai.editor.file,
    page: window.__texai.viewer.currentPage,
    scrolled: Math.round(container.scrollTop),
    flashes: document.querySelectorAll('#viewer .flash').length,
    editorVisible: document.getElementById('editor-pane').getBoundingClientRect().height > 0,
  };
})()`);
console.log('palette from the chat:', paletteFromChat);
check('a heading in another file is reachable from the chat', paletteFromChat.top === 'Transition dynamics',
  String(paletteFromChat.top));
check('picking it scrolls the PDF', paletteFromChat.scrolled > 0 && paletteFromChat.flashes > 0,
  `scrollTop ${paletteFromChat.scrolled}, ${paletteFromChat.flashes} flashes`);
check('and does not throw you into the editor',
  paletteFromChat.view === 'chat' && !paletteFromChat.editorVisible,
  `${paletteFromChat.view}, editor visible: ${paletteFromChat.editorVisible}`);
check('the editor is left on the file it had', paletteFromChat.file === paletteFromChat.openFile,
  `${paletteFromChat.file} vs ${paletteFromChat.openFile}`);

await cdp.eval(`(() => { window.__texai.chat.setView('source'); return true; })()`);
await sleep(300);

// The shortcut itself, dispatched as a real key event: Cmd-P on a Mac,
// Ctrl-P elsewhere. It has to win against CodeMirror, which has the focus.
const mac = await cdp.eval(`navigator.platform.toUpperCase().includes('MAC')`);
const modifiers = mac ? 4 : 2;
const key = (type, name, code, vk) => cdp.send('Input.dispatchKeyEvent', {
  type, modifiers: name === 'Escape' ? 0 : modifiers, key: name, code,
  windowsVirtualKeyCode: vk, nativeVirtualKeyCode: vk,
});

await key('rawKeyDown', 'p', 'KeyP', 80);
await key('keyUp', 'p', 'KeyP', 80);
await sleep(300);
const byShortcut = await cdp.json(`(() => {
  const cm = window.__texai.editor.cm;
  return {
    open: !document.getElementById('jump').hidden,
    focused: document.activeElement === document.getElementById('jump-input'),
    cursorLine: cm.getLine(cm.getCursor().line),
    dirty: window.__texai.editor.dirty,
  };
})()`);
console.log('palette shortcut:', byShortcut);
check(`${mac ? 'Cmd' : 'Ctrl'}-P opens the palette from the editor`,
  byShortcut.open && byShortcut.focused, JSON.stringify(byShortcut));
check('and the keystroke never reaches the buffer',
  !byShortcut.dirty && byShortcut.cursorLine === '\\subsection{Households}',
  JSON.stringify(byShortcut));

await key('rawKeyDown', 'Escape', 'Escape', 27);
await key('keyUp', 'Escape', 'Escape', 27);
await sleep(250);
check('Esc closes it again', await cdp.eval(`document.getElementById('jump').hidden`));

await cdp.eval(`(() => { window.__texai.chat.setView('chat'); return true; })()`);

/* ---------------- the document's own links ---------------- */

// hyperref turns \ref into a link annotation, and clicking one should go where
// it points. The example loads hyperref for exactly this.
const linkLayer = await cdp.json(`(async () => {
  const viewer = window.__texai.viewer;
  viewer.container.scrollTop = 0;
  await new Promise(r => setTimeout(r, 800));
  const anchors = [...document.querySelectorAll('#viewer .linkLayer a')];
  const first = anchors[0]?.getBoundingClientRect();
  const page = anchors[0]?.closest('.page')?.getBoundingClientRect();
  return {
    count: anchors.length,
    hasSize: first ? first.width > 4 && first.height > 4 : false,
    insidePage: first && page
      ? first.left >= page.left - 1 && first.right <= page.right + 1
      : false,
    external: anchors.filter(a => a.getAttribute('href')).length,
  };
})()`);
console.log('link layer:', linkLayer);
check("the PDF's own links are laid over the page", linkLayer.count > 0, `${linkLayer.count} links`);
check('and they have a clickable area', linkLayer.hasSize && linkLayer.insidePage);

// Section~\\ref{sec:robustness} in main.tex points at a later page.
const followed = await cdp.json(`(async () => {
  const viewer = window.__texai.viewer;
  const container = viewer.container;
  container.scrollTop = 0;
  await new Promise(r => setTimeout(r, 700));

  // The link over the number in "Section~\\ref{sec:robustness}" on page 1.
  const anchor = [...document.querySelectorAll('#viewer .linkLayer a')]
    .filter(a => !a.getAttribute('href'))
    .find(a => a.closest('.page') === viewer.pageEntry(1).el);
  if (!anchor) return { error: 'no internal link on page 1' };

  const before = Math.round(container.scrollTop);
  const beforePage = viewer.currentPage;
  anchor.click();
  await new Promise(r => setTimeout(r, 1200));
  return {
    before,
    beforePage,
    after: Math.round(container.scrollTop),
    page: viewer.currentPage,
    flashes: document.querySelectorAll('#viewer .flash').length,
  };
})()`);
console.log('following a link:', followed);
check('clicking an internal link moves the PDF',
  !followed.error && followed.after !== followed.before,
  JSON.stringify(followed));
check('and it lands on the spot, not just the page', followed.flashes > 0,
  `${followed.flashes} flashes`);

// A destination on a later page: the page has to be resolved from a reference
// and scrolled to, which is the half a click cannot prove on page 1.
const crossPage = await cdp.json(`(async () => {
  const viewer = window.__texai.viewer;
  const dests = await viewer.doc.getDestinations();
  let picked = null;
  for (const [name, target] of Object.entries(dests)) {
    if (!Array.isArray(target) || typeof target[0] !== 'object') continue;
    const index = await viewer.doc.getPageIndex(target[0]);
    if (index >= 2) { picked = { name, index, target }; break; }
  }
  if (!picked) return { error: 'the example has no destination past page 2' };

  viewer.container.scrollTop = 0;
  await new Promise(r => setTimeout(r, 500));
  const ok = await viewer.goToDestination(picked.target);
  await new Promise(r => setTimeout(r, 900));
  const flash = document.querySelector('#viewer .flash');
  const fr = flash?.getBoundingClientRect();
  const bounds = viewer.container.getBoundingClientRect();
  return {
    ok,
    name: picked.name,
    want: picked.index + 1,
    page: viewer.currentPage,
    // Near the top of the view, not centred: you are being taken there to read.
    fromTop: fr ? Math.round(fr.top - bounds.top) : null,
    height: Math.round(bounds.height),
  };
})()`);
console.log('cross-page destination:', crossPage);
check('a destination resolves to its own page', crossPage.ok && crossPage.page === crossPage.want,
  `${crossPage.name} -> page ${crossPage.page}, wanted ${crossPage.want}`);
check('and arrives near the top of the view, ready to read on',
  crossPage.fromTop !== null && crossPage.fromTop > 0 && crossPage.fromTop < crossPage.height * 0.4,
  `${crossPage.fromTop}px into a ${crossPage.height}px view`);

// A modifier over a link still belongs to texai: attach the passage, open the
// source. The link must not swallow it and must not navigate.
const modifierOverLink = await cdp.json(`(async () => {
  const viewer = window.__texai.viewer;
  const container = viewer.container;
  container.scrollTop = 0;
  await new Promise(r => setTimeout(r, 700));
  const anchor = [...document.querySelectorAll('#viewer .linkLayer a')]
    .filter(a => !a.getAttribute('href'))
    .find(a => a.closest('.page') === viewer.pageEntry(1).el);
  if (!anchor) return { error: 'no internal link on page 1' };
  const before = Math.round(container.scrollTop);
  anchor.dispatchEvent(new MouseEvent('click', {
    bubbles: true, cancelable: true, altKey: true,
  }));
  await new Promise(r => setTimeout(r, 800));
  return { before, after: Math.round(container.scrollTop) };
})()`);
console.log('alt-click over a link:', modifierOverLink);
check('a modifier over a link does not follow it',
  !modifierOverLink.error && modifierOverLink.after === modifierOverLink.before,
  JSON.stringify(modifierOverLink));

await cdp.eval(`(() => { document.getElementById('viewer-container').scrollTop = 0; return true; })()`);
await sleep(600);

/* ---------------- downloading, and the way back ---------------- */

const download = await cdp.json(`(() => {
  const a = document.getElementById('download-pdf');
  const r = a.getBoundingClientRect();
  const toolbar = document.querySelector('.toolbar').getBoundingClientRect();
  return {
    href: a.getAttribute('href'),
    name: a.getAttribute('download'),
    sameOrigin: new URL(a.href).origin === location.origin,
    inToolbar: r.top >= toolbar.top - 1 && r.bottom <= toolbar.bottom + 1 && r.width > 8,
  };
})()`);
console.log('download link:', download);
check('the download points at the PDF being viewed',
  (download.href || '').startsWith('api/pdf?v='), String(download.href));
check('and saves it under its own name', download.name === 'main.pdf', String(download.name));
check('it is a same-origin link in the toolbar', download.sameOrigin && download.inToolbar);

// Back and forward walk the places the document has taken you. Scrolling by
// hand is not one of them; it only moves where "back" leads.
const historyWalk = await cdp.json(`(async () => {
  const { viewer, history } = window.__texai;
  const container = viewer.container;
  const back = document.getElementById('view-back');
  const forward = document.getElementById('view-forward');

  history.reset();
  container.scrollTop = 0;
  await new Promise(r => setTimeout(r, 500));
  const atStart = { back: back.disabled, forward: forward.disabled };

  // Reading on by hand: still nothing to go back to.
  container.scrollTop = 400;
  await new Promise(r => setTimeout(r, 400));
  const afterScrolling = { back: back.disabled, forward: forward.disabled };
  const left = Math.round(container.scrollTop);

  // A jump: this is what the arrows are for.
  const dests = await viewer.doc.getDestinations();
  let target = null;
  for (const [, dest] of Object.entries(dests)) {
    if (!Array.isArray(dest) || typeof dest[0] !== 'object') continue;
    if (await viewer.doc.getPageIndex(dest[0]) >= 2) { target = dest; break; }
  }
  await viewer.goToDestination(target);
  await new Promise(r => setTimeout(r, 900));
  const jumpedTo = Math.round(container.scrollTop);
  const afterJump = { back: back.disabled, forward: forward.disabled };

  back.click();
  await new Promise(r => setTimeout(r, 900));
  const wentBack = Math.round(container.scrollTop);
  const afterBack = { back: back.disabled, forward: forward.disabled };

  forward.click();
  await new Promise(r => setTimeout(r, 900));
  const wentForward = Math.round(container.scrollTop);

  return { atStart, afterScrolling, left, jumpedTo, afterJump, wentBack, afterBack, wentForward };
})()`);
console.log('back and forward:', historyWalk);

check('both arrows start with nowhere to go',
  historyWalk.atStart.back && historyWalk.atStart.forward);
check('scrolling by hand is not a place in the history',
  historyWalk.afterScrolling.back && historyWalk.afterScrolling.forward);
check('a jump moves the page and lights the back arrow',
  historyWalk.jumpedTo !== historyWalk.left && !historyWalk.afterJump.back,
  `${historyWalk.left} -> ${historyWalk.jumpedTo}`);
check('back returns to where you were reading',
  Math.abs(historyWalk.wentBack - historyWalk.left) <= 8,
  `${historyWalk.wentBack} vs ${historyWalk.left}`);
check('and forward lights up once you have gone back', !historyWalk.afterBack.forward);
check('forward returns to the jump',
  Math.abs(historyWalk.wentForward - historyWalk.jumpedTo) <= 8,
  `${historyWalk.wentForward} vs ${historyWalk.jumpedTo}`);

await cdp.eval(`(() => {
  window.__texai.history.reset();
  document.getElementById('viewer-container').scrollTop = 0;
  return true;
})()`);
await sleep(600);

/* ---------------- the contents beside the PDF ---------------- */

// One document, not four files: main.tex with every \input spliced in where it
// appears, and no \input rows left over.
const contents = await cdp.json(`(async () => {
  window.__texai.chat.setView('chat');
  const panel = document.getElementById('contents');
  if (panel.hidden) document.getElementById('contents-toggle').click();
  await new Promise(r => setTimeout(r, 1200));
  const rows = [...document.querySelectorAll('#contents-list .outline-row')];
  const viewer = document.getElementById('viewer-container').getBoundingClientRect();
  const box = panel.getBoundingClientRect();
  return {
    titles: rows.map(r => r.textContent),
    levels: rows.map(r => r.className.match(/lvl-(\\d)/)?.[1]),
    files: rows.map(r => r.title.split(':')[0]),
    inputs: rows.filter(r => r.classList.contains('kind-input')).length,
    panelW: Math.round(box.width),
    viewerW: Math.round(viewer.width),
    sideBySide: Math.abs(box.top - viewer.top) <= 1 && box.right <= viewer.left + 1,
    insidePane: box.bottom <= document.querySelector('.canvas-pane').getBoundingClientRect().bottom + 1,
    rootScrollH: document.documentElement.scrollHeight,
    rootClientH: document.documentElement.clientHeight,
    canvasScrolledSideways: document.querySelector('.canvas-pane').scrollLeft,
  };
})()`);
console.log('contents:', contents);

check('the contents run in document order, across files',
  contents.titles.join('|').startsWith('Introduction|Model|Households|Steady state|Robustness'),
  contents.titles.join(' | '));
check('the files pulled in are expanded, not listed', contents.inputs === 0,
  String(contents.inputs));
check('a section from another file sits under the one that pulled it in',
  contents.files.includes('sections/model.tex') && contents.files.includes('main.tex'),
  [...new Set(contents.files)].join(', '));
check('depth is measured across the whole document, not per file',
  contents.levels[contents.titles.indexOf('Households')] >
    contents.levels[contents.titles.indexOf('Model')],
  contents.levels.join(''));
check('the contents sit beside the page', contents.sideBySide && contents.insidePane);
check('the page keeps its width', contents.viewerW > 300, `${contents.viewerW}px`);
check('the contents do not widen the column past its clamp', contents.panelW <= 280,
  `${contents.panelW}px`);
check('nor make the page scroll', contents.rootScrollH <= contents.rootClientH + 1
  && contents.canvasScrolledSideways === 0);

// Clicking a heading is a request to read it, not to edit it.
const contentsClick = await cdp.json(`(async () => {
  const container = document.getElementById('viewer-container');
  container.scrollTop = 0;
  await new Promise(r => setTimeout(r, 300));
  const row = [...document.querySelectorAll('#contents-list .outline-row')]
    .find(r => r.textContent === 'Conclusion');
  row.click();
  await new Promise(r => setTimeout(r, 1200));
  return {
    scrolled: Math.round(container.scrollTop),
    page: window.__texai.viewer.currentPage,
    flashes: document.querySelectorAll('#viewer .flash').length,
    view: window.__texai.chat.view,
  };
})()`);
console.log('contents click:', contentsClick);
check('clicking the contents scrolls the PDF there',
  contentsClick.scrolled > 0 && contentsClick.flashes > 0,
  `scrollTop ${contentsClick.scrolled}, page ${contentsClick.page}`);
check('and leaves the panel alone', contentsClick.view === 'chat', contentsClick.view);

// Alt-click is the same modifier as on the page itself: take me to the source.
const contentsAltClick = await cdp.json(`(async () => {
  const row = [...document.querySelectorAll('#contents-list .outline-row')]
    .find(r => r.textContent === 'Households');
  row.dispatchEvent(new MouseEvent('click', { altKey: true, bubbles: true, cancelable: true }));
  await new Promise(r => setTimeout(r, 900));
  const ed = window.__texai.editor;
  return { view: window.__texai.chat.view, file: ed.file, text: ed.cm.getLine(ed.cm.getCursor().line) };
})()`);
console.log('contents alt-click:', contentsAltClick);
check('alt-clicking the contents opens the source instead',
  contentsAltClick.view === 'source' && contentsAltClick.file === 'sections/model.tex'
    && contentsAltClick.text === '\\subsection{Households}',
  JSON.stringify(contentsAltClick));

const contentsFold = await cdp.json(`(async () => {
  const container = document.getElementById('viewer-container');
  const button = document.getElementById('contents-toggle');
  window.__texai.viewer.setFitWidth();
  await new Promise(r => setTimeout(r, 400));
  const open = {
    viewerW: Math.round(container.getBoundingClientRect().width),
    sideways: container.scrollWidth > container.clientWidth + 1,
  };
  button.click();
  await new Promise(r => setTimeout(r, 600));
  const folded = {
    panelW: document.getElementById('contents').getBoundingClientRect().width,
    viewerW: Math.round(container.getBoundingClientRect().width),
    sideways: container.scrollWidth > container.clientWidth + 1,
  };
  return { open, folded, stored: localStorage.getItem('texai.contents') };
})()`);
console.log('contents fold:', contentsFold);
check('the contents fold away and give the page the room', contentsFold.folded.panelW === 0
  && contentsFold.folded.viewerW > contentsFold.open.viewerW,
  `${contentsFold.folded.viewerW} vs ${contentsFold.open.viewerW}`);
check('a fitted page is refitted on both sides of the toggle',
  !contentsFold.open.sideways && !contentsFold.folded.sideways,
  JSON.stringify({ open: contentsFold.open.sideways, folded: contentsFold.folded.sideways }));
check('and the choice is remembered', contentsFold.stored === '0', String(contentsFold.stored));

// These jumps left the view on the last page. Put it back on page 1 for what
// follows, which matches against a text layer the viewer only keeps for pages
// near the screen.
await cdp.eval(`(() => { document.getElementById('viewer-container').scrollTop = 0; return true; })()`);
for (let i = 0; i < 20; i += 1) {
  const spans = await cdp.eval(
    `window.__texai.viewer.pageEntry(1).el.querySelectorAll('.textLayer span').length`
  );
  if (spans > 20) break;
  await sleep(300);
}

/* ---------------- the git pill and panel ---------------- */

// Geometry only. This suite runs against example/, which lives inside texai's
// own repository, so it must never click Commit, Pull or Push.

const gitPill = await cdp.json(`(() => {
  const pill = document.getElementById('git-pill');
  const r = pill.getBoundingClientRect();
  // Git is the project's, not the page's: on the window's bar.
  const toolbar = document.querySelector('.app-bar').getBoundingClientRect();
  return {
    visible: r.height > 0,
    insideToolbar: r.top >= toolbar.top - 1 && r.bottom <= toolbar.bottom + 1,
    onScreen: r.right <= window.innerWidth + 1 && r.left >= 0,
    width: Math.round(r.width),
    iconWidth: Math.round(pill.querySelector('svg')?.getBoundingClientRect().width || 0),
    branch: document.getElementById('git-branch').textContent,
  };
})()`);
console.log('git pill:', gitPill);
check('the git pill sits in the toolbar', gitPill.visible && gitPill.insideToolbar, JSON.stringify(gitPill));
check('the git pill stays on screen', gitPill.onScreen, `right edge at ${gitPill.width}px wide`);
check('the branch icon is drawn', gitPill.iconWidth > 4, `${gitPill.iconWidth}px`);
check('the pill is compact', gitPill.width <= 220, `${gitPill.width}px`);

// A long branch name must not stretch the toolbar.
const longBranch = await cdp.json(`(() => {
  const el = document.getElementById('git-branch');
  const was = el.textContent;
  el.textContent = 'feature/a-very-long-branch-name-that-someone-really-used';
  const pill = document.getElementById('git-pill').getBoundingClientRect();
  const out = {
    width: Math.round(pill.width),
    onScreen: pill.right <= window.innerWidth + 1,
    rootScroll: document.documentElement.scrollWidth <= document.documentElement.clientWidth,
  };
  el.textContent = was;
  return out;
})()`);
console.log('long branch name:', longBranch);
check('a long branch name does not overflow the toolbar', longBranch.onScreen && longBranch.width <= 240,
  `${longBranch.width}px`);
check('and does not make the page scroll sideways', longBranch.rootScroll);

const gitPanel = await cdp.json(`(async () => {
  document.getElementById('git-pill').click();
  await new Promise(r => setTimeout(r, 900));
  const panel = document.getElementById('git-panel');
  const r = panel.getBoundingClientRect();
  const files = document.getElementById('git-files');
  return {
    open: r.height > 0,
    onScreen: r.right <= window.innerWidth + 1 && r.bottom <= window.innerHeight + 1
      && r.left >= 0 && r.top >= 0,
    width: Math.round(r.width),
    filesScroll: files.scrollHeight > files.clientHeight ? files.clientHeight > 0 : true,
    filesMax: Math.round(files.getBoundingClientRect().height),
    buttonRows: document.querySelectorAll('#git-panel .git-buttons').length,
    composeHidden: document.getElementById('git-compose').hidden,
    aboveThePdf: (() => {
      const mid = { x: r.left + r.width / 2, y: r.top + r.height / 2 };
      const hit = document.elementFromPoint(mid.x, mid.y);
      return hit ? panel.contains(hit) : false;
    })(),
  };
})()`);
console.log('git panel:', gitPanel);
check('the git panel opens', gitPanel.open);
check('the git panel stays within the window', gitPanel.onScreen, JSON.stringify(gitPanel));
check('the git panel sits above the document', gitPanel.aboveThePdf);
check('its file list is bounded', gitPanel.filesMax <= 190, `${gitPanel.filesMax}px`);
check('the message box starts hidden', gitPanel.composeHidden);

// Escape closes it; so does clicking the document.
const dismiss = await cdp.json(`(async () => {
  document.dispatchEvent(new KeyboardEvent('keydown', { key: 'Escape', bubbles: true }));
  await new Promise(r => setTimeout(r, 250));
  const afterEscape = document.getElementById('git-panel').getBoundingClientRect().height;

  document.getElementById('git-pill').click();
  await new Promise(r => setTimeout(r, 700));
  const reopened = document.getElementById('git-panel').getBoundingClientRect().height;

  document.getElementById('viewer').dispatchEvent(new MouseEvent('click', { bubbles: true }));
  await new Promise(r => setTimeout(r, 250));
  const afterClickAway = document.getElementById('git-panel').getBoundingClientRect().height;
  return { afterEscape: Math.round(afterEscape), reopened: Math.round(reopened), afterClickAway: Math.round(afterClickAway) };
})()`);
console.log('dismissing:', dismiss);
check('Escape closes the git panel', dismiss.afterEscape === 0, `${dismiss.afterEscape}px`);
check('the pill reopens it', dismiss.reopened > 0, `${dismiss.reopened}px`);
check('clicking the document closes it', dismiss.afterClickAway === 0, `${dismiss.afterClickAway}px`);

// A project outside git shows no pill at all.
const noRepo = await cdp.json(`(() => {
  const git = window.__texai.git;
  const real = git.status;
  git.status = { repo: false, reason: 'not a repo', dirty: 0, ahead: 0, behind: 0, files: [] };
  git._render();
  const hidden = document.getElementById('git-pill').getBoundingClientRect().height === 0;
  git.status = real;
  git._render();
  const backAgain = document.getElementById('git-pill').getBoundingClientRect().height > 0;
  return { hidden, backAgain };
})()`);
console.log('outside git:', noRepo);
check('a project outside git shows no pill', noRepo.hidden);
check('and the pill returns for one inside git', noRepo.backAgain);

/* ---------------- the word under the cursor ---------------- */

// SyncTeX only ever answers with a line; the column comes from matching the
// word the text layer reports. These check the browser half of that, which is
// free: no agent, no build.

const wordProbe = await cdp.json(`(async () => {
  const spans = [...document.querySelectorAll('#viewer .textLayer span')];
  const span = spans.find(s => /\\bunremarkable\\b/.test(s.textContent));
  if (!span) return { error: 'the example no longer renders "unremarkable"' };
  span.scrollIntoView({ block: 'center' });
  await new Promise(r => setTimeout(r, 600));

  const at = span.textContent.indexOf('unremarkable');
  const range = document.createRange();
  range.setStart(span.firstChild, at);
  range.setEnd(span.firstChild, at + 'unremarkable'.length);
  const r = range.getBoundingClientRect();

  const middle = window.__texai.viewer.wordAtClientPoint(
    r.left + r.width / 2, r.top + r.height / 2);
  const firstLetter = window.__texai.viewer.wordAtClientPoint(r.left + 1, r.top + r.height / 2);
  const lastLetter = window.__texai.viewer.wordAtClientPoint(r.right - 1, r.top + r.height / 2);

  const page = document.querySelector('#viewer .page').getBoundingClientRect();
  const outside = window.__texai.viewer.wordAtClientPoint(page.left - 30, page.top + 40);

  return { middle, firstLetter, lastLetter, outside };
})()`);
console.log('word under the cursor:', JSON.stringify(wordProbe));

check('the word under the cursor is found', wordProbe.middle?.word === 'unremarkable',
  JSON.stringify(wordProbe.middle?.word));
check('its first letter resolves to the same word', wordProbe.firstLetter?.word === 'unremarkable',
  JSON.stringify(wordProbe.firstLetter?.word));
check('its last letter resolves to the same word', wordProbe.lastLetter?.word === 'unremarkable',
  JSON.stringify(wordProbe.lastLetter?.word));
check('it comes with context on both sides',
  wordProbe.middle?.before?.length > 0 && wordProbe.middle?.after?.length > 0,
  JSON.stringify({ before: wordProbe.middle?.before, after: wordProbe.middle?.after }));
check('the context words are real words',
  (wordProbe.middle?.before || []).every(w => /^[\w'-]+$/.test(w)),
  JSON.stringify(wordProbe.middle?.before));
check('a point off the page yields no word', wordProbe.outside === null,
  JSON.stringify(wordProbe.outside));

// Punctuation and markup must not leak into the word sent to the server.
const cleanliness = await cdp.json(`(() => {
  const spans = [...document.querySelectorAll('#viewer .textLayer span')];
  const out = [];
  for (const span of spans.slice(0, 40)) {
    const text = span.textContent;
    const m = /[A-Za-z]{5,}[.,;:]/.exec(text);   // a word followed by punctuation
    if (!m) continue;
    const at = m.index;
    const range = document.createRange();
    range.setStart(span.firstChild, at);
    range.setEnd(span.firstChild, at + m[0].length - 1);
    const r = range.getBoundingClientRect();
    if (!r.width || r.top < 0) continue;
    const got = window.__texai.viewer.wordAtClientPoint(r.left + r.width / 2, r.top + r.height / 2);
    out.push({ rendered: m[0], got: got?.word });
    if (out.length >= 3) break;
  }
  return out;
})()`);
console.log('punctuation:', JSON.stringify(cleanliness));
check('trailing punctuation is not part of the word',
  cleanliness.length === 0 || cleanliness.every(c => c.got && !/[.,;:]/.test(c.got)),
  JSON.stringify(cleanliness));

/* ---------------- clicking in the source moves the PDF ---------------- */

// The reverse of Cmd-click. Needs a real synctex binary, so it steps aside
// rather than failing when the example was never compiled with one.
const canLocate = await cdp.eval(
  `fetch('/api/locate?file=' + encodeURIComponent('sections/model.tex') + '&line=4')
     .then(r => r.ok).catch(() => false)`
);

if (!canLocate) {
  console.log('reverse sync: skipped (synctex could not answer)');
} else {
  await cdp.eval(`(async () => {
    window.__texai.chat.setView('source');
    await window.__texai.editor.open('sections/model.tex');
    await new Promise(r => setTimeout(r, 700));
    return true;
  })()`);

  const reverse = await cdp.json(`(async () => {
    const viewer = window.__texai.viewer;
    const ed = window.__texai.editor;
    viewer.container.scrollTop = 0;
    await new Promise(r => setTimeout(r, 400));
    const before = Math.round(viewer.container.scrollTop);

    // Click line 40 the way a person would, through a real mouse event.
    ed.cm.scrollIntoView({ line: 39, ch: 0 }, 120);
    await new Promise(r => setTimeout(r, 350));
    const c = ed.cm.charCoords({ line: 39, ch: 2 }, 'window');
    const x = Math.round(c.left + 2), y = Math.round((c.top + c.bottom) / 2);
    const target = document.elementFromPoint(x, y);
    for (const type of ['mousedown', 'mouseup']) {
      target.dispatchEvent(new MouseEvent(type, { bubbles: true, clientX: x, clientY: y, button: 0 }));
    }

    let flashes = 0, after = before;
    for (let i = 0; i < 30; i += 1) {
      await new Promise(r => setTimeout(r, 200));
      flashes = Math.max(flashes, document.querySelectorAll('.flash').length);
      after = Math.round(viewer.container.scrollTop);
      if (flashes && after !== before) break;
    }

    const flash = document.querySelector('.flash');
    const fr = flash ? flash.getBoundingClientRect() : null;
    const vr = viewer.container.getBoundingClientRect();
    // What the highlight actually covers, and how wide the rendered line under
    // it is: precision is the ratio of the two.
    const under = fr ? viewer.wordAtClientPoint(fr.left + 4, fr.top + fr.height / 2) : null;
    const lineWidth = fr
      ? Math.round(Math.max(...[...document.querySelectorAll('#viewer .textLayer span')]
          .map(s => s.getBoundingClientRect())
          .filter(r => Math.abs((r.top + r.bottom) / 2 - (fr.top + fr.height / 2)) < 6)
          .map(r => r.right) .concat([0]))
        - Math.min(...[...document.querySelectorAll('#viewer .textLayer span')]
          .map(s => s.getBoundingClientRect())
          .filter(r => Math.abs((r.top + r.bottom) / 2 - (fr.top + fr.height / 2)) < 6)
          .map(r => r.left).concat([1e6])))
      : 0;
    return {
      before, after, flashes,
      offCentre: fr ? Math.round(Math.abs((fr.top + fr.height / 2) - (vr.top + vr.height / 2))) : null,
      flashW: fr ? Math.round(fr.width) : 0,
      flashH: fr ? Math.round(fr.height) : 0,
      lineWidth,
      wordUnder: under?.word ?? null,
      insideView: fr ? fr.top >= vr.top - 2 && fr.bottom <= vr.bottom + 2 : false,
    };
  })()`);
  console.log('reverse sync:', JSON.stringify(reverse));

  check('clicking in the source scrolls the PDF', reverse.after !== reverse.before,
    `${reverse.before} -> ${reverse.after}`);
  check('the zone is highlighted', reverse.flashes > 0, `${reverse.flashes} boxes`);
  check('the highlight has real size', reverse.flashW > 4 && reverse.flashH > 3,
    `${reverse.flashW}x${reverse.flashH}`);
  check('the target is centred, not merely on screen', reverse.offCentre !== null && reverse.offCentre < 80,
    `${reverse.offCentre}px off centre`);
  check('the highlight is inside the visible area', reverse.insideView);

  // Line 40 starts "objective, and differentiating with respect to…", and the
  // click landed on its first word — so that is what should be lit up, not the
  // whole rendered line it happens to sit in.
  check('the highlight is the phrase, not the whole line',
    reverse.lineWidth > 0 && reverse.flashW < reverse.lineWidth * 0.6,
    `${reverse.flashW}px of a ${reverse.lineWidth}px line`);
  check('and it starts on the word that was clicked', reverse.wordUnder === 'objective',
    String(reverse.wordUnder));

  // Typing must never yank the page around.
  const whileTyping = await cdp.json(`(async () => {
    const viewer = window.__texai.viewer;
    const ed = window.__texai.editor;
    const before = Math.round(viewer.container.scrollTop);
    ed.cm.setCursor({ line: 3, ch: 0 });
    ed.cm.replaceRange('% scratch\\n', { line: 3, ch: 0 });
    for (let i = 0; i < 5; i += 1) ed.cm.execCommand('goLineDown');
    await new Promise(r => setTimeout(r, 1200));
    const after = Math.round(viewer.container.scrollTop);
    ed.cm.undo();
    ed._setDirty(false);
    return { before, after };
  })()`);
  check('typing and arrow keys leave the PDF where it was',
    whileTyping.before === whileTyping.after, `${whileTyping.before} -> ${whileTyping.after}`);

  await cdp.eval(`(() => { window.__texai.chat.setView('chat'); return true; })()`);
}

/* ---------------- an outside edit merges into unsaved typing ---------------- */

// The agent rewrites files while you are typing in them. The buffer, the text
// it was loaded from and the file on disk are three versions, and the server
// merges them: edits in different places all survive, edits to the same lines
// are a real conflict. Nothing here writes to the project — the file on disk
// plays "theirs", and the base is doctored to describe what it used to say.

await cdp.eval(`(async () => {
  window.__texai.chat.setView('source');
  await window.__texai.editor.open('sections/model.tex');
  await new Promise(r => setTimeout(r, 600));
  return true;
})()`);

const merged = await cdp.json(`(async () => {
  const ed = window.__texai.editor;
  const disk = ed.cm.getValue();
  const lines = disk.split('\\n');
  // A line well away from the top, which the base will claim said something
  // else — so the disk version of it reads as an incoming change.
  const at = lines.findIndex((l, i) => i > 3 && l.trim().length > 8);
  const base = lines.map((l, i) => (i === at ? '% what it used to say' : l)).join('\\n');

  ed.baseText = base;
  ed._loading = true;
  ed.cm.setValue('% typing\\n' + base);       // the same base, plus unsaved typing
  ed._loading = false;
  ed._setDirty(true);
  ed.cm.setCursor({ line: at + 4, ch: 0 });   // reading somewhere below the change
  const cursorLine = ed.cm.getLine(ed.cm.getCursor().line);

  const result = await ed.sync();
  const marked = [...document.querySelectorAll('.editor-host .cm-merged-line')];
  const chip = document.getElementById('editor-merged');
  return {
    at,
    clean: result?.clean ?? null,
    changed: result?.changed ?? null,
    // The typing survived, and so did the line the agent wrote.
    tookBoth: ed.cm.getValue() === '% typing\\n' + disk,
    dirty: ed.dirty,
    baseIsDisk: ed.baseText === disk,
    markedLines: marked.length,
    // The wrapper holds the gutter's line number as well as the text, which is
    // how the check knows the colour landed on the right line and not another.
    markedText: marked.map(n => n.parentElement?.textContent ?? '').join('|').slice(0, 70),
    expected: lines[at].trim().slice(0, 30),
    chipShown: chip && !chip.hidden,
    chipText: chip?.textContent ?? '',
    cursorStillOn: ed.cm.getLine(ed.cm.getCursor().line) === cursorLine,
    status: document.getElementById('editor-status').textContent,
  };
})()`);
console.log('merge:', JSON.stringify(merged));
check('an edit elsewhere in the file merges in', merged.clean === true && merged.changed === true,
  JSON.stringify({ clean: merged.clean, changed: merged.changed }));
check('both the typing and the incoming change survive', merged.tookBoth === true);
check('the buffer stays unsaved, on the newer base',
  merged.dirty === true && merged.baseIsDisk === true, JSON.stringify(merged));
check('the merged-in line is the one highlighted',
  merged.markedLines === 1
    && merged.markedText.startsWith(String(merged.at + 2))
    && merged.markedText.includes(merged.expected),
  `${merged.markedLines} line(s): ${merged.markedText}`);
check('the bar says how much arrived', merged.chipShown === true && /1 merged/.test(merged.chipText),
  merged.chipText);
check('the cursor keeps its line', merged.cursorStillOn === true);
check('and it is reported without an error', /Merged one change/.test(merged.status), merged.status);

// The highlight has to be visible, not merely present in the class list.
const paint = await cdp.json(`(() => {
  const node = document.querySelector('.editor-host .cm-merged-line');
  const line = node?.parentElement;
  return {
    background: node ? getComputedStyle(node).backgroundColor : '',
    plain: line?.nextElementSibling
      ? getComputedStyle(line.nextElementSibling).backgroundColor : '',
  };
})()`);
console.log('merge highlight:', JSON.stringify(paint));
check('the merged lines are actually coloured',
  /rgba?\(/.test(paint.background) && !/rgba\(0, 0, 0, 0\)/.test(paint.background),
  paint.background);

// Clicking the count visits what came in.
const visited = await cdp.json(`(() => {
  const ed = window.__texai.editor;
  ed.cm.setCursor({ line: 0, ch: 0 });
  document.getElementById('editor-merged').click();
  return { line: ed.cm.getCursor().line };
})()`);
check('clicking the count goes to the change', visited.line === merged.at + 1,
  `line ${visited.line}, expected ${merged.at + 1}`);

// The other half of the bargain: edits to the same lines are still refused.
const clash = await cdp.json(`(async () => {
  const ed = window.__texai.editor;
  const disk = ed.baseText;
  const lines = disk.split('\\n');
  const at = lines.findIndex((l, i) => i > 3 && l.trim().length > 8);
  const base = lines.map((l, i) => (i === at ? '% what it used to say' : l)).join('\\n');
  const mine = lines.map((l, i) => (i === at ? '% my own version of it' : l)).join('\\n');

  ed.baseText = base;
  ed._loading = true;
  ed.cm.setValue(mine);
  ed._loading = false;
  ed._setDirty(true);

  const result = await ed.sync();
  const out = {
    clean: result?.clean ?? null,
    kept: ed.cm.getValue() === mine,
    status: document.getElementById('editor-status').textContent,
  };
  // Put the editor back on the real file before anything else runs.
  ed._setDirty(false);
  await ed.reload({ force: true });
  out.restored = ed.cm.getValue() === disk && !ed.dirty;
  return out;
})()`);
console.log('merge clash:', JSON.stringify(clash));
check('two edits to the same line are still a conflict', clash.clean === false, JSON.stringify(clash));
check('and the buffer is left exactly as it was', clash.kept === true);
check('with an explanation naming the way out', /Reload/.test(clash.status), clash.status);
check('reloading takes the version on disk', clash.restored === true);

/* ---------------- and the way out is not next to Save ---------------- */

// Reload is the one control here that can throw unsaved work away, so it lives
// in a menu instead of a button's width from Save.
const menu = await cdp.json(`(() => {
  const revert = document.getElementById('editor-revert');
  const menu = document.getElementById('editor-menu');
  const pop = document.getElementById('editor-menu-pop');
  const save = document.getElementById('editor-save');
  const reachable = () => !pop.hidden && revert.getBoundingClientRect().width > 0;

  const closed = reachable();
  menu.click();
  const opened = reachable();
  const r = revert.getBoundingClientRect();
  const s = save.getBoundingClientRect();

  document.dispatchEvent(new KeyboardEvent('keydown', { key: 'Escape', bubbles: true }));
  const afterEscape = reachable();

  menu.click();
  document.getElementById('editor-host').dispatchEvent(new MouseEvent('click', { bubbles: true }));
  const afterClickAway = reachable();
  return {
    closed, opened, afterEscape, afterClickAway,
    belowTheBar: Math.round(r.top - s.bottom),
    onScreen: r.left >= 0 && r.right <= window.innerWidth + 1,
    expanded: menu.getAttribute('aria-expanded'),
  };
})()`);
console.log('editor menu:', JSON.stringify(menu));
check('Reload is not a click away from Save', menu.closed === false);
check('the menu reveals it', menu.opened === true);
check('below the bar, not beside Save', menu.belowTheBar > 0, `${menu.belowTheBar}px below`);
check('and inside the window', menu.onScreen === true);
check('Escape closes the menu', menu.afterEscape === false);
check('clicking the buffer closes it', menu.afterClickAway === false);
check('the toggle reports its state', menu.expanded === 'false', String(menu.expanded));

// And the item still does what the button did.
const reloaded = await cdp.json(`(async () => {
  const ed = window.__texai.editor;
  ed._loading = true;
  ed.cm.setValue('% nothing like what is on disk\\n');
  ed._loading = false;
  ed._setDirty(false);   // no confirm to answer: headless cannot dismiss one

  document.getElementById('editor-menu').click();
  document.getElementById('editor-revert').click();
  await new Promise(r => setTimeout(r, 900));
  return {
    first: ed.cm.getLine(0),
    open: !document.getElementById('editor-menu-pop').hidden,
  };
})()`);
console.log('menu reload:', JSON.stringify(reloaded));
check('choosing it reloads the file', reloaded.first === '\\section{Model}', reloaded.first);
check('and closes the menu behind it', reloaded.open === false);

await cdp.eval(`(() => { window.__texai.chat.setView('chat'); return true; })()`);

/* ---------------- scrolling the two panes together ---------------- */

// Sync mode: whichever pane you scroll, the other follows, through the same
// SyncTeX mapping the clicks use. Needs a real synctex, so it steps aside when
// the example was not compiled with one.

if (!canLocate) {
  console.log('scroll sync: skipped (synctex could not answer)');
} else {
  await cdp.eval(`(async () => {
    const t = window.__texai;
    t.chat.setView('source');
    await t.editor.open('main.tex');
    t.viewer.container.scrollTop = 0;
    t.scrollSync.toggle(true);
    await new Promise(r => setTimeout(r, 1400));
    return true;
  })()`);

  // The page leads: scroll it deep into the document, and the source arrives.
  const followed = await cdp.json(`(async () => {
    const { viewer, editor } = window.__texai;
    const before = { file: editor.file, top: Math.round(editor.cm.getScrollInfo().top) };
    viewer.container.scrollTop = Math.round(viewer.container.scrollHeight * 0.45);
    await new Promise(r => setTimeout(r, 1800));

    const line = editor._syncedLine ? editor.cm.getLineNumber(editor._syncedLine) + 1 : null;
    const found = line
      ? await fetch('/api/locate?file=' + encodeURIComponent(editor.file) + '&line=' + line)
          .then(r => r.json())
      : null;
    return {
      before,
      file: editor.file,
      line,
      top: Math.round(editor.cm.getScrollInfo().top),
      marked: document.querySelectorAll('.editor-host .cm-synced-line').length,
      page: viewer.currentPage,
      locatedPage: found?.page ?? null,
      active: document.getElementById('toggle-sync').classList.contains('active'),
      cursor: editor.cm.getCursor().line,
    };
  })()`);
  console.log('page leads:', JSON.stringify(followed));
  check('the toggle reads as on', followed.active === true);
  check('scrolling the page moves the source',
    followed.file !== followed.before.file || followed.top !== followed.before.top,
    JSON.stringify({ before: followed.before, after: { file: followed.file, top: followed.top } }));
  check('the line it landed on is marked', followed.marked === 1, `${followed.marked} marked`);
  check('and that line really is on the page being shown',
    followed.locatedPage !== null && Math.abs(followed.locatedPage - followed.page) <= 1,
    `source line ${followed.line} is on page ${followed.locatedPage}, viewer on ${followed.page}`);

  // The source leads: scroll the buffer, and the page arrives.
  const led = await cdp.json(`(async () => {
    const { viewer, editor } = window.__texai;
    await editor.open('sections/results.tex');
    await new Promise(r => setTimeout(r, 1800));   // opening it moves the page too

    const beforeTop = Math.round(viewer.container.scrollTop);
    const target = 20;   // 0-based, well into the file
    editor.cm.scrollTo(null, editor.cm.charCoords({ line: target, ch: 0 }, 'local').top);
    await new Promise(r => setTimeout(r, 1800));

    const line = editor.topVisibleLine();
    const found = await fetch(
      '/api/locate?file=sections/results.tex&line=' + line + '&scan=25'
    ).then(r => r.json());
    return {
      beforeTop,
      afterTop: Math.round(viewer.container.scrollTop),
      line,
      found: !!found?.found,
      locatedPage: found?.page ?? null,
      page: viewer.currentPage,
    };
  })()`);
  console.log('source leads:', JSON.stringify(led));
  check('scrolling the source moves the page', led.afterTop !== led.beforeTop,
    `${led.beforeTop} -> ${led.afterTop}`);
  check('onto the page that line produced',
    led.found && Math.abs(led.locatedPage - led.page) <= 1,
    `line ${led.line} is on page ${led.locatedPage}, viewer on ${led.page}`);

  // The failure mode worth guarding: each answer arriving as the next question.
  const settled = await cdp.json(`(async () => {
    const { viewer, editor } = window.__texai;
    const a = {
      pdf: Math.round(viewer.container.scrollTop),
      src: Math.round(editor.cm.getScrollInfo().top),
    };
    await new Promise(r => setTimeout(r, 2200));
    return { a, b: {
      pdf: Math.round(viewer.container.scrollTop),
      src: Math.round(editor.cm.getScrollInfo().top),
    } };
  })()`);
  console.log('settling:', JSON.stringify(settled));
  check('the panes settle instead of chasing each other',
    settled.a.pdf === settled.b.pdf && settled.a.src === settled.b.src,
    JSON.stringify(settled));

  // And off is off — including after a reload, which is the next test.
  const off = await cdp.json(`(async () => {
    const { viewer, editor, scrollSync } = window.__texai;
    scrollSync.toggle(false);
    const before = Math.round(editor.cm.getScrollInfo().top);
    viewer.container.scrollTop = Math.max(0, viewer.container.scrollTop - 900);
    await new Promise(r => setTimeout(r, 1500));
    return {
      before,
      after: Math.round(editor.cm.getScrollInfo().top),
      marked: document.querySelectorAll('.editor-host .cm-synced-line').length,
      stored: localStorage.getItem('texai.sync'),
      pressed: document.getElementById('toggle-sync').getAttribute('aria-pressed'),
    };
  })()`);
  console.log('switched off:', JSON.stringify(off));
  check('switching it off stops the following', off.after === off.before,
    `${off.before} -> ${off.after}`);
  check('and takes the marker away', off.marked === 0, `${off.marked} marked`);
  check('the choice is remembered', off.stored === 'off' && off.pressed === 'false',
    JSON.stringify(off));
}

/* ---------------- a refresh comes back to the same place ---------------- */

// Reloads the page, so it runs late. The file and the line are remembered per
// project, and picked up when the Source tab next opens.
const wanted = await cdp.json(`(async () => {
  window.__texai.chat.setView('source');
  await window.__texai.editor.open('sections/robustness.tex');
  await new Promise(r => setTimeout(r, 400));
  window.__texai.editor.goToLine(23);
  await new Promise(r => setTimeout(r, 800));   // past the write's debounce
  const ed = window.__texai.editor;
  return { file: ed.file, line: ed.cm.getCursor().line, top: Math.round(ed.cm.getScrollInfo().top) };
})()`);

await cdp.send('Page.reload', { ignoreCache: true });
await sleep(3000);
for (let i = 0; i < 60; i += 1) {
  if (await cdp.eval(`document.querySelectorAll('#viewer canvas').length > 0`)) break;
  await sleep(500);
}

const restored = await cdp.json(`(async () => {
  window.__texai.chat.setView('source');
  await new Promise(r => setTimeout(r, 2500));
  const ed = window.__texai.editor;
  return {
    file: ed.file,
    line: ed.cm?.getCursor().line ?? null,
    top: Math.round(ed.cm?.getScrollInfo().top ?? -1),
  };
})()`);
console.log('after a refresh:', { wanted, restored });
check('a refresh comes back to the file you were in', restored.file === wanted.file,
  `${restored.file} vs ${wanted.file}`);
check('at the line you were on', restored.line === wanted.line,
  `${restored.line} vs ${wanted.line}`);
check('and scrolled where you had it', Math.abs(restored.top - wanted.top) <= 6,
  `${restored.top} vs ${wanted.top}`);

/* ---------------- the first alt-click must keep its cursor ---------------- */

// Opening the Source tab kicks off a default open of the root file. That used
// to race the click's own open and reset the cursor to the top of the buffer —
// invisible on a small project, reliable on a real one. Runs last, because it
// reloads the page.

if (canLocate) {
  await cdp.send('Page.reload', { ignoreCache: true });
  await sleep(3000);
  for (let i = 0; i < 60; i += 1) {
    if (await cdp.eval(`document.querySelectorAll('#viewer canvas').length > 0`)) break;
    await sleep(500);
  }

  // Stand in for a bigger project: make the file list the slow part.
  await cdp.eval(`(() => {
    const real = window.fetch;
    window.fetch = (u, o) => String(u).includes('api/source/files')
      ? new Promise(r => setTimeout(() => r(real(u, o)), 1200))
      : real(u, o);
    return true;
  })()`);
  await sleep(400);

  const spot = await cdp.json(`(async () => {
    const span = [...document.querySelectorAll('#viewer .textLayer span')]
      .find(s => /\\bunremarkable\\b/.test(s.textContent));
    if (!span) return null;
    span.scrollIntoView({ block: 'center' });
    await new Promise(r => setTimeout(r, 700));
    const at = span.textContent.indexOf('unremarkable');
    const rg = document.createRange();
    rg.setStart(span.firstChild, at);
    rg.setEnd(span.firstChild, at + 'unremarkable'.length);
    const r = rg.getBoundingClientRect();
    return { x: Math.round(r.left + r.width / 2), y: Math.round(r.top + r.height / 2) };
  })()`);

  if (!spot) {
    console.log('first-click race: skipped (the example no longer renders "unremarkable")');
  } else {
    await cdp.send('Input.dispatchMouseEvent',
      { type: 'mousePressed', x: spot.x, y: spot.y, button: 'left', clickCount: 1, modifiers: 1 });
    await cdp.send('Input.dispatchMouseEvent',
      { type: 'mouseReleased', x: spot.x, y: spot.y, button: 'left', clickCount: 1, modifiers: 1 });
    await sleep(4500);   // past the delayed default open, where a clobber would land

    const after = await cdp.json(`(() => {
      const ed = window.__texai.editor;
      if (!ed.cm) return null;
      const c = ed.cm.getCursor();
      return { file: ed.file, selected: ed.cm.getSelection(), line: c.line + 1, ch: c.ch };
    })()`);
    console.log('first alt-click, slow file list:', JSON.stringify(after));
    check('the first alt-click keeps its word', after?.selected === 'unremarkable',
      JSON.stringify(after));
    check('and is not reset to the top of the buffer', (after?.line ?? 1) > 1 || (after?.ch ?? 0) > 0,
      JSON.stringify(after));
  }
}

// ---------------- asking about a selection, on the page ----------------
// Everything short of sending: a request would start a real (billed) agent turn.
{
  const ready = await cdp.eval(`window.__texai.chat.agent.available && !window.__texai.chat.busy`);
  const spot = ready && await cdp.json(`(async () => {
    const span = [...document.querySelectorAll('#viewer .textLayer span')]
      .find(s => s.textContent.length > 40 && s.getBoundingClientRect().width > 200);
    if (!span) return null;
    span.scrollIntoView({ block: 'center' });
    await new Promise(r => setTimeout(r, 500));
    const r = span.getBoundingClientRect();
    return { x0: Math.round(r.left + 3), x1: Math.round(r.left + r.width * 0.6), y: Math.round(r.top + r.height / 2) };
  })()`);

  if (!spot) {
    console.log('asking on the page: skipped (no agent available, or no line of text to select)');
  } else {
    const mouse = (type, x, clickCount = 1) => cdp.send('Input.dispatchMouseEvent',
      { type, x, y: spot.y, button: 'left', clickCount });
    await mouse('mousePressed', spot.x0);
    for (let x = spot.x0; x <= spot.x1; x += 40) await mouse('mouseMoved', x);
    await mouse('mouseReleased', spot.x1);
    await sleep(200);

    const offered = await cdp.json(`(() => {
      const button = document.querySelector('.ask-button');
      const r = button.getBoundingClientRect();
      const sel = window.getSelection().getRangeAt(0).getClientRects();
      const last = sel[sel.length - 1];
      return {
        shown: !button.hidden,
        selected: window.getSelection().toString().length,
        // Above the end of the selection, not on top of the text after it.
        above: r.bottom <= last.top + 1,
        atEnd: Math.abs((r.left + r.width / 2) - last.right) < 4,
      };
    })()`);
    check('selecting text offers the ask button', offered.shown && offered.selected > 0, JSON.stringify(offered));
    check('the button sits just above the end of the selection', offered.above && offered.atEnd,
      JSON.stringify(offered));

    await cdp.eval(`document.querySelector('.ask-button').click()`);
    await sleep(200);
    const opened = await cdp.json(`(() => {
      const box = document.querySelector('.ask-box');
      const input = box?.querySelector('textarea');
      const page = document.querySelector('#viewer .page').getBoundingClientRect();
      const r = box?.getBoundingClientRect();
      return {
        box: !!box,
        focused: document.activeElement === input,
        highlights: document.querySelectorAll('.ask-highlight').length,
        buttonHidden: document.querySelector('.ask-button').hidden,
        onPage: r && r.left >= page.left && r.right <= page.right,
      };
    })()`);
    check('the button opens a request box with the cursor in it', opened.box && opened.focused,
      JSON.stringify(opened));
    check('the passage stays highlighted once the selection is gone', opened.highlights > 0,
      `${opened.highlights} boxes`);
    check('the request box stays on the page', opened.onPage === true);

    const modes = await cdp.json(`[...document.querySelectorAll('.ask-box .ask-mode button')]
      .map(b => [b.textContent, b.getAttribute('aria-checked')])`);
    check('the box offers auto · best · ×3 · ask, one of them on',
      modes.map(([label]) => label).join() === 'auto,best,×3,ask' &&
        modes.filter(([, on]) => on === 'true').length === 1,
      JSON.stringify(modes));

    await cdp.send('Input.dispatchKeyEvent', { type: 'keyDown', key: 'Escape', code: 'Escape', windowsVirtualKeyCode: 27 });
    await cdp.send('Input.dispatchKeyEvent', { type: 'keyUp', key: 'Escape', code: 'Escape', windowsVirtualKeyCode: 27 });
    await sleep(150);
    const escaped = await cdp.json(`({
      box: !!document.querySelector('.ask-box'),
      highlights: document.querySelectorAll('.ask-highlight').length,
    })`);
    check('Escape closes the box and its highlight', !escaped.box && escaped.highlights === 0,
      JSON.stringify(escaped));

    // A double-click selects a word too, but that one belongs to the in-place editor.
    await mouse('mousePressed', spot.x0 + 30, 1);
    await mouse('mouseReleased', spot.x0 + 30, 1);
    await mouse('mousePressed', spot.x0 + 30, 2);
    await mouse('mouseReleased', spot.x0 + 30, 2);
    await sleep(300);
    const doubled = await cdp.json(`({
      offered: !document.querySelector('.ask-button').hidden,
      editor: !!window.__texai.inline.session,
    })`);
    check('a double-click opens the editor, not the ask button', !doubled.offered, JSON.stringify(doubled));
    await cdp.eval(`window.__texai.inline.close()`);
  }
}

// ---------------- switching the paragraph guides off ----------------
{
  const count = `JSON.stringify({
    bars: document.querySelectorAll('#viewer .para-bar').length,
    notes: document.querySelectorAll('#viewer .note-layer button').length,
    pressed: document.getElementById('toggle-guides').getAttribute('aria-pressed'),
    stored: localStorage.getItem('texai:show-guides'),
  })`;
  // Off until asked for: on the page alone the bars are only colour.
  const start = JSON.parse(await cdp.eval(count));
  // While they are off a refresh must still hand on the annotations, which
  // arrive with the bars.
  const delivered = await cdp.eval(`(async () => {
    const guide = window.__texai.paraGuide;
    const pass = guide.onAnnotations;
    let calls = 0;
    guide.onAnnotations = (items) => { calls += 1; pass(items); };
    await guide.refresh();
    guide.onAnnotations = pass;
    return calls;
  })()`);
  await cdp.eval(`document.getElementById('toggle-guides').click()`);
  await sleep(200);
  const on = JSON.parse(await cdp.eval(count));
  // A redraw (scroll, zoom, rebuild) must keep them as they were left.
  await cdp.eval(`window.__texai.paraGuide.refresh()`);
  await sleep(200);
  const refreshed = JSON.parse(await cdp.eval(count));
  await cdp.eval(`document.getElementById('toggle-guides').click()`);
  await sleep(200);
  const off = JSON.parse(await cdp.eval(count));
  console.log('guides:', JSON.stringify({ start, on, refreshed, off, delivered }));
  check('the guides are off by default', start.bars === 0 && start.pressed === 'false', `${start.bars} bars`);
  check('the notes still refresh while they are off', delivered === 1, `${delivered} deliveries`);
  check('Guides switches the bars on', on.bars > 0 && on.pressed === 'true', `${on.bars} bars`);
  check('and leaves the notes alone', on.notes === start.notes, `${start.notes} -> ${on.notes}`);
  check('they stay on through a refresh, and are remembered',
    refreshed.bars === on.bars && refreshed.stored === '1', JSON.stringify(refreshed));
  check('switching them off takes them away again',
    off.bars === 0 && off.stored === '0', `${off.bars} bars`);
}

// ---------------- putting the right-hand panel away ----------------
{
  const measure = `(() => {
    const pane = document.querySelector('.chat-pane').getBoundingClientRect();
    const canvas = document.querySelector('.canvas-pane').getBoundingClientRect();
    return {
      pane: pane.width,
      canvas: Math.round(canvas.width),
      window: window.innerWidth,
      page: Math.round(document.querySelector('#viewer .page').getBoundingClientRect().width),
      pressed: document.getElementById('layout-label').textContent,
      stored: localStorage.getItem('texai.layout'),
      ticked: [...document.querySelectorAll('#layout-menu [aria-pressed="true"]')].map((b) => b.dataset.layout).join(),
    };
  })()`;
  const shown = await cdp.json(measure);
  await cdp.eval(`window.__texai.viewer.setFitWidth()`);
  const fitted = await cdp.json(measure);
  // How much is on screen is one menu on the window's bar: the page alone.
  await cdp.eval(`document.getElementById('layout-button').click()`);
  const offered = await cdp.json(`({
    open: !document.getElementById('layout-menu').hidden,
    choices: [...document.querySelectorAll('#layout-menu [data-layout]')].map((b) => b.dataset.layout),
  })`);
  check('one menu says how much is on screen, from the least to the most',
    offered.open && offered.choices.join() === 'page,chat,source,all', JSON.stringify(offered));
  await cdp.eval(`document.querySelector('#layout-menu [data-layout="page"]').click()`);
  await sleep(400);
  const hidden = await cdp.json(measure);
  console.log('panel:', JSON.stringify({ shown, hidden }));
  check('hiding the panel takes it out of the layout', hidden.pane === 0, `${hidden.pane}px`);
  check('the page side takes the whole window', hidden.canvas === hidden.window,
    `${hidden.canvas} vs ${hidden.window}`);
  check('a fitted page grows into the room', hidden.page > fitted.page, `${fitted.page} -> ${hidden.page}`);
  check('the button says which layout it is, the menu is put away, and it is remembered',
    hidden.pressed === 'Page' && hidden.stored === 'page' && hidden.ticked === 'page'
      && await cdp.eval(`document.getElementById('layout-menu').hidden`),
    `${hidden.pressed} / ${hidden.stored}`);

  await cdp.eval(`document.querySelector('#layout-menu [data-layout="chat"]').click()`);
  await sleep(300);
  const back = await cdp.json(measure);
  check('showing it again restores the panel', back.pane > 200 && back.pressed === 'Page and chat', `${back.pane}px`);

  // The source beside the page; and then the source and the chat, each in a column.
  const beside = async (layout) => {
    await cdp.eval(`document.querySelector('#layout-menu [data-layout="${layout}"]').click()`);
    await sleep(500);
    return cdp.json(`(() => {
      const r = (id) => document.getElementById(id).getBoundingClientRect();
      const shown = (id) => !document.getElementById(id).hidden && r(id).width > 0;
      return {
        label: document.getElementById('layout-label').textContent,
        source: shown('editor-pane'), chat: shown('messages'), composer: shown('composer'),
        sourceTab: shown('tab-source'),
        sideBySide: r('editor-pane').right <= r('messages').left + 1,
        pane: Math.round(document.querySelector('.chat-pane').getBoundingClientRect().width),
        active: document.querySelector('.tab.active').textContent,
        editorActive: window.__texai.editor.active,
      };
    })()`);
  };
  const withSource = await beside('source');
  check('Page and source shows the source in the panel',
    withSource.label === 'Page and source' && withSource.source && !withSource.chat
      && withSource.active === 'Source' && withSource.editorActive, JSON.stringify(withSource));
  const three = await beside('all');
  check('All three has the source and the chat side by side, and no Source tab',
    three.label === 'All three' && three.source && three.chat && three.composer
      && three.sideBySide && !three.sourceTab && three.editorActive && three.pane > withSource.pane,
    JSON.stringify(three));
  await cdp.eval(`window.__texai.chat.onEdit('main.tex', 5, 1, null)`);
  await sleep(300);
  const stillThree = await cdp.json(`({
    label: document.getElementById('layout-label').textContent,
    chat: !document.getElementById('messages').hidden,
  })`);
  check('opening a source there leaves the chat where it is',
    stillThree.label === 'All three' && stillThree.chat, JSON.stringify(stillThree));
  const twoAgain = await beside('chat');
  check('back to Page and chat: the source is a tab again',
    twoAgain.label === 'Page and chat' && !twoAgain.source && twoAgain.chat && twoAgain.sourceTab
      && twoAgain.pane < three.pane, JSON.stringify(twoAgain));
  // A tab pressed says so on the button too.
  await cdp.eval(`document.getElementById('tab-source').click()`);
  const byTab = await cdp.eval(`document.getElementById('layout-label').textContent`);
  await cdp.eval(`document.getElementById('tab-chat').click()`);
  check('the Source tab and the menu say the same thing', byTab === 'Page and source', byTab);

  // Opening a source needs the panel, so it comes back on its own.

  await cdp.eval(`window.__texai.setPanelVisible(false)`);
  await cdp.eval(`window.__texai.chat.onEdit('main.tex', 3, 1, null)`);
  await sleep(400);
  const reopened = await cdp.json(measure);
  check('opening a source brings the panel back', reopened.pane > 200, `${reopened.pane}px`);
}

// ---------------------------------------------------------------- Markdown

// The agent writes Markdown; the chat renders it, without mangling the LaTeX
// replies are full of and without ever parsing a reply as HTML.
{
  const md = await cdp.json(`(async () => {
    const { renderMarkdown } = await import('/static/markdown.js');
    const html = (t, opts) => {
      const d = document.createElement('div');
      d.append(renderMarkdown(t, opts));
      return d.innerHTML;
    };
    return {
      list: html('Notes:\\n- **A:** one\\n- two\\n  - nested\\n\\nAfter.'),
      latex: html('$x_1$ and $y_2$, $K^*$ and K^*, snake_case and *real* emphasis'),
      code: html('see \\x60sections/model.tex:12\\x60 and \\x60notes.md:3\\x60', { onRef: () => {} }),
      unsafe: html('<img src=x onerror=alert(1)> [x](javascript:alert(1))'),
    };
  })()`);
  check('Markdown lists render as lists, nested ones inside their item',
    md.list === '<p>Notes:</p><ul class="md-list"><li><strong>A:</strong> one</li><li>two'
      + '<ul class="md-list"><li>nested</li></ul></li></ul><p>After.</p>', md.list);
  check('LaTeX in a reply is never taken for emphasis',
    (md.latex.match(/<em>/g) || []).length === 1 && md.latex.includes('<em>real</em>')
      && md.latex.includes('K^*, snake_case'), md.latex);
  check('its math is picked out for typesetting', (md.latex.match(/class="md-math"/g) || []).length === 3,
    md.latex);
  check('a .tex reference in code becomes a link, anything else stays code',
    md.code.includes('class="md-inline file ref"') && md.code.includes('<code class="md-inline">notes.md:3</code>'),
    md.code);
  check('a reply is never parsed as HTML', !md.unsafe.includes('<img') && !md.unsafe.includes('<a '), md.unsafe);

  // Typeset, in the page: KaTeX loads on first use, with the paper's macros.
  const typeset = await cdp.json(`(async () => {
    const { renderMarkdown } = await import('/static/markdown.js');
    const box = document.createElement('div');
    box.className = 'agent-text';
    document.body.append(box);
    box.append(renderMarkdown([
      'Inline $\\\\alpha + \\\\beta$ costs $5 and $10.',
      '$$',
      'Y_t = A_t K_t^{\\\\alpha}',
      '$$',
      'Broken $\\\\notamacro{x}$ stays.',
    ].join('\\n')));
    for (let i = 0; i < 50 && !box.querySelector('.katex'); i++) await new Promise((r) => setTimeout(r, 100));
    await new Promise((r) => setTimeout(r, 100));
    const out = {
      inline: box.querySelectorAll('.md-math:not(.md-math-block) .katex').length,
      display: box.querySelectorAll('.md-math-block .katex-display').length,
      money: box.textContent.includes('costs $5 and $10'),
      broken: [...box.querySelectorAll('.md-math')].find((n) => !n.classList.contains('md-math-done'))?.textContent,
    };
    box.remove();
    return out;
  })()`);
  check('math is typeset with KaTeX, inline and displayed', typeset.inline === 1 && typeset.display === 1,
    JSON.stringify(typeset));
  check('a dollar amount is not math', typeset.money, JSON.stringify(typeset));
  check('what KaTeX cannot parse stays as written', typeset.broken === '$\\notamacro{x}$', typeset.broken);
}

// ---------------------------------------------------------------- sources

// A sourced sentence is found in the page's text by the words its LaTeX
// renders as, with gaps where it renders math or a reference instead.
{
  const words = await cdp.json(`(async () => {
    const { texTokens, stopsAt, GAP } = await import('/static/annotations.js');
    const show = (tex) => texTokens(tex).map((t) => (t === GAP ? '|' : t)).join(' ');
    const raw = (text) => [...text].map((ch) => [{}, 0, ch]);
    const stops = (text) => raw(text).map((_, i, all) => (stopsAt(all, i) ? i : -1)).filter((i) => i >= 0);
    return {
      plain: show('A \\\\emph{really} large effect~\\\\cite{card2018}.'),
      math: show('Our estimate of $\\\\hat{\\\\alpha} = 0.34$ sits inside that band.'),
      refs: show('As Table~\\\\ref{tab:main}\\\\label{x} shows, it is \\\\%5. % a comment'),
      accents: show("Erd\\\\H{o}s and G\\\\'{e}rard's view"),
      citeStop: stops('large (Card et al., 2018). Next'),
      bracketStop: stops('points [?]. 5.2 Transition'),
      noStop: stops('Card et al. (2018) find'),
    };
  })()`);
  check('a sentence is the words it renders as', words.plain === 'a really large effect |', words.plain);
  check('math and references are gaps, not words',
    words.math === 'our estimate of | sits inside that band' && words.refs === 'as table | shows it is 5',
    `${words.math} / ${words.refs}`);
  check("accents written as LaTeX fold like the PDF's", words.accents === 'erdos and gerards view',
    words.accents);
  check('a citation\'s "al." is not the end of the sentence',
    JSON.stringify(words.citeStop) === '[25]' && JSON.stringify(words.bracketStop) === '[10]'
      && JSON.stringify(words.noStop) === '[]',
    JSON.stringify([words.citeStop, words.bracketStop, words.noStop]));
}

// ---------------------------------------------------------------- toolbar

// The toolbar is one row at any width. It once wrapped its buttons onto two
// lines and pushed the git pill and the panel toggle out of the pane as soon as
// a paper had notes and sources to toggle — on a 1440px laptop, not a phone.
{
  const bar = await cdp.json(`(async () => {
    const sleep = (ms) => new Promise((r) => setTimeout(r, ms));
    const app = document.querySelector('.app');
    const toolbar = document.querySelector('.toolbar');
    // The worst case: every optional control showing.
    const optional = ['toggle-notes', 'toggle-sources', 'accept-all', 'git-pill']
      .map((id) => document.getElementById(id));
    const were = optional.map((el) => el.hidden);
    for (const el of optional) el.hidden = false;
    const out = {};
    for (const width of [1100, 900, 760, 640, 480, 400]) {
      app.style.gridTemplateColumns = width + 'px 4px 1fr';
      await sleep(60);
      const pane = toolbar.getBoundingClientRect();
      const shown = [...toolbar.children].filter((el) => el.getBoundingClientRect().width > 0);
      out[width] = {
        height: Math.round(pane.height),
        overflow: Math.round(Math.max(...shown.map((el) => el.getBoundingClientRect().right)) - pane.right),
        tallest: Math.round(Math.max(...shown.map((el) => el.getBoundingClientRect().height))),
        toggle: document.getElementById('layout-button').getBoundingClientRect().width > 0,
      };
    }
    app.style.gridTemplateColumns = '';
    optional.forEach((el, i) => { el.hidden = were[i]; });

    const menu = document.getElementById('view-menu');
    const button = document.getElementById('view-button');
    const opened = (button.click(), !menu.hidden);
    const guides = document.getElementById('toggle-guides');
    guides.click();
    const stayedOpen = !menu.hidden;
    guides.click();
    const box = menu.getBoundingClientRect();
    const onScreen = box.left >= 0 && box.right <= window.innerWidth && box.height > 0;
    document.dispatchEvent(new KeyboardEvent('keydown', { key: 'Escape' }));
    return { out, opened, stayedOpen, onScreen, closed: menu.hidden };
  })()`);
  console.log('toolbar:', JSON.stringify(bar));
  const sizes = Object.values(bar.out);
  check('the toolbar never spills out of its pane', sizes.every((s) => s.overflow <= 0 && s.toggle),
    JSON.stringify(bar.out));
  check('the toolbar stays one row high', sizes.every((s) => s.height < 56 && s.tallest < 36),
    JSON.stringify(bar.out));
  check('the View menu opens on screen, stays open for a tick, closes on Escape',
    bar.opened && bar.stayedOpen && bar.onScreen && bar.closed, JSON.stringify(bar));
}

// ---------------------------------------------------------------- model

// The model and effort picker sits on the composer, so its menu has to open
// upwards — below the button is the bottom of the window.
{
  const picker = await cdp.json(`(async () => {
    const sleep = (ms) => new Promise((r) => setTimeout(r, ms));
    window.__texai.setPanelVisible(true);
    document.getElementById('tab-chat').click();
    const button = document.getElementById('agent-settings-button');
    const menu = document.getElementById('agent-settings-menu');
    const label = document.getElementById('agent-settings-label');
    button.click();
    await sleep(50);
    const box = menu.getBoundingClientRect();
    const at = button.getBoundingClientRect();
    const items = [...menu.querySelectorAll('button')].map((b) => b.textContent);
    // By what the item is, not how it is spelt: the names are the runtime's
    // own once it has said which models there are ("Haiku", "Default (Opus 5)").
    const pick = (like) => [...menu.querySelectorAll('button')].find((b) => like.test(b.textContent)).click();
    pick(/^haiku$/i);
    await sleep(400);
    const chosen = label.textContent;
    const server = (await (await fetch('/api/info')).json()).agent.model;
    button.click();
    await sleep(50);
    const ticked = [...menu.querySelectorAll('[aria-pressed="true"]')].map((b) => b.textContent);
    pick(/^Default/);
    await sleep(400);
    return {
      visible: at.width > 0,
      above: box.bottom <= at.top && box.top >= 0 && box.height > 100,
      onScreen: box.left >= 0 && box.right <= window.innerWidth,
      items, chosen, server, ticked, back: label.textContent, closed: menu.hidden,
    };
  })()`);
  console.log('model picker:', JSON.stringify(picker));
  check('the model picker opens above the composer, on screen',
    picker.visible && picker.above && picker.onScreen, JSON.stringify(picker));
  check('it lists models and efforts, each with a default',
    picker.items.filter((t) => /^Default/.test(t)).length === 2
      && picker.items.some((t) => /^opus/i.test(t))
      && picker.items.includes('high'), JSON.stringify(picker.items));
  check('a pick reaches the server, shows on the button, and can be undone',
    /^haiku$/i.test(picker.chosen) && picker.server === 'haiku'
      && picker.ticked.some((t) => /^haiku$/i.test(t))
      // Back on the default: named for what it is, once the runtime has said.
      && !/haiku/i.test(picker.back) && picker.back.length > 0 && picker.closed,
    JSON.stringify(picker));
}

const until = async (expression, tries = 40) => {
  for (let i = 0; i < tries; i += 1) {
    if (await cdp.eval(expression)) return true;
    await sleep(250);
  }
  return false;
};

// ---------------- one bar for the window, one for the page ----------------
{
  await cdp.eval(`window.__texai.setLayout('chat')`);
  await sleep(300);
  const bars = await cdp.json(`(() => {
    const r = (n) => n.getBoundingClientRect();
    const bar = document.querySelector('.app-bar'), page = document.querySelector('.toolbar');
    const ids = (root) => [...root.querySelectorAll('[id]')].map((n) => n.id);
    return {
      barWidth: Math.round(r(bar).width), window: window.innerWidth,
      barAbove: r(bar).bottom <= r(page).top + 1 && r(bar).bottom <= r(document.querySelector('.chat-header')).top + 1,
      onBar: ['git-pill', 'layout-button', 'settings-button', 'pdf-name'].every((id) => ids(bar).includes(id)),
      onPage: ['contents-toggle', 'zoom-in', 'page-readout', 'pick-block', 'toggle-marks', 'view-button', 'download-pdf']
        .every((id) => ids(page).includes(id)),
      strays: ids(page).filter((id) => ['git-pill', 'home-link', 'conn', 'update-pill'].includes(id)),
      spill: Math.round(Math.max(...[...bar.children].filter((n) => r(n).width > 0).map((n) => r(n).right)) - r(bar).right),
    };
  })()`);
  console.log('bars:', JSON.stringify(bars));
  check('the window has a bar of its own, its whole width, over the panes',
    bars.barWidth === bars.window && bars.barAbove, JSON.stringify(bars));
  check('the project, git, the layout and settings are on it; what acts on the page is on the page\'s',
    bars.onBar && bars.onPage && bars.strays.length === 0 && bars.spill <= 0, JSON.stringify(bars));
}

// ---------------- settings: one place ----------------
{
  await cdp.eval(`document.getElementById('settings-button').click()`);
  await sleep(300);
  const settings = await cdp.json(`(() => {
    const dialog = document.getElementById('settings');
    const inside = (id) => dialog.contains(document.getElementById(id));
    const r = dialog.getBoundingClientRect();
    return {
      open: dialog.open,
      onScreen: r.top >= 0 && r.bottom <= window.innerHeight && r.left >= 0 && r.right <= window.innerWidth,
      has: ['settings-model', 'settings-effort', 'settings-web', 'settings-git', 'toggle-auto-accept',
        'toggle-sync', 'toggle-follow', 'git-sync'].filter(inside),
      models: document.getElementById('settings-model').options.length,
      facts: [...document.querySelectorAll('#settings-project dt')].map((n) => n.textContent),
      inViewMenu: [...document.querySelectorAll('#view-menu [id]')].map((n) => n.id),
      inModelMenu: (() => { document.getElementById('agent-settings-button').click();
        const labels = [...document.querySelectorAll('#agent-settings-menu .menu-label')].map((n) => n.textContent);
        document.getElementById('agent-settings-button').click(); return labels; })(),
    };
  })()`);
  console.log('settings:', JSON.stringify(settings));
  check('Settings opens over the page, and fits the window', settings.open && settings.onScreen, JSON.stringify(settings));
  check('it holds the model, what the agent may do, and how changes and the source are treated',
    settings.has.length === 8 && settings.models >= 1 && settings.facts.includes('Built with'),
    JSON.stringify(settings.has));
  check('the View menu is left with what is drawn on the page, and the model menu with the model',
    !settings.inViewMenu.some((id) => ['toggle-sync', 'toggle-auto-accept', 'toggle-follow'].includes(id))
      && settings.inViewMenu.includes('toggle-guides')
      && settings.inModelMenu.join() === 'Model,Effort', JSON.stringify([settings.inViewMenu, settings.inModelMenu]));
  const before = await cdp.eval(`document.getElementById('toggle-follow').getAttribute('aria-pressed')`);
  await cdp.eval(`document.getElementById('toggle-follow').click()`);
  const flipped = await cdp.json(`({
    pressed: document.getElementById('toggle-follow').getAttribute('aria-pressed'),
    follow: window.__texai.editor.follow,
  })`);
  await cdp.eval(`document.getElementById('toggle-follow').click()`);
  check('a switch there does what its tick did', flipped.pressed !== before && String(flipped.follow) === flipped.pressed,
    JSON.stringify({ before, flipped }));
  await cdp.eval(`document.getElementById('settings-close').click()`);
  check('and it closes', !(await cdp.eval(`document.getElementById('settings').open`)));
}

// ---------------- what is waiting, in one list ----------------
{
  const waiting = async () => {
    await cdp.eval(`window.__texai.waiting.render()`);
    return cdp.json(`({
      badge: document.querySelector('.waiting-count').hidden ? '' : document.querySelector('.waiting-count').textContent,
      shown: !document.getElementById('waiting').hidden,
      rows: [...document.querySelectorAll('.waiting-row')].map((r) => r.querySelector('.waiting-what').firstChild.textContent + ' / ' + r.querySelector('.waiting-act').textContent),
    })`);
  };
  await cdp.eval(`(() => {
    const t = window.__texai;
    t.__kept = { status: t.git.status, items: t.notes.items, marks: t.marks.marks, asks: t.chat._asks };
    t.git.status = { ...(t.git.status || {}), repo: true, behind: 0, sync: 'off', conflicted: false };
    t.notes.items = t.notes.items.filter((i) => i.place !== 'proposal');
    t.marks.marks = [];
    t.chat._asks = new Map();
  })()`);
  const none = await waiting();
  check('with nothing to do, the list is not there and the button carries no count',
    !none.shown && none.badge === '' && none.rows.length === 0, JSON.stringify(none));
  await cdp.eval(`(() => {
    const t = window.__texai;
    t.git.status = { ...t.git.status, behind: 2, upstream: 'origin/main' };
    t.marks.marks = [{ accepted: false, file: 'main.tex', newStart: 3 }, { accepted: true }, { accepted: false, file: 'main.tex', newStart: 9 }];
    t.notes.items = [...t.notes.items, { place: 'proposal', file: 'sections/data.tex', line: 4, options: [{}, {}] }];
    t.chat._asks = new Map([['ask-1', document.createElement('div')]]);
  })()`);
  const some = await waiting();
  console.log('waiting:', JSON.stringify(some));
  check('what waits is said in one list: a question, changes, a choice, what is new on the remote',
    some.rows.join(' | ') === [
      'The agent is asking for your leave / Answer',
      '2 changes of the agent\u2019s to accept or reject / Show',
      'A choice of 2 versions / Compare',
      '2 new commits on origin/main / Pull',
    ].join(' | '), JSON.stringify(some.rows));
  check('and counted on the button that opens the panel', some.badge === '4', some.badge);
  await cdp.eval(`window.__texai.git.status = { ...window.__texai.git.status, sync: 'pull' }`);
  const synced = await waiting();
  check('a project kept in step is not asked to pull', synced.rows.length === 3 && synced.badge === '3',
    JSON.stringify(synced.rows));
  await cdp.eval(`(() => {
    const t = window.__texai;
    t.git.status = t.__kept.status; t.notes.items = t.__kept.items; t.marks.marks = t.__kept.marks; t.chat._asks = t.__kept.asks;
  })()`);
  await waiting();

  // The files, under the contents.
  const openPanel = await cdp.eval(`document.getElementById('contents').hidden`);
  if (openPanel) await cdp.eval(`document.getElementById('contents-toggle').click()`);
  await cdp.eval(`document.getElementById('side-files').open = true`);
  await until(`document.querySelectorAll('#side-files-list button').length > 0`);
  const files = await cdp.json(`({
    names: [...document.querySelectorAll('#side-files-list button')].map((b) => b.textContent),
    root: document.querySelector('#side-files-list button.root')?.textContent,
  })`);
  check('the side panel lists the project\'s files, the document first among them',
    files.names.includes('sections/model.tex') && files.root === 'main.tex', JSON.stringify(files));
  await cdp.eval(`[...document.querySelectorAll('#side-files-list button')].find((b) => b.textContent === 'sections/model.tex').click()`);
  await until(`window.__texai.editor.file === 'sections/model.tex'`);
  check('a press opens one in the source',
    await cdp.eval(`window.__texai.editor.file === 'sections/model.tex' && !document.getElementById('editor-pane').hidden`));
  await cdp.eval(`document.getElementById('side-files').open = false`);
  if (openPanel) await cdp.eval(`document.getElementById('contents-toggle').click()`);
  await cdp.eval(`window.__texai.setLayout('chat')`);
}

// ---------------- how full the agent's context is ----------------
{
  const ring = async (used) => {
    await cdp.eval(`window.__texai.chat.context.set(${JSON.stringify(used)})`);
    return cdp.json(`(() => {
      const wrap = document.getElementById('context'), button = wrap.querySelector('.context-ring');
      return { shown: !wrap.hidden && wrap.getBoundingClientRect().width > 0, tone: button.dataset.tone, title: button.title,
        arc: wrap.querySelector('.context-used').getAttribute('stroke-dasharray') };
    })()`);
  };
  const unknown = await ring(null);
  check('no figure, no ring', !unknown.shown, JSON.stringify(unknown));
  const little = await ring({ tokens: 15000, max: 1000000, compactsAt: 967000 });
  check('a reply that said how full the context is draws the ring',
    little.shown && little.tone === 'ok' && little.title.includes('15k of 967k tokens'), JSON.stringify(little));
  const filling = await ring({ tokens: 640000, max: 1000000, compactsAt: 967000 });
  const full = await ring({ tokens: 190000, max: 200000 });
  check('it warns as it fills, against where the agent would compact by itself',
    filling.tone === 'warn' && filling.title.includes('66%') && full.tone === 'full' && full.title.includes('95%'),
    JSON.stringify([filling.title, full.title]));
  await cdp.eval(`document.querySelector('.context-ring').click()`);
  const menu = await cdp.json(`(() => {
    const m = document.querySelector('.context-menu'), r = m.getBoundingClientRect();
    return { open: !m.hidden, says: m.querySelector('.context-says').textContent,
      button: m.querySelector('.context-compact').textContent,
      onScreen: r.top >= 0 && r.bottom <= window.innerHeight && r.left >= 0 && r.right <= window.innerWidth };
  })()`);
  check('a press says the figures and offers to compact, in a box that stays on screen',
    menu.open && menu.says.includes('190k of 200k') && menu.button === 'Compact now' && menu.onScreen,
    JSON.stringify(menu));
  await cdp.eval(`document.dispatchEvent(new KeyboardEvent('keydown', { key: 'Escape' }))`);
  await ring(null);
}

const failed = results.filter((r) => !r.ok);
console.log(`\n${results.length - failed.length}/${results.length} layout checks passed`);
process.exit(failed.length ? 1 : 0);

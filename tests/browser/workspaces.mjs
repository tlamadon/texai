// `texai serve` in a browser: the page of workspaces, making one, and the
// document's own page served under /w/<id>/.
//
// The Python tests cover what the server answers. What they cannot see is
// whether the page that was written for `/` still finds everything it asks
// for when it lives two levels down — one address still written from the top
// of the site and a workspace is a blank page with an error in the console.
//
// Run with tests/browser/workspaces.sh — it starts texai and headless Chrome.

import { writeFileSync } from 'node:fs';

const PORT = Number(process.env.TEXAI_PORT || 8796);
const DEBUG_PORT = Number(process.env.CHROME_DEBUG_PORT || 9224);
// Set to a directory to keep a picture of each step.
const SHOTS = process.env.TEXAI_SHOTS || '';
const HOME = `http://127.0.0.1:${PORT}/`;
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
    this.failures = []; // requests the page made that did not come back 2xx/3xx
    this.errors = []; // exceptions and console errors
    ws.addEventListener('message', (ev) => {
      const msg = JSON.parse(ev.data);
      if (msg.method === 'Network.responseReceived') {
        const { status, url } = msg.params.response;
        if (status >= 400) this.failures.push(`${status} ${url}`);
      } else if (msg.method === 'Runtime.exceptionThrown') {
        const d = msg.params.exceptionDetails;
        this.errors.push(d.exception?.description || d.text);
      }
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
    return this.eval(`Promise.resolve(${expression}).then(v => JSON.stringify(v))`).then(JSON.parse);
  }
  async until(expression, tries = 60, pause = 250) {
    for (let i = 0; i < tries; i += 1) {
      try {
        if (await this.eval(expression)) return true;
      } catch {}
      await sleep(pause);
    }
    return false;
  }
  async goto(url) {
    await this.send('Page.navigate', { url });
    await this.until(`document.readyState === 'complete'`);
  }
  async shot(name) {
    if (!SHOTS) return;
    const { data } = await this.send('Page.captureScreenshot', { format: 'png' });
    writeFileSync(`${SHOTS}/${name}.png`, Buffer.from(data, 'base64'));
  }
}

const target = await findPageTarget();
const ws = new WebSocket(target.webSocketDebuggerUrl);
await new Promise((r) => ws.addEventListener('open', r, { once: true }));
const cdp = new CDP(ws);
await cdp.send('Runtime.enable');
await cdp.send('Page.enable');
await cdp.send('Network.enable');

/* ---------------- an empty server says how to begin ---------------- */

await cdp.goto(HOME);
await cdp.until(`!document.getElementById('home-empty').hidden`);
const empty = await cdp.json(`({
  text: document.getElementById('home-empty').textContent,
  cards: document.querySelectorAll('#workspaces .card').length,
  base: document.getElementById('home-base').textContent,
  find: document.getElementById('home-find').hidden,
  scrolls: getComputedStyle(document.body).overflowY,
})`);
console.log('empty:', empty);
check('with no workspaces the page says how to make one',
  empty.cards === 0 && empty.text.includes('No workspaces yet'), empty.text);
check('it names the directory it serves', empty.base === 'papers', empty.base);
check('the list page scrolls, unlike the page of a document', empty.scrolls !== 'hidden', empty.scrolls);
await cdp.shot('01-empty');

/* ---------------- one from Overleaf: the form, and a refusal ---------------- */

// Nothing here reaches Overleaf: what is not one of its projects is refused
// before git is run.
await cdp.eval(`document.getElementById('from-overleaf').click()`);
await cdp.eval(`(() => {
  document.getElementById('overleaf-project').value = 'https://github.com/someone/paper';
  document.getElementById('overleaf-name').value = 'paper';
  document.getElementById('overleaf-token').value = 'a-token-of-some-kind';
  document.getElementById('overleaf-form').requestSubmit();
})()`);
await cdp.until(`!document.getElementById('overleaf-problem').hidden`);
const fromOverleaf = await cdp.json(`({
  open: document.getElementById('overleaf').open,
  base: document.getElementById('overleaf-base').textContent,
  tokenAsked: document.getElementById('overleaf-token').required,
  note: document.getElementById('overleaf-token-note').textContent,
  problem: document.getElementById('overleaf-problem').textContent,
  ready: !document.getElementById('overleaf-go').disabled,
})`);
console.log('from Overleaf:', fromOverleaf);
check('a project from Overleaf is asked for with its token, the first time',
  fromOverleaf.open && fromOverleaf.tokenAsked && fromOverleaf.note.includes('Account settings')
    && fromOverleaf.base.endsWith('/papers'), JSON.stringify(fromOverleaf));
check('what is not an Overleaf project is refused in the form, which can be tried again',
  fromOverleaf.problem.includes('not an Overleaf project') && fromOverleaf.ready, fromOverleaf.problem);
await cdp.shot('01b-overleaf');
await cdp.eval(`document.getElementById('overleaf-close').click()`);
// The refusal is the one answer of this run that is meant to be a 400.
cdp.failures.length = 0;

/* ---------------- making one by walking to it ---------------- */

await cdp.eval(`document.getElementById('new-workspace').click()`);
await cdp.until(`document.querySelectorAll('#picker-list .picker-row').length > 0`);
const top = await cdp.json(`({
  open: document.getElementById('picker').open,
  dirs: [...document.querySelectorAll('#picker-list .dir')].map(b => b.textContent),
  makes: [...document.querySelectorAll('#picker-list .make')].map(b => b.textContent),
  base: document.getElementById('picker-base').textContent,
})`);
console.log('picker:', top);
check('the picker lists the directories under the server\'s own',
  top.open && ['drafts', 'empty', 'talk', 'wage-paper'].every((d) => top.dirs.includes(d)),
  JSON.stringify(top.dirs));
check('a directory with a document offers to open it',
  top.makes.includes('Open main.tex') && top.makes.includes('Open talk.tex'), JSON.stringify(top.makes));
await cdp.shot('02-picker');

/* ---------------- a directory with many documents ---------------- */

// Side by side, a few long names pushed the directory's name off its row and
// the list off the side of the dialog. They go under it, one to a line.
const measure = `(() => {
  const list = document.getElementById('picker-list');
  const box = list.getBoundingClientRect();
  const rows = [...list.querySelectorAll('.picker-row')].map((row) => ({
    dir: row.querySelector('.dir').textContent,
    dirWidth: Math.round(row.querySelector('.dir').getBoundingClientRect().width),
    docs: [...row.querySelectorAll('.make')].map((b) => b.textContent),
    more: row.querySelector('.more')?.textContent || '',
    inside: [...row.querySelectorAll('button')].every((b) => {
      const r = b.getBoundingClientRect();
      return r.left >= box.left - 1 && r.right <= box.right + 1;
    }),
    oneToALine: new Set([...row.querySelectorAll('.doc')].map((b) => Math.round(b.getBoundingClientRect().top))).size
      === row.querySelectorAll('.doc').length,
  }));
  return { rows, sideways: list.scrollWidth > list.clientWidth + 1, width: Math.round(box.width) };
})()`;
const above = await cdp.json(measure);
const crowdedAbove = above.rows.find((r) => r.dir === 'crowded');
console.log('crowded, from above:', crowdedAbove, 'sideways:', above.sideways);
check('several documents in a directory are listed under its name, one to a line',
  crowdedAbove.docs.length === 4 && crowdedAbove.oneToALine
    && crowdedAbove.docs.every((d) => d.endsWith('.texOpen')), JSON.stringify(crowdedAbove));
check('the directory keeps its name, and nothing runs off the side',
  crowdedAbove.dirWidth > above.width * 0.8 && crowdedAbove.inside && !above.sideways
    && above.rows.every((r) => r.inside), JSON.stringify({ w: crowdedAbove.dirWidth, of: above.width }));
await cdp.shot('02a-crowded-above');

await cdp.eval(`[...document.querySelectorAll('#picker-list .dir')].find(b => b.textContent === 'crowded').click()`);
await cdp.until(`[...document.querySelectorAll('#picker-crumbs button')].some(b => b.textContent === 'crowded')`);
const within = await cdp.json(measure);
console.log('crowded, inside:', JSON.stringify(within.rows.map((r) => [r.dir, r.docs.length, r.more])));
const hereRow = within.rows[0];
const moreRow = within.rows.find((r) => r.dir === 'more');
check('the directory one is in shows every document it holds',
  hereRow.dir === 'this directory: 4 documents' && hereRow.docs.length === 4 && hereRow.oneToALine,
  JSON.stringify(hereRow));
check('one below shows the first few, and the way in to the rest',
  moreRow.docs.length === 5 && moreRow.more.includes('3 more') && !within.sideways
    && within.rows.every((r) => r.inside), JSON.stringify(moreRow));
await cdp.shot('02b-crowded-inside');
await cdp.eval(`document.querySelector('#picker-list .more').click()`);
const all = await cdp.until(`document.querySelectorAll('#picker-list .picker-row.here .doc').length === 8`);
check('and going in shows them all', all);
await cdp.eval(`document.querySelector('#picker-crumbs button').click()`);
await cdp.until(`[...document.querySelectorAll('#picker-list .dir')].some(b => b.textContent === 'wage-paper')`);

// Down into a directory that only holds another.
await cdp.eval(`[...document.querySelectorAll('#picker-list .dir')].find(b => b.textContent === 'drafts').click()`);
await cdp.until(`[...document.querySelectorAll('#picker-crumbs button')].some(b => b.textContent === 'drafts')`);
const inside = await cdp.json(`({
  crumbs: [...document.querySelectorAll('#picker-crumbs button')].map(b => b.textContent),
  dirs: [...document.querySelectorAll('#picker-list .dir')].map(b => b.textContent),
  makes: [...document.querySelectorAll('#picker-list .make')].map(b => b.textContent),
})`);
console.log('inside drafts:', inside);
check('walking into a directory shows where one is and what is in it',
  inside.crumbs.join('/') === 'papers/drafts' && inside.dirs.includes('note')
    && inside.makes.includes('Open note.tex'), JSON.stringify(inside));

// Back to the top by the crumbs, and make the paper.
await cdp.eval(`document.querySelector('#picker-crumbs button').click()`);
await cdp.until(`[...document.querySelectorAll('#picker-list .dir')].some(b => b.textContent === 'wage-paper')`);
await cdp.eval(`[...document.querySelectorAll('#picker-list .picker-row')]
  .find(r => r.querySelector('.dir').textContent === 'wage-paper').querySelector('.make').click()`);
const landed = await cdp.until(`location.pathname === '/w/wage-paper/'`);
check('making a workspace goes straight to it', landed, await cdp.eval('location.pathname'));

/* ---------------- the document's page, two levels down ---------------- */

cdp.failures.length = 0;
cdp.errors.length = 0;
const rendered = await cdp.until(`document.querySelectorAll('#viewer canvas').length > 0`, 240, 500);
check('the PDF is drawn in the workspace', rendered);
await sleep(1500);
const inWorkspace = await cdp.json(`(async () => {
  const home = document.getElementById('home-link');
  const info = await (await fetch('api/info')).json();
  return {
    title: document.title,
    homeShown: !home.hidden && home.getBoundingClientRect().width > 0,
    homeHref: home.getAttribute('href'),
    homeResolves: new URL(home.href).pathname,
    workspace: info.workspace,
    root: info.root,
    pdfName: document.getElementById('pdf-name').textContent,
    stylesheets: [...document.styleSheets].map(s => new URL(s.href).pathname),
    files: (await (await fetch('api/source/files')).json()).files?.length ?? -1,
  };
})()`);
console.log('workspace:', inWorkspace);
check('it is named for the workspace, and knows the way home',
  inWorkspace.title === 'wage-paper — texai' && inWorkspace.homeShown
    && inWorkspace.homeResolves === '/', JSON.stringify(inWorkspace));
check('its styles and scripts come from under its own address',
  inWorkspace.stylesheets.length >= 3
    && inWorkspace.stylesheets.every((p) => p.startsWith('/w/wage-paper/static/')),
  JSON.stringify(inWorkspace.stylesheets));
check('its API answers for its own project',
  inWorkspace.root.endsWith('/papers/wage-paper') && inWorkspace.files > 0, inWorkspace.root);
check('nothing the page asked for was missing',
  cdp.failures.filter((f) => !f.includes('/api/selection')).length === 0, cdp.failures.join(' | '));
check('and nothing threw', cdp.errors.length === 0, cdp.errors.join(' | '));

const icons = await cdp.json(`(async () => {
  const at = (rel) => new URL(document.querySelector('link[rel="' + rel + '"]').href).pathname;
  return {
    icon: at('icon'),
    drawn: (await fetch(document.querySelector('link[rel="icon"]').href)).ok,
    manifest: at('manifest'),
    touch: at('apple-touch-icon'),
    name: (await (await fetch(document.querySelector('link[rel="manifest"]').href)).json()).name,
  };
})()`);
console.log('icons:', icons);
check('the tab wears the icon', icons.icon === '/w/wage-paper/static/favicon.svg' && icons.drawn,
  JSON.stringify(icons));
check('kept on a home screen from a workspace, the application is the whole server',
  icons.manifest === '/manifest.webmanifest' && icons.touch === '/static/apple-touch-icon.png'
    && icons.name === 'texai', JSON.stringify(icons));
await cdp.shot('03-workspace');

// The event stream is the one address not fetched through the helpers.
const stream = await cdp.json(`new Promise((resolve) => {
  const source = new EventSource('api/events?since=0');
  const done = (ok) => { source.close(); resolve({ ok, url: new URL(source.url).pathname }); };
  source.onopen = () => done(true);
  source.onerror = () => done(false);
  setTimeout(() => done(false), 5000);
})`);
check('the event stream connects under the workspace', stream.ok && stream.url === '/w/wage-paper/api/events',
  JSON.stringify(stream));

/* ---------------- a phone: the way home stays in the bar ---------------- */

await cdp.send('Emulation.setDeviceMetricsOverride', {
  width: 390, height: 780, deviceScaleFactor: 2, mobile: true,
});
// Loaded at that width, as a phone loads it: the panel starts put away.
await cdp.goto(`${HOME}w/wage-paper/`);
await cdp.until(`document.querySelectorAll('#viewer canvas').length > 0`, 120, 500);
await cdp.until(`!document.getElementById('home-link').hidden`);
await sleep(800);
const phone = await cdp.json(`(() => {
  // The way home is the window's, not the page's: on the window's bar.
  const bar = document.querySelector('.app-bar').getBoundingClientRect();
  const kids = [...document.querySelector('.app-bar').children, ...document.querySelector('.toolbar').children]
    .filter(k => k.getBoundingClientRect().width > 0 && !k.classList.contains('spacer'));
  const link = document.getElementById('home-link');
  const home = link.getBoundingClientRect();
  const under = document.elementFromPoint(home.left + home.width / 2, home.top + home.height / 2);
  return {
    // There to be pressed: nothing lies over it.
    homeVisible: home.width > 0 && link.contains(under),
    homeInBar: home.left >= bar.left && home.right <= bar.right,
    overflow: kids.filter(k => k.getBoundingClientRect().right > bar.right + 1).map(k => k.id || k.className),
    sideways: document.documentElement.scrollWidth > document.documentElement.clientWidth,
  };
})()`);
console.log('phone:', phone);
check('on a phone the way home is in the bar', phone.homeVisible && phone.homeInBar, JSON.stringify(phone));
check('and it pushes nothing out of it', phone.overflow.length === 0 && !phone.sideways,
  JSON.stringify(phone.overflow));
await cdp.shot('04-workspace-phone');

/* ---------------- home again: a card, and what can be done to it ---------------- */

await cdp.goto(HOME);
await cdp.until(`document.querySelectorAll('#workspaces .card').length === 1`);
await cdp.shot('05-home-phone');
const phoneHome = await cdp.json(`({
  sideways: document.documentElement.scrollWidth > document.documentElement.clientWidth,
  card: Math.round(document.querySelector('.card').getBoundingClientRect().width),
  window: window.innerWidth,
})`);
check('the list fits a phone', !phoneHome.sideways && phoneHome.card <= phoneHome.window, JSON.stringify(phoneHome));
await cdp.send('Emulation.clearDeviceMetricsOverride');
await sleep(400);

const one = await cdp.json(`(() => {
  const card = document.querySelector('#workspaces .card');
  return {
    name: card.querySelector('.card-name span').textContent,
    where: card.querySelector('.card-where').textContent,
    when: card.querySelector('.card-when').textContent,
    href: card.querySelector('.card-open').getAttribute('href'),
    sign: !!card.querySelector('.card-sign'),
    actions: [...card.querySelectorAll('.card-actions button')].map(b => b.textContent),
  };
})()`);
console.log('card:', one);
check('the workspace is a card: its name, its document, when it was used',
  one.name === 'wage-paper' && one.where === 'wage-paper/main.tex' && one.when === 'just now'
    && one.href === 'w/wage-paper/', JSON.stringify(one));
check('an open workspace is marked as open', one.sign);
check('a card can be renamed, put away or forgotten',
  one.actions.join(',') === 'Rename,Put away,Forget', one.actions.join(','));

// Rename, where the name is.
await cdp.eval(`document.querySelector('[data-action="rename"]').click()`);
await cdp.until(`!!document.querySelector('.card-rename input')`);
const focused = await cdp.eval(`document.activeElement === document.querySelector('.card-rename input')`);
check('renaming puts the caret in the name', focused);
await cdp.eval(`(() => {
  const input = document.querySelector('.card-rename input');
  input.value = 'Wage dispersion';
  input.form.requestSubmit();
})()`);
await cdp.until(`document.querySelector('.card-name span')?.textContent === 'Wage dispersion'`);
const renamed = await cdp.json(`({
  name: document.querySelector('.card-name span')?.textContent,
  href: document.querySelector('.card-open')?.getAttribute('href'),
})`);
check('a new name shows at once, and the address stays what it was',
  renamed.name === 'Wage dispersion' && renamed.href === 'w/wage-paper/', JSON.stringify(renamed));

// A second one, from a directory two levels down, by the API the page uses.
await cdp.eval(`fetch('api/workspaces', { method: 'POST', headers: { 'Content-Type': 'application/json' },
  body: JSON.stringify({ path: 'talk' }) }).then(r => r.json())`);
await cdp.goto(HOME);
await cdp.until(`document.querySelectorAll('#workspaces .card').length === 2`);
await cdp.shot('06-home');

// Put one away: off the page, stopped, and still there to bring back.
await cdp.eval(`[...document.querySelectorAll('#workspaces .card')]
  .find(c => c.dataset.id === 'wage-paper').querySelector('[data-action="put-away"]').click()`);
await cdp.until(`document.querySelectorAll('#workspaces-away .card').length === 1`);
const away = await cdp.json(`(async () => ({
  shown: [...document.querySelectorAll('#workspaces .card')].map(c => c.dataset.id),
  away: [...document.querySelectorAll('#workspaces-away .card')].map(c => c.dataset.id),
  section: !document.getElementById('put-away').hidden,
  button: document.querySelector('#workspaces-away [data-action="put-away"]').textContent,
  open: (await (await fetch('api/workspaces')).json()).workspaces.find(w => w.id === 'wage-paper').open,
}))()`);
console.log('put away:', away);
check('a workspace put away leaves the page for a section of its own',
  away.shown.join() === 'talk' && away.away.join() === 'wage-paper' && away.section
    && away.button === 'Bring back', JSON.stringify(away));
check('and is stopped on the server', away.open === false);

// Forget asks first, and deletes no file.
await cdp.eval(`window.confirm = () => true`);
await cdp.eval(`document.querySelector('#workspaces [data-action="forget"]').click()`);
await cdp.until(`document.querySelectorAll('#workspaces .card').length === 0`);
const forgotten = await cdp.json(`(async () => ({
  left: (await (await fetch('api/workspaces')).json()).workspaces.map(w => w.id),
  // The directory is still there to make a workspace of again.
  stillThere: (await (await fetch('api/browse')).json()).dirs.find(d => d.name === 'talk'),
}))()`);
console.log('forgotten:', forgotten);
check('a forgotten workspace leaves the list and keeps its files',
  forgotten.left.join() === 'wage-paper' && forgotten.stillThere.documents.includes('talk.tex')
    && forgotten.stillThere.workspace === null, JSON.stringify(forgotten));

const failed = results.filter((r) => !r.ok);
console.log(`\n${results.length - failed.length}/${results.length} workspace checks passed`);
process.exit(failed.length ? 1 : 0);

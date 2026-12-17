// The page of workspaces (`texai serve`): where one starts, and comes back to.
//
// Each workspace is one document with its own conversation, listed as a card,
// the one worked in latest first. A card is a link to `w/<id>/`, so it opens
// in another tab the way any link does; under it are the three things that
// can be done to a workspace without opening it. Nothing here deletes a file:
// putting one away takes it off the page, and forgetting one takes it out of
// the list, with the project left exactly as it is.
//
// A new one is made by walking to a directory under the server's own and
// pressing the document found there. The server holds everything to that
// directory; this page only shows what it is told is in it.

import { getJSON, postJSON, sendJSON } from './api.js';
import { showToast } from './toast.js';
import { watchForUpdate } from './update.js';

const POLL_MS = 4000;
// Fewer than this and the eye finds one faster than typing does.
const FIND_FROM = 6;

const els = {
  base: document.getElementById('home-base'),
  version: document.getElementById('home-version'),
  signout: document.getElementById('signout'),
  create: document.getElementById('new-workspace'),
  find: document.getElementById('home-find'),
  empty: document.getElementById('home-empty'),
  list: document.getElementById('workspaces'),
  away: document.getElementById('put-away'),
  awayCount: document.getElementById('put-away-count'),
  awayList: document.getElementById('workspaces-away'),
  picker: document.getElementById('picker'),
  pickerBase: document.getElementById('picker-base'),
  crumbs: document.getElementById('picker-crumbs'),
  problem: document.getElementById('picker-problem'),
  rows: document.getElementById('picker-list'),
};

let state = { base: '', baseName: '', overleafToken: false, workspaces: [] };
// The card whose name is being typed over: left alone by the next refresh.
let renaming = null;
let loaded = false;
let lastDrawn = '';

const address = (id) => `w/${encodeURIComponent(id)}/`;

function el(tag, attrs = {}, ...children) {
  const node = document.createElement(tag);
  for (const [key, value] of Object.entries(attrs)) {
    if (value === false || value === null || value === undefined) continue;
    if (key === 'class') node.className = value;
    else if (key.startsWith('on')) node.addEventListener(key.slice(2), value);
    else if (value === true) node.setAttribute(key, '');
    else node.setAttribute(key, value);
  }
  node.append(...children.filter((child) => child !== null && child !== undefined));
  return node;
}

export function ago(ms, now = Date.now()) {
  if (!ms) return '';
  const minutes = Math.floor((now - ms) / 60000);
  if (minutes < 1) return 'just now';
  if (minutes < 60) return `${minutes} min ago`;
  const hours = Math.floor(minutes / 60);
  if (hours < 24) return `${hours} h ago`;
  const days = Math.floor(hours / 24);
  if (days < 30) return days === 1 ? 'yesterday' : `${days} days ago`;
  return new Date(ms).toLocaleDateString(undefined, { year: 'numeric', month: 'short', day: 'numeric' });
}

// Where a workspace is, as one line: its directory under the server's, and
// its document.
function whereOf(workspace) {
  const where = workspace.path ? `${workspace.path}/${workspace.document}` : workspace.document;
  return workspace.missing ? `${where} is not there any more` : where;
}

function matches(workspace, query) {
  const words = query.toLowerCase().split(/\s+/).filter(Boolean);
  const text = `${workspace.name} ${workspace.path} ${workspace.document}`.toLowerCase();
  return words.every((word) => text.includes(word));
}

/* ---------------- the cards ---------------- */

function card(workspace) {
  if (renaming === workspace.id) return renameCard(workspace);

  const sign = workspace.busy
    ? el('span', { class: 'card-sign working', title: 'The agent is working here', role: 'img',
        'aria-label': 'the agent is working here' })
    : workspace.open
      ? el('span', { class: 'card-sign', title: 'Open on the server', role: 'img',
          'aria-label': 'open on the server' })
      : null;

  const actions = el('div', { class: 'card-actions' },
    el('button', { type: 'button', 'data-action': 'rename',
      onclick: () => { renaming = workspace.id; render(); } }, 'Rename'),
    el('button', { type: 'button', 'data-action': 'put-away',
      title: workspace.putAway
        ? 'Back onto the page'
        : 'Off the page, and stopped. Nothing is deleted.',
      onclick: () => putAway(workspace, !workspace.putAway) },
      workspace.putAway ? 'Bring back' : 'Put away'),
    el('button', { type: 'button', class: 'danger', 'data-action': 'forget',
      title: 'Out of the list for good. The files stay where they are.',
      onclick: () => forget(workspace) }, 'Forget'));

  return el('li', { class: `card${workspace.missing ? ' missing' : ''}`, 'data-id': workspace.id },
    el('a', { class: 'card-open', href: address(workspace.id) },
      el('div', { class: 'card-name' }, el('span', {}, workspace.name), sign),
      el('div', { class: 'card-where', title: whereOf(workspace) }, whereOf(workspace)),
      el('div', { class: 'card-when' }, ago(workspace.usedAt))),
    actions);
}

function renameCard(workspace) {
  const input = el('input', { type: 'text', value: workspace.name, maxlength: '80',
    'aria-label': `New name for ${workspace.name}` });
  const done = () => { renaming = null; render(); };
  const form = el('form', { class: 'card-rename',
    onsubmit: async (event) => {
      event.preventDefault();
      const name = input.value.trim();
      if (!name || name === workspace.name) return done();
      try {
        await sendJSON('PATCH', `api/workspaces/${encodeURIComponent(workspace.id)}`, { name });
        renaming = null;
        lastDrawn = '';
        await refresh();
      } catch (err) {
        showToast(err.message, { type: 'error' });
      }
    } },
    input,
    el('button', { type: 'submit', class: 'primary' }, 'Save'));
  input.addEventListener('keydown', (event) => {
    if (event.key === 'Escape') { event.preventDefault(); done(); }
  });
  // Put on the page first: there is nothing to focus before that.
  queueMicrotask(() => { input.focus(); input.select(); });
  return el('li', { class: 'card', 'data-id': workspace.id }, form);
}

function render() {
  const query = els.find.value.trim();
  const shown = state.workspaces.filter((w) => !query || matches(w, query));
  const open = shown.filter((w) => !w.putAway);
  const away = shown.filter((w) => w.putAway);

  els.find.hidden = state.workspaces.length < FIND_FROM && !query;
  els.list.replaceChildren(...open.map(card));
  els.awayList.replaceChildren(...away.map(card));
  els.away.hidden = away.length === 0;
  els.awayCount.textContent = away.length ? `(${away.length})` : '';
  // Looked for: what was put away is among what can be found.
  if (query && away.length) els.away.open = true;

  if (!loaded) {
    els.empty.hidden = true;
  } else if (!state.workspaces.length) {
    els.empty.textContent = `No workspaces yet. Make one of a LaTeX document under ${state.base}.`;
    els.empty.hidden = false;
  } else if (!shown.length) {
    els.empty.textContent = `Nothing called “${query}”.`;
    els.empty.hidden = false;
  } else {
    els.empty.hidden = true;
  }
}

async function refresh() {
  try {
    state = await getJSON('api/workspaces');
  } catch (err) {
    // Signed out, or the token changed: the page to give it on.
    if (err.status === 401) window.location.reload();
    return;
  }
  loaded = true;
  els.base.textContent = state.baseName;
  els.base.title = `Workspaces are made of what is under ${state.base}`;
  els.version.textContent = state.version;
  els.signout.hidden = !state.signedIn;
  // Drawn again only when there is something new to draw: a card rebuilt
  // under the pointer loses the focus, and the press that was about to land.
  // And never while a name is being typed.
  const drawn = JSON.stringify([state.workspaces, Math.floor(Date.now() / 60000)]);
  if (renaming === null && drawn !== lastDrawn) {
    lastDrawn = drawn;
    render();
  }
}

async function putAway(workspace, away) {
  try {
    await sendJSON('PATCH', `api/workspaces/${encodeURIComponent(workspace.id)}`, { putAway: away });
    await refresh();
  } catch (err) {
    showToast(err.message, { type: 'error' });
  }
}

async function forget(workspace) {
  const sure = window.confirm(
    `Forget “${workspace.name}”?\n\nIt leaves this list. Its files, and the conversations ` +
      'kept with them, stay exactly where they are.'
  );
  if (!sure) return;
  try {
    await sendJSON('DELETE', `api/workspaces/${encodeURIComponent(workspace.id)}`);
    await refresh();
  } catch (err) {
    showToast(err.message, { type: 'error' });
  }
}

/* ---------------- making one ---------------- */

function problem(message) {
  els.problem.textContent = message || '';
  els.problem.hidden = !message;
}

async function make(path, document_) {
  problem('');
  try {
    const { workspace } = await postJSON('api/workspaces', { path, document: document_ || null });
    window.location.href = address(workspace.id);
  } catch (err) {
    if (err.code === 'exists' && err.detail.workspace) {
      // It is one already: going there is what was wanted.
      window.location.href = address(err.detail.workspace);
      return;
    }
    problem(err.message);
  }
}

// What can be made of a directory: a button for its document, or word that it
// is a workspace already. A directory with several documents lists them under
// its name, one to a line: side by side, a handful of long names pushed the
// directory's own name off the row and the list off the side of the dialog.
const DOCUMENTS_SHOWN = 5;

function makeButton(dir, name, several) {
  return el('button', { type: 'button', class: several ? 'make doc' : 'make primary',
    'data-document': name,
    title: `Make a workspace of ${dir.path ? `${dir.path}/` : ''}${name}`,
    onclick: () => make(dir.path, several ? name : null) },
    several ? el('span', { class: 'doc-name' }, name) : `Open ${name}`,
    several ? el('span', { class: 'doc-open', 'aria-hidden': 'true' }, 'Open') : null);
}

// `all`: every document, for the directory one is in; under a directory seen
// from above, the first few and the way in to the rest.
function offers(dir, { all = false } = {}) {
  if (dir.workspace) {
    return [el('span', { class: 'already' }, 'a workspace: ',
      el('a', { href: address(dir.workspace) }, 'open it'))];
  }
  const names = dir.documents;
  if (names.length <= 1) return names.map((name) => makeButton(dir, name, false));
  const shown = all ? names : names.slice(0, DOCUMENTS_SHOWN);
  const rest = names.length - shown.length;
  return [el('div', { class: 'picker-docs' },
    ...shown.map((name) => makeButton(dir, name, true)),
    rest > 0
      ? el('button', { type: 'button', class: 'more', onclick: () => browse(dir.path) },
          `…and ${rest} more: look in ${dir.name}`)
      : null)];
}

// A row of the picker: the directory, and what it offers.
function pickerRow(dir, lead, { here = false } = {}) {
  const several = !dir.workspace && dir.documents.length > 1;
  return el('li', { class: `picker-row${here ? ' here' : ''}${several ? ' several' : ''}` },
    lead, ...offers(dir, { all: here }));
}

function crumbs(listing) {
  const parts = listing.path ? listing.path.split('/') : [];
  const nodes = [el('button', { type: 'button', disabled: parts.length === 0,
    onclick: () => browse('') }, state.baseName || 'top')];
  parts.forEach((part, index) => {
    const target = parts.slice(0, index + 1).join('/');
    nodes.push(el('span', { class: 'sep', 'aria-hidden': 'true' }, '/'));
    nodes.push(el('button', { type: 'button', disabled: index === parts.length - 1,
      onclick: () => browse(target) }, part));
  });
  els.crumbs.replaceChildren(...nodes);
}

async function browse(path) {
  problem('');
  let listing;
  try {
    listing = await getJSON(`api/browse?path=${encodeURIComponent(path)}`);
  } catch (err) {
    problem(err.message);
    return;
  }
  crumbs(listing);
  els.pickerBase.textContent = listing.base;

  const rows = [];
  if (listing.workspace || listing.documents.length) {
    rows.push(pickerRow(listing,
      el('button', { type: 'button', class: 'dir', disabled: true },
        listing.documents.length > 1 && !listing.workspace
          ? `this directory: ${listing.documents.length} documents`
          : 'this directory'),
      { here: true }));
  }
  for (const dir of listing.dirs) {
    rows.push(pickerRow(dir,
      el('button', { type: 'button', class: 'dir', title: `Look in ${dir.path}`,
        onclick: () => browse(dir.path) }, dir.name)));
  }
  if (listing.more) {
    rows.push(el('li', { class: 'picker-note' }, `…and ${listing.more} more not shown.`));
  }
  if (!rows.length) {
    rows.push(el('li', { class: 'picker-note' }, 'Nothing in here: no directory, and no document.'));
  }
  els.rows.replaceChildren(...rows);
  els.rows.scrollTop = 0;
}

// Inside the Mac application a document is picked with the Mac's own open
// dialog, and the application hands the path back (window.texaiPicked). In a
// browser there is no such thing, and the directories are walked here.
const native = window.webkit?.messageHandlers;

els.create.addEventListener('click', () => {
  if (native?.texaiPick) {
    native.texaiPick.postMessage({ base: state?.base || '' });
    return;
  }
  els.picker.showModal();
  browse('');
});

window.texaiPicked = async (path) => {
  try {
    const { workspace } = await postJSON('api/workspaces', { path, document: null });
    window.location.href = address(workspace.id);
  } catch (err) {
    if (err.code === 'exists' && err.detail.workspace) {
      window.location.href = address(err.detail.workspace);
    } else if (err.code === 'outside' && native?.texaiWiden) {
      // Not under the folder texai was set to: the application can widen it.
      native.texaiWiden.postMessage({ path });
    } else {
      showToast(err.message, { type: 'error' });
    }
  }
};

/* ---------------- one from Overleaf ---------------- */

// A project on Overleaf is cloned over git into a folder under the server's
// directory, and that folder made a workspace. Overleaf asks git for a token
// (made in its account settings); the server keeps it, so it is typed once.
const overleaf = {
  dialog: document.getElementById('overleaf'),
  form: document.getElementById('overleaf-form'),
  close: document.getElementById('overleaf-close'),
  base: document.getElementById('overleaf-base'),
  project: document.getElementById('overleaf-project'),
  name: document.getElementById('overleaf-name'),
  token: document.getElementById('overleaf-token'),
  tokenNote: document.getElementById('overleaf-token-note'),
  problem: document.getElementById('overleaf-problem'),
  busy: document.getElementById('overleaf-busy'),
  go: document.getElementById('overleaf-go'),
};
let cloning = false;

function overleafProblem(message) {
  overleaf.problem.textContent = message || '';
  overleaf.problem.hidden = !message;
}

function overleafTokenNote() {
  const settings = el('a', { href: 'https://www.overleaf.com/user/settings', target: '_blank',
    rel: 'noopener' }, 'Account settings');
  if (state.overleafToken) {
    overleaf.token.required = false;
    overleaf.token.placeholder = 'Kept on this server: leave empty to use it';
    overleaf.tokenNote.replaceChildren('Paste a new one only if Overleaf refuses the one kept.');
  } else {
    overleaf.token.required = true;
    overleaf.token.placeholder = '';
    overleaf.tokenNote.replaceChildren('Make one in Overleaf under ', settings,
      ', Git integration. It is kept on this server, so it is asked for once. Git access is ' +
      'part of Overleaf\u2019s paid plans: the project\u2019s owner needs one.');
  }
}

document.getElementById('from-overleaf').addEventListener('click', () => {
  overleafProblem('');
  overleaf.base.textContent = state.base;
  overleafTokenNote();
  overleaf.dialog.showModal();
  overleaf.project.focus();
});

overleaf.close.addEventListener('click', () => { if (!cloning) overleaf.dialog.close(); });
overleaf.dialog.addEventListener('click', (event) => {
  if (event.target === overleaf.dialog && !cloning) overleaf.dialog.close();
});
// Escape, while a clone is on its way: it would go on without a word of how it ended.
overleaf.dialog.addEventListener('cancel', (event) => { if (cloning) event.preventDefault(); });

overleaf.form.addEventListener('submit', async (event) => {
  event.preventDefault();
  if (cloning) return;
  cloning = true;
  overleafProblem('');
  overleaf.go.disabled = true;
  overleaf.busy.hidden = false;
  try {
    const { workspace } = await postJSON('api/workspaces/overleaf', {
      project: overleaf.project.value.trim(),
      name: overleaf.name.value.trim(),
      token: overleaf.token.value.trim(),
    });
    window.location.href = address(workspace.id);
    return;
  } catch (err) {
    cloning = false;
    if (err.code === 'several_documents' && err.detail.path) {
      // Cloned, and holding more than one document: which, where a
      // directory is picked.
      overleaf.dialog.close();
      els.picker.showModal();
      await browse(err.detail.path);
      problem('The project is cloned. It holds several documents: which one is the workspace?');
    } else {
      overleafProblem(err.message);
      // The token went through, and is kept, whenever the refusal is not about it.
      if (!['token_needed', 'overleaf_refused', 'bad_token'].includes(err.code)) refresh();
      if (err.code === 'overleaf_refused' || err.code === 'token_needed') {
        overleaf.token.required = true;
        overleaf.token.focus();
      }
    }
  } finally {
    overleaf.go.disabled = false;
    overleaf.busy.hidden = true;
  }
});

/* ---------------- a link to a document ---------------- */

// `open?path=…&document=…&name=…` is this page, asked to make a workspace of a
// document: what an agent hands over when it has written something to look at.
// Following a link is not yet meaning to, and the directory may be a workspace
// already, so it is asked about here first: make it, open the one there, or
// put this one in its place.
const link = {
  dialog: document.getElementById('link'),
  what: document.getElementById('link-what'),
  note: document.getElementById('link-note'),
  docs: document.getElementById('link-docs'),
  problem: document.getElementById('link-problem'),
  foot: document.getElementById('link-foot'),
};

function linkProblem(message) {
  link.problem.textContent = message || '';
  link.problem.hidden = !message;
}

function linkShow({ what = [], note = null, docs = null, buttons = [] }) {
  link.what.replaceChildren(...what.flatMap(([term, value]) =>
    value ? [el('dt', {}, term), el('dd', {}, value)] : []));
  link.what.hidden = !link.what.children.length;
  link.note.replaceChildren(...(note || []));
  link.note.hidden = !note;
  link.docs.replaceChildren(...(docs || []));
  link.docs.hidden = !docs;
  link.foot.replaceChildren(
    el('button', { type: 'submit', value: 'cancel' }, buttons.length ? 'Cancel' : 'Close'),
    ...buttons);
}

async function linkMake(asked, replace) {
  linkProblem('');
  try {
    const { workspace } = await postJSON('api/workspaces', {
      path: asked.path, document: asked.document || null, name: asked.name || null, replace,
    });
    window.location.replace(address(workspace.id));
  } catch (err) {
    if (err.code === 'exists' || err.code === 'several_documents') askLink(asked);
    else linkProblem(err.message);
  }
}

// Leaves no way back to the link: Back from the workspace is the list.
const linkOpen = (id) => window.location.replace(address(id));

async function askLink(asked) {
  linkProblem('');
  if (!link.dialog.open) link.dialog.showModal();
  if (!asked.path) {
    linkShow({});
    linkProblem('This link names no document: it needs a path.');
    return;
  }
  let found;
  try {
    const query = new URLSearchParams(Object.entries(asked).filter(([, value]) => value));
    found = await getJSON(`api/open?${query}`);
  } catch (err) {
    if (err.code === 'several_documents') {
      // Which of them, and then the same question again.
      const held = err.detail.workspace;
      linkShow({
        what: [['Directory', err.detail.path || asked.path], ['Name', asked.name]],
        note: ['It holds several documents. Which one is the workspace?',
          held ? ' Or ' : null,
          held ? el('a', { href: address(held) }, 'open the workspace it already is') : null,
          held ? '.' : null],
        docs: err.detail.documents.map((name) => el('li', {},
          el('button', { type: 'button', class: 'make doc', 'data-document': name,
            onclick: () => askLink({ ...asked, document: name }) },
            el('span', { class: 'doc-name' }, name)))),
      });
      return;
    }
    linkShow({ what: [['Path', asked.path], ['Document', asked.document], ['Name', asked.name]] });
    linkProblem(err.message);
    return;
  }

  const there = found.existing;
  const what = [
    ['Document', found.path ? `${found.path}/${found.document}` : found.document],
    // A link that gives no name asks for none: the one it has is kept.
    ['Name', there && !found.differs.name ? there.name : found.name],
  ];
  if (!there) {
    linkShow({
      what,
      note: ['Not a workspace yet. Making one changes nothing in the files.'],
      buttons: [el('button', { type: 'button', class: 'primary', 'data-action': 'make',
        onclick: () => linkMake(asked, false) }, 'Make the workspace')],
    });
  } else if (!found.differs.document && !found.differs.name) {
    linkShow({
      what,
      note: ['Already the workspace ', el('strong', {}, there.name), '.'],
      buttons: [el('button', { type: 'button', class: 'primary', 'data-action': 'open',
        onclick: () => linkOpen(there.id) }, 'Open it')],
    });
  } else {
    linkShow({
      what,
      note: ['Its directory is already the workspace ', el('strong', {}, there.name),
        found.differs.document ? ', of ' : '',
        found.differs.document ? el('strong', {}, there.document) : null,
        '. One directory is one workspace: open that one as it is, or replace it with ' +
        'what this link asks for. Replacing keeps its address, deletes no file, and ' +
        'leaves the conversations where they are.'],
      buttons: [
        el('button', { type: 'button', 'data-action': 'replace',
          onclick: () => linkMake(asked, true) }, 'Replace it'),
        el('button', { type: 'button', class: 'primary', 'data-action': 'open',
          onclick: () => linkOpen(there.id) }, `Open “${there.name}”`),
      ],
    });
  }
  link.foot.querySelector('.primary')?.focus();
}

// Closed without an answer: off the link's address, so a reload of the list
// does not ask again.
link.dialog.addEventListener('close', () => window.history.replaceState(null, '', './'));
link.dialog.addEventListener('click', (event) => {
  if (event.target === link.dialog) link.dialog.close();
});

if (/\/open\/?$/.test(window.location.pathname)) {
  const asked = new URLSearchParams(window.location.search);
  askLink({
    path: (asked.get('path') || '').trim(),
    document: (asked.get('document') || '').trim(),
    name: (asked.get('name') || '').trim(),
  });
}

// texai's own documents, to try it on: copied under the server's directory
// the first time, and the same copy opened after.
for (const button of document.querySelectorAll('[data-example]')) {
  button.addEventListener('click', async () => {
    button.disabled = true;
    try {
      const { workspace } = await postJSON('api/workspaces/example', {
        name: button.dataset.example,
      });
      window.location.href = address(workspace.id);
    } catch (err) {
      button.disabled = false;
      showToast(err.message, { type: 'error' });
    }
  });
}
// A press on the backdrop is a press on the dialog itself, outside its form.
els.picker.addEventListener('click', (event) => {
  if (event.target === els.picker) els.picker.close();
});

els.find.addEventListener('input', render);
els.find.addEventListener('keydown', (event) => {
  if (event.key === 'Enter') {
    const first = els.list.querySelector('.card-open') || els.awayList.querySelector('.card-open');
    if (first) window.location.href = first.href;
  } else if (event.key === 'Escape' && els.find.value) {
    event.preventDefault();
    els.find.value = '';
    render();
  }
});

refresh();
setInterval(() => {
  if (document.visibilityState === 'visible' && !els.picker.open && !overleaf.dialog.open
    && !link.dialog.open) refresh();
}, POLL_MS);
document.addEventListener('visibilitychange', () => {
  if (document.visibilityState === 'visible') refresh();
});

// A newer texai: a button beside the version.
watchForUpdate(document.getElementById('update-pill'));

// Two things of a project that are set in Settings, and not of the agent:
// which of its documents the workspace is of, and the folders outside it
// that it draws on.
//
// A context folder is a directory elsewhere on the machine, a library of
// papers or the code behind the results, that the agent may search and read
// and a source may name (`~name/path`). Nothing in one is written to. The
// server keeps them, per project; this lists them, adds one by its path and
// takes one away.
//
// The document is the workspace's to change, so that is asked of the server
// of workspaces, one level up, and only there is one (`texai serve`).

import { getJSON, postJSON, sendJSON } from './api.js';
import { showToast } from './toast.js';

const el = (tag, attrs = {}, ...children) => {
  const node = document.createElement(tag);
  for (const [key, value] of Object.entries(attrs)) {
    if (value === false || value === null || value === undefined) continue;
    if (key === 'class') node.className = value;
    else if (key.startsWith('on')) node.addEventListener(key.slice(2), value);
    else node.setAttribute(key, value === true ? '' : value);
  }
  node.append(...children.filter((child) => child !== null && child !== undefined));
  return node;
};

export class ProjectSettings {
  constructor() {
    this.els = {
      list: document.getElementById('context-list'),
      form: document.getElementById('context-form'),
      path: document.getElementById('context-path'),
      note: document.getElementById('context-note'),
      documentRow: document.getElementById('settings-document-row'),
      document: document.getElementById('settings-document'),
    };
    this.workspace = null;
    this.els.form.addEventListener('submit', (event) => {
      event.preventDefault();
      this.add();
    });
    this.els.document.addEventListener('change', () => this.retarget());
  }

  /** What /api/info says: the workspace this is, if it is one. */
  async set(info) {
    this.workspace = info.workspace || null;
    this.refresh();
    if (!this.workspace) return;
    try {
      const { current, documents } = await getJSON(this._workspaceUrl('/documents'));
      const select = this.els.document;
      const listed = documents.includes(current) ? documents : [current, ...documents];
      select.replaceChildren(...listed.map((name) => el('option', { value: name }, name)));
      select.value = current;
      this.current = current;
      // With one document there is nothing to choose between.
      this.els.documentRow.hidden = listed.length < 2;
    } catch {
      this.els.documentRow.hidden = true;
    }
  }

  _workspaceUrl(rest = '') {
    const { home, id } = this.workspace;
    return `${home}api/workspaces/${encodeURIComponent(id)}${rest}`;
  }

  async retarget() {
    const select = this.els.document;
    const wanted = select.value;
    if (wanted === this.current) return;
    select.disabled = true;
    try {
      await sendJSON('PATCH', this._workspaceUrl(), { document: wanted });
      // The workspace was stopped, and starts on the other document as the
      // page is asked for again.
      window.location.reload();
    } catch (err) {
      select.value = this.current;
      select.disabled = false;
      showToast(err.message || String(err), { type: 'error' });
    }
  }

  async refresh() {
    try {
      this.render(await getJSON('api/context'));
    } catch {
      /* an older server: nothing to list */
    }
  }

  render({ folders, limit }) {
    const { list, note, path } = this.els;
    list.replaceChildren(...folders.map((folder) =>
      el('li', { class: `context-folder${folder.missing ? ' missing' : ''}`, 'data-name': folder.name },
        el('span', { class: 'context-name' }, `~${folder.name}`),
        el('span', { class: 'context-path', title: folder.path },
          folder.missing ? `${folder.path} is not there any more` : folder.path),
        el('button', { type: 'button', class: 'ghost', title: 'Take it away from this project. The folder is not touched.',
          onclick: () => this.remove(folder.name) }, 'Remove'))));
    list.hidden = folders.length === 0;
    path.placeholder = limit ? `A folder under ${limit}` : 'The path of a folder';
    note.textContent =
      'Folders outside the project that it draws on: a library of papers, the code behind the ' +
      'results. The agent may search and read them, never write to them, and a source can name ' +
      'a file in one as ~name/path.' + (limit ? ` Here, a folder under ${limit}.` : '');
  }

  async add() {
    const { path } = this.els;
    const wanted = path.value.trim();
    if (!wanted) return;
    try {
      this.render(await postJSON('api/context', { path: wanted }));
      path.value = '';
    } catch (err) {
      showToast(err.message || String(err), { type: 'error' });
    }
  }

  async remove(name) {
    try {
      this.render(await sendJSON('DELETE', `api/context/${encodeURIComponent(name)}`));
    } catch (err) {
      showToast(err.message || String(err), { type: 'error' });
    }
  }
}

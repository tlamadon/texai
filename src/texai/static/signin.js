// Signing the agent in, from the page.
//
// Claude answers with a sign-in its own program (`claude`) keeps, and that
// sign-in ends. Renewing it used to mean a terminal where texai runs, which is
// not where the reader is once the page is open on a phone or served from a
// machine left running. Here it is two steps, from wherever the reader is:
//
//  1. open Claude's own sign-in page, which ends by showing a code;
//  2. paste the code here.
//
// The server hands the code to the program, which keeps the sign-in itself:
// nothing of it is shown here or kept by texai, and nothing is started again.
// The panel shows by itself when there is no sign-in, or when a request was
// refused for one; a click on the agent's status dot shows where it stands.
// (Brought over from Litmark; see texai/account.py for the other half.)

import { getJSON, postJSON } from './api.js';

const el = (tag, className, text) => {
  const node = document.createElement(tag);
  if (className) node.className = className;
  if (text !== undefined) node.textContent = text;
  return node;
};

const SOON_DAYS = 3; // a sign-in ending within this is worth a word

/** When a sign-in ends, in words; '' when it does not say. */
function ending(expiresAt) {
  const end = expiresAt ? new Date(expiresAt) : null;
  if (!end || Number.isNaN(end.getTime())) return '';
  const days = (end.getTime() - Date.now()) / 86400000;
  if (days <= 0) return 'it has ended';
  const date = end.toLocaleDateString(undefined, { day: 'numeric', month: 'short' });
  return days < 1 ? `ends today (${date})` : `until ${date}`;
}

/** Where a sign-in stands, in a line. */
export function describeAccount(account) {
  if (!account || !account.known) return 'Claude could not say whether it is signed in.';
  if (!account.signed_in) return 'Claude is not signed in.';
  if (account.by === 'environment') {
    const names = account.environment.join(', ') || 'a credential in the environment';
    return `Claude is using ${names}, which the server was started with.`;
  }
  const who = account.email || 'a Claude account';
  const plan = account.plan ? ` (${account.plan})` : '';
  const end = ending(account.expires_at);
  return `Signed in as ${who}${plan}${end ? `, ${end}` : ''}.`;
}

/** Whether a sign-in ends soon enough to say so unasked. */
export function endsSoon(account) {
  if (!account?.signed_in || !account.expires_at) return false;
  const left = new Date(account.expires_at).getTime() - Date.now();
  return Number.isFinite(left) && left < SOON_DAYS * 86400000;
}

export class AgentSignIn {
  /** `host` is where the panel is drawn; `onChanged(account)` hears of a sign-in or a sign-out. */
  constructor({ host, onChanged = null }) {
    this.host = host;
    this.onChanged = onChanged;
    this.account = null;
    this.url = null; // the page to sign in at, once a sign-in is begun
    this.busy = false;
    this.problem = '';
    this.note = ''; // why the panel came up unasked
    this.available = true; // false for an agent with no sign-in of this kind
  }

  /** Ask where the sign-in stands; null for an agent that has none to make here. */
  async refresh() {
    try {
      this.account = await getJSON('api/agent/account');
    } catch (err) {
      if (err.status === 404) this.available = false;
      return null;
    }
    // Begun in another window: taken up where it was left.
    if (this.account.signing_in?.url) this.url ??= this.account.signing_in.url;
    if (!this.host.hidden) this.render();
    return this.account;
  }

  /** Show the panel, saying why when it was not asked for. */
  async show(note = '') {
    if (!this.available) return;
    this.note = note;
    this.host.hidden = false;
    this.render();
    await this.refresh();
    this.render();
  }

  hide() {
    this.host.hidden = true;
    this.note = '';
    this.problem = '';
  }

  toggle() {
    if (this.host.hidden) this.show();
    else this.hide();
  }

  /** At start: come up unasked only when there is something to do. */
  async check() {
    const account = await this.refresh();
    if (!account || !account.known) return;
    if (!account.signed_in) this.show('Claude is not signed in, so it cannot answer yet.');
    else if (endsSoon(account)) this.show("Claude's sign-in ends soon.");
  }

  /* ---------------- the steps ---------------- */

  async _run(work, fallback) {
    this.busy = true;
    this.problem = '';
    this.render();
    try {
      await work();
    } catch (err) {
      this.problem = err.message || fallback;
    } finally {
      this.busy = false;
      this.render();
    }
  }

  begin() {
    return this._run(async () => {
      this.url = (await postJSON('api/agent/sign-in', {})).url;
    }, 'The sign-in could not be started.');
  }

  finish(code) {
    return this._run(async () => {
      try {
        this.account = await postJSON('api/agent/sign-in/code', { code });
      } catch (err) {
        // Refused for how it looks, the same sign-in still waits; otherwise it
        // is over, and has to be begun again.
        if (err.code !== 'code_not_taken') this.url = null;
        throw err;
      }
      this.url = null;
      this.note = '';
      this.onChanged?.(this.account);
    }, 'The code was not taken.');
  }

  async cancel() {
    this.url = null;
    this.problem = '';
    this.render();
    await fetch('api/agent/sign-in', { method: 'DELETE' }).catch(() => undefined);
  }

  signOut() {
    return this._run(async () => {
      this.account = await postJSON('api/agent/sign-out', {});
      this.onChanged?.(this.account);
    }, 'Claude could not be signed out.');
  }

  /* ---------------- drawing ---------------- */

  render() {
    const { account } = this;
    const root = el('div', 'agent-sign-in');
    const head = el('div', 'sign-in-head');
    head.append(el('span', 'sign-in-where', account ? describeAccount(account) : 'Asking Claude…'));
    const close = el('button', 'ghost sign-in-close', '×');
    close.type = 'button';
    close.title = 'Close';
    close.addEventListener('click', () => this.hide());
    head.append(close);
    root.append(head);
    if (this.note) root.append(el('div', 'sign-in-note', this.note));

    if (this.url === null) {
      const actions = el('div', 'sign-in-actions');
      const own = account?.by === 'sign-in';
      // A sign-in that holds needs no button to make another: offered beside
      // "Signed in as…", it reads as though something had failed. It is there
      // when there is none, when this one is about to end, or when a request
      // was just refused for it (the note says so).
      const wanted = !!account && (!account.signed_in || !!this.note || endsSoon(account));
      if (wanted) {
        const begin = el('button', 'primary', account.signed_in ? 'Sign in again' : 'Sign in');
        begin.type = 'button';
        begin.disabled = this.busy;
        begin.title = 'Sign Claude in with your Claude account: a page to open, and a code to bring back';
        begin.addEventListener('click', () => this.begin());
        actions.append(begin);
      }
      // Only a sign-in made from this page is this page's to end: one made at a
      // terminal where texai runs is what that terminal goes by.
      if (own && account?.made_here) {
        const out = el('button', 'ghost', 'Sign out');
        out.type = 'button';
        out.disabled = this.busy;
        out.title = account.set_aside?.length
          ? `End this sign-in: Claude goes back to ${account.set_aside.join(', ')}, which the server was started with`
          : 'End this sign-in';
        out.addEventListener('click', () => this.signOut());
        actions.append(out);
      }
      // Nothing to offer: the line above says all there is.
      if (actions.childElementCount) root.append(actions);
    } else {
      const form = el('form', 'sign-in-steps');
      const steps = el('ol');
      const first = el('li');
      const link = el('a', 'sign-in-page', "Open Claude's sign-in page ↗");
      link.href = this.url;
      link.target = '_blank';
      link.rel = 'noopener noreferrer';
      first.append(link, ' and sign in there. It ends by showing a code.');
      const second = el('li');
      const label = el('label', '', 'Paste the code here:');
      const input = el('input');
      input.type = 'text';
      input.autocomplete = 'off';
      input.autocapitalize = 'off';
      input.spellcheck = false;
      input.placeholder = 'the whole of it, with the # in the middle';
      input.setAttribute('aria-label', 'The code from the sign-in page');
      input.value = this._typed || '';
      input.addEventListener('input', () => {
        this._typed = input.value;
        go.disabled = this.busy || !input.value.trim();
      });
      label.append(input);
      second.append(label);
      steps.append(first, second);
      const actions = el('div', 'sign-in-actions');
      const go = el('button', 'primary', this.busy ? 'Signing in…' : 'Finish signing in');
      go.type = 'submit';
      go.disabled = this.busy || !input.value.trim();
      const cancel = el('button', 'ghost', 'Cancel');
      cancel.type = 'button';
      cancel.disabled = this.busy;
      cancel.addEventListener('click', () => {
        this._typed = '';
        this.cancel();
      });
      actions.append(go, cancel);
      form.append(steps, actions);
      form.addEventListener('submit', (event) => {
        event.preventDefault();
        const code = input.value.trim();
        if (!code) return;
        this._typed = '';
        this.finish(code);
      });
      root.append(form);
    }
    if (this.problem) {
      const problem = el('div', 'sign-in-problem', this.problem);
      problem.setAttribute('role', 'alert');
      root.append(problem);
    }
    this.host.replaceChildren(root);
  }
}

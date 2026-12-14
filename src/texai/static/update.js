// Is there a newer texai, and getting it.
//
// The server asks PyPI, at most twice a day; this only shows what it heard: a
// small arrow when there is a newer release. What a click does depends on how
// texai was started. Under `uvx` or pip it cannot replace itself, so the click
// gives the command to run. Started by a launcher that can start another
// version (the Mac application), the click is the update: the server stops,
// the launcher starts the new release, and the page comes back on it.

import { getJSON, postJSON } from './api.js';
import { showToast } from './toast.js';

const POLL_MS = 6 * 3600 * 1000;
const BACK_EVERY_MS = 1500; // how often to look for the server coming back
const BACK_WITHIN_MS = 5 * 60 * 1000; // a first fetch of a release can take a while

/** Keep `pill` in step with what the server knows, and make it the way to update. */
export function watchForUpdate(pill) {
  let update = null;
  let updating = false;

  async function check() {
    try {
      update = await getJSON('api/update');
    } catch {
      return; // an older server, or none: nothing to show
    }
    pill.hidden = !update.available;
    if (!update.available) return;
    pill.title = update.canApply
      ? `texai ${update.latest} is out — you have ${update.current}. Click to update.`
      : `texai ${update.latest} is out — you have ${update.current}. Click for how to update.`;
  }

  async function howTo() {
    let copied = false;
    try {
      await navigator.clipboard.writeText(update.command);
      copied = true;
    } catch {
      /* clipboard blocked: the command is in the toast to copy by hand */
    }
    showToast(
      `texai ${update.latest} is out (you have ${update.current}).\n` +
        `Stop texai, then run:  ${update.command}${copied ? '\n(copied)' : ''}`
    );
  }

  async function apply() {
    // Inside the Mac application, updating is the application's: it fetches
    // the release while texai goes on running, restarts it, and shows the page
    // again. Nothing to confirm or wait for here.
    const native = window.webkit?.messageHandlers?.texaiUpdate;
    if (native) {
      pill.disabled = true;
      showToast(`Fetching texai ${update.latest}… it restarts by itself when ready.`);
      native.postMessage({ version: update.latest });
      return;
    }
    const from = update.current;
    const to = update.latest;
    const sure = window.confirm(
      `Update texai from ${from} to ${to}?\n\n` +
        'texai restarts, which takes a moment, and this page comes back by itself. ' +
        'Your documents are not touched.'
    );
    if (!sure) return;
    updating = true;
    pill.disabled = true;
    try {
      await postJSON('api/update/apply', {});
    } catch (err) {
      updating = false;
      pill.disabled = false;
      showToast(err.message || String(err), { type: 'error' });
      return;
    }
    showToast(`Updating texai to ${to}… this page will reload.`);
    // The server is gone for a moment, then back as one version or the other:
    // the new one, or the old one again if the new one would not start.
    const until = Date.now() + BACK_WITHIN_MS;
    let wentAway = false;
    while (Date.now() < until) {
      await new Promise((resolve) => setTimeout(resolve, BACK_EVERY_MS));
      let now;
      try {
        now = await getJSON('api/update');
      } catch {
        wentAway = true;
        continue;
      }
      if (now.current === to) {
        window.location.reload();
        return;
      }
      if (wentAway) {
        // Back, and still the old one: the launcher went back to what worked.
        updating = false;
        pill.disabled = false;
        showToast(`texai ${to} did not start, so ${now.current} is running again.`, {
          type: 'error',
        });
        return;
      }
    }
    updating = false;
    pill.disabled = false;
    showToast('texai has not come back. Open the application again.', { type: 'error' });
  }

  pill.addEventListener('click', () => {
    if (!update?.available || updating) return;
    if (update.canApply) apply();
    else howTo();
  });

  check();
  setInterval(() => !updating && check(), POLL_MS);
  return { check };
}

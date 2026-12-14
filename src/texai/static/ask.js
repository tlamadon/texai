// Asking the agent about a passage without leaving the page.
//
// Select some text and a small button appears at the end of it; click it (or
// press Cmd/Ctrl-K) and a box opens under the passage for a request. Sending
// it is an ordinary agent turn — the passage with the request attached, as a
// chip with an instruction would send it — so the chat keeps the whole record
// even while its panel is put away. The box stays with the passage while the
// agent works, showing what it is doing, and then shows what it said. Its edits
// arrive the way every edit does, as change markers on the rebuilt page, shown
// for this request even when "Show changes" is off.
//
// When the agent edits something, the change card on the page is the answer —
// it shows the edit and carries Accept and Reject — so the box gets out of its
// way. It stays only when there is something to read and nothing else to show
// it: an answer to a question, a failure, or "no changes".
//
// Or something to choose: the agent may offer versions of the passage instead
// of editing it — when the request has more than one good answer, or when the
// box's switch asks for three. The box widens to show them side by side; a
// click (or its number key) puts that one in place, as a turn of its own whose
// edit comes back as a change marker like any other.
//
// Everything here lives in the scroll container, like the in-place editor:
// pages wipe whatever is drawn on them each time they re-render. The passage is
// remembered in PDF points, so it follows zoom; after a rebuild the text may
// have moved, which is why the highlight goes once the answer is in.

import { postJSON } from './api.js';
import { renderMarkdown } from './markdown.js';
import { offerLayout, markChosen, renderOffer } from './options.js';
import { ProgressBar, progressLabels } from './progress.js';
import { showToast } from './toast.js';
import { micButton, stopDictation } from './speech.js';

const IS_MAC = navigator.platform.toUpperCase().includes('MAC');
const MAX_QUOTE = 90; // characters of the passage quoted at the top of the box
const MAX_RECTS = 200;
const BOX_WIDTH = 420; // px: room for the four modes, the hint and Send on one line
const OPTION_WIDTH = 260; // px per version, when the box shows versions to pick
const MODE_KEY = 'texai:ask-mode';

// How many versions to ask for. Auto leaves it to the agent, which offers
// versions only when the request has more than one good answer.
const MODES = [
  { mode: 'auto', label: 'auto', alternatives: null, title: 'Let the agent decide: one edit, or versions to pick from when there are several good ones' },
  { mode: 'best', label: 'best', alternatives: 1, title: 'Just make the best edit' },
  { mode: 'three', label: '×3', alternatives: 3, title: 'Propose three versions to pick from' },
  { mode: 'ask', label: 'ask', alternatives: null, answerOnly: true, title: 'A question about the passage: an answer, and nothing edited' },
];
const GAP = 6; // px between the passage and what hangs off it

const el = (tag, className, text) => {
  const node = document.createElement(tag);
  if (className) node.className = className;
  if (text !== undefined) node.textContent = text;
  return node;
};

/** A tool as a reader would name it: `mcp__texai__show_in_pdf` is "show in pdf". */
const toolName = (verb) => String(verb || '').replace(/^mcp__[^_]+__/, '').replace(/_/g, ' ');

// At or below this width the page has the window to itself, and what is on
// offer for a passage goes in a bar along the bottom (see styles.css).
const NARROW_PX = 760;

export class PageAsk {
  /**
   * `select({ page, point, word, selectedText })` resolves the passage to a
   * source location (and records it, as a Cmd-click does). `available()` says whether
   * the agent can take a request at all. `onChanges()` brings the markers up;
   * `onOpenChat()` shows the turn in the chat panel. `onComment(passage)`, when
   * given, puts a second button beside the ✦, to leave a comment instead; it
   * needs no agent, only that nothing is editing the source (`canComment()`).
   */
  constructor({
    viewer,
    container,
    select,
    available,
    onChanges,
    reviewing = () => true,
    onOpenChat,
    onComment,
    canComment,
    busy = () => false,
    onEdit,
    onAttach,
    onSource,
  }) {
    this.viewer = viewer;
    this.container = container;
    this.select = select;
    this.available = available;
    this.onChanges = onChanges;
    this.reviewing = reviewing; // false when changes are accepted as they land
    this.onOpenChat = onOpenChat;
    this.onComment = onComment;
    // `onEdit(passage)` opens a passage that knows its source for editing in
    // place: the third button, for a block of a slide.
    this.onEdit = onEdit;
    // The two things a modifier key does on a desktop, for a screen with no
    // keys: put the passage on the composer, open it in the source.
    this.onAttach = onAttach;
    this.onSource = onSource;
    this.canComment = canComment || (() => true);
    // The agent is at work on something: what needs it waits, greyed, with a
    // word on why, where it used simply not to appear.
    this.busy = busy;

    // What is on offer: the passage under the button, before anything is asked.
    this.offer = null;
    // The request in flight or answered: { passage, el, state, turnId, ... }.
    this.ask = null;
    // A turn that finished before /api/chat told us its id.
    this._early = null;
    // The switch in the box, kept from one request to the next.
    this.mode = MODES.some((m) => m.mode === localStorage.getItem(MODE_KEY))
      ? localStorage.getItem(MODE_KEY)
      : 'auto';

    this.button = el('button', 'ask-button', '✦');
    this.button.type = 'button';
    this.button.title = `Ask the agent about this passage (${IS_MAC ? 'Cmd' : 'Ctrl'}-K)`;
    this.button.hidden = true;
    // Keep the selection: a press on the button must not clear what it is for.
    this.button.addEventListener('mousedown', (event) => event.preventDefault());
    this.button.addEventListener('click', () => this.open());
    container.append(this.button);

    this.commentButton = el('button', 'ask-button comment-button');
    this.commentButton.type = 'button';
    this.commentButton.title = 'Comment on this passage';
    this.commentButton.innerHTML =
      '<svg viewBox="0 0 16 16" width="12" height="12" aria-hidden="true"><path fill="none" ' +
      'stroke="currentColor" stroke-width="1.5" stroke-linejoin="round" ' +
      'd="M2.5 3.5h11v7h-6l-3 2.5v-2.5h-2z"/></svg>';
    this.commentButton.hidden = true;
    this.commentButton.addEventListener('mousedown', (event) => event.preventDefault());
    this.commentButton.addEventListener('click', () => {
      const passage = this.offer;
      if (!passage) return;
      this._hideOffer();
      this.onComment?.(passage);
    });
    if (onComment) container.append(this.commentButton);

    this.editButton = el('button', 'ask-button comment-button', '\u270e');
    this.editButton.type = 'button';
    this.editButton.title = 'Edit this here';
    this.editButton.hidden = true;
    this.editButton.addEventListener('mousedown', (event) => event.preventDefault());
    this.editButton.addEventListener('click', () => {
      const passage = this.offer;
      if (!passage) return;
      this._hideOffer();
      this.onEdit?.(passage);
    });
    if (onEdit) container.append(this.editButton);

    // The passage onto the chat's next message, as a Cmd/Ctrl-click puts it:
    // for a request that takes more words, or more passages, than the box here.
    this.attachButton = el('button', 'ask-button comment-button');
    this.attachButton.type = 'button';
    this.attachButton.title = `Add this to your next message in the chat (${IS_MAC ? 'Cmd' : 'Ctrl'}-click does the same)`;
    this.attachButton.innerHTML =
      '<svg viewBox="0 0 16 16" width="12" height="12" aria-hidden="true"><path fill="none" ' +
      'stroke="currentColor" stroke-width="1.6" stroke-linecap="round" d="M8 3.5v9M3.5 8h9"/></svg>';
    this.attachButton.hidden = true;
    this.attachButton.addEventListener('mousedown', (event) => event.preventDefault());
    this.attachButton.addEventListener('click', () => {
      const passage = this.offer;
      if (!passage) return;
      this._hideOffer();
      window.getSelection()?.removeAllRanges();
      this.onAttach?.(passage);
    });
    if (onAttach) container.append(this.attachButton);

    // On a touch screen, or a narrow one, the three small buttons by the
    // passage become a bar along the bottom: big enough for a thumb, with
    // names, and with what a modifier-click would have done.
    this.bar = el('div', 'pick-bar');
    this.bar.hidden = true;
    const action = (name, label, title, run) => {
      const button = el('button', `pick-action ${name}`, label);
      button.type = 'button';
      button.title = title;
      button.addEventListener('mousedown', (event) => event.preventDefault());
      button.addEventListener('click', () => {
        const passage = this.offer;
        if (passage) run(passage);
      });
      this.bar.append(button);
      return button;
    };
    this.barActions = {
      ask: action('ask primary', '\u2726 Ask', 'Ask the agent about this', () => this.open()),
      comment: action('comment', 'Comment', 'Leave a comment on this', (passage) => {
        this._hideOffer();
        this.onComment?.(passage);
      }),
      edit: action('edit', '\u270e Edit', 'Edit this here', (passage) => {
        this._hideOffer();
        this.onEdit?.(passage);
      }),
      wider: action('wider', '\u2922 Wider', 'Pick what this is part of', (passage) => {
        this.offerPassage(passage.wider());
      }),
      attach: action('attach', '+ Message', 'Add this to your next message', (passage) => {
        this._hideOffer();
        this.onAttach?.(passage);
      }),
      source: action('source', 'Source', 'Open this in the source', (passage) => {
        this._hideOffer();
        this.onSource?.(passage);
      }),
      close: action('close', '\u00d7', 'Put this away', () => this._hideOffer()),
    };
    document.body.append(this.bar);

    // A touch screen selects with a long press and handles, and sends no
    // mouse release when it is done: the selection settling is the signal.
    let settle = null;
    document.addEventListener('selectionchange', () => {
      if (!(window.matchMedia?.('(pointer: coarse)').matches ?? false)) return;
      clearTimeout(settle);
      settle = setTimeout(() => {
        if (this.viewer.getSelectionInfo()) this._offerSelection();
      }, 350);
    });

    document.addEventListener('mouseup', (event) => {
      // After the browser has settled the selection this release made.
      setTimeout(() => this._afterRelease(event), 0);
    });
    document.addEventListener(
      'mousedown',
      (event) => {
        if (
          event.target === this.button ||
          event.target === this.editButton ||
          this.commentButton.contains(event.target) ||
          this.attachButton.contains(event.target) ||
          this.bar.contains(event.target)
        ) {
          return;
        }
        this._hideOffer();
        const a = this.ask;
        // An empty box is not worth keeping open; one with a request typed in,
        // or an answer to read, closes only when asked to.
        if (a && a.state === 'compose' && !a.input.value.trim() && !a.el.contains(event.target)) {
          this.close();
        }
      },
      true
    );
    document.addEventListener('keydown', (event) => {
      const state = this.ask?.state;
      if (event.key === 'Escape' && (state === 'done' || state === 'choose')) {
        this.close();
        return;
      }
      if (state === 'choose' && /^[1-9]$/.test(event.key) && !event.metaKey && !event.ctrlKey && !event.altKey) {
        const typing = event.target.closest?.('input, textarea, [contenteditable="true"], .cm-editor');
        const [first] = this.ask.offers;
        if (!typing && first && Number(event.key) <= first.options.length) {
          event.preventDefault();
          this.pick(0, Number(event.key) - 1);
          return;
        }
      }
      const modifier = IS_MAC ? event.metaKey && !event.ctrlKey : event.ctrlKey && !event.metaKey;
      if (!modifier || event.altKey || event.shiftKey || (event.key !== 'k' && event.key !== 'K')) return;
      if (!this.offer) this._offerSelection();
      if (!this.offer) return;
      event.preventDefault();
      this.open();
    });
  }

  /* ---------------- offering ---------------- */

  _afterRelease(event) {
    // A double-click is the in-place editor's, and a modified click belongs to
    // Cmd-click and Alt-click.
    if (event.button !== 0 || event.detail >= 2) return;
    if (event.metaKey || event.ctrlKey || event.altKey) return;
    if (this.ask && this.ask.el.contains(event.target)) return;
    // A slide's icon, or a pick in pick mode, makes its own offer on the
    // click that follows.
    if (event.target.closest?.('.slide-icon, .picking, .pick-bar')) return;
    this._offerSelection();
  }

  /** Put the button at the end of the current selection, if it is a passage on the page. */
  _offerSelection() {
    this._hideOffer();
    const canAsk = this.available();
    const canComment = !!this.onComment && this.canComment();
    if (!canAsk && !canComment && !this.onAttach) return;
    const info = this.viewer.getSelectionInfo();
    if (!info) return;
    const passage = this._capture(info);
    if (!passage) return;
    this.offer = passage;
    this.button.hidden = !canAsk;
    this.commentButton.hidden = !canComment;
    this.editButton.hidden = true;
    this.attachButton.hidden = !this.onAttach;
    this.refreshWaiting();
    this._placeButton();
    this._syncBar();
  }

  /** Whether the agent is at work, here or from the chat. */
  _waiting() {
    return this.busy() || this.ask?.state === 'sending' || this.ask?.state === 'working';
  }

  /**
   * While the agent is at work the passage can still be put on the next
   * message; asking, commenting and editing wait for it, greyed, and say so.
   * Called again when the agent starts or finishes, for what is on offer then.
   */
  refreshWaiting() {
    const waiting = this._waiting();
    const why = 'The agent is working: available when it has finished';
    const held = [this.button, this.commentButton, this.editButton];
    for (const name of ['ask', 'comment', 'edit']) {
      if (this.barActions?.[name]) held.push(this.barActions[name]);
    }
    for (const button of held) {
      button.dataset.title ??= button.title;
      button.disabled = waiting;
      button.title = waiting ? why : button.dataset.title;
    }
  }

  /**
   * Offer a passage that was not selected by hand: a block of a slide, picked
   * by its icon. It carries its own `source`, so nothing has to be resolved.
   */
  offerPassage(passage) {
    this._hideOffer();
    const canAsk = this.available();
    const canComment = !!this.onComment && this.canComment();
    const canEdit = !!this.onEdit && !!passage.source && this.canComment();
    if (!canAsk && !canComment && !canEdit && !this.onAttach) return false;
    this.offer = passage;
    this.button.hidden = !canAsk;
    this.commentButton.hidden = !canComment;
    this.editButton.hidden = !canEdit;
    this.attachButton.hidden = !this.onAttach;
    this.refreshWaiting();
    // The buttons sit by the icon, between two lines; lighting the block up
    // says which one they are for.
    this.offerMarks = (passage.source?.rects || []).map((rect) => {
      const mark = el('div', 'ask-highlight');
      this.container.append(mark);
      return { rect, mark };
    });
    this._placeButton();
    this._syncBar();
    return true;
  }

  /** Whether what is on offer shows as the bar along the bottom. */
  _barMode() {
    return (
      (window.matchMedia?.('(pointer: coarse)').matches ?? false) || window.innerWidth <= NARROW_PX
    );
  }

  _syncBar() {
    const passage = this.offer;
    const on = !!passage && this._barMode();
    document.body.classList.toggle('offer-in-bar', on);
    this.bar.hidden = !on;
    if (!on) return;
    const { ask, comment, edit, wider, attach, source } = this.barActions;
    ask.hidden = this.button.hidden;
    comment.hidden = this.commentButton.hidden;
    edit.hidden = this.editButton.hidden;
    wider.hidden = !passage.wider;
    attach.hidden = !this.onAttach;
    source.hidden = !this.onSource;
  }

  /**
   * The selection, frozen: its text, the point SyncTeX will be asked about, and
   * every line box it covers in PDF points, so it can be redrawn at any zoom.
   */
  _capture(info) {
    const selection = window.getSelection();
    if (!selection?.rangeCount) return null;
    const rects = [];
    for (const r of selection.getRangeAt(0).getClientRects()) {
      if (r.width < 1 || r.height < 1 || rects.length >= MAX_RECTS) continue;
      const entry = this.viewer.pageAtClientPoint(r.left + r.width / 2, r.top + r.height / 2);
      if (!entry?.viewport) continue;
      rects.push({ page: entry.num, ...this.viewer.clientRectToPdf(entry, r) });
    }
    if (!rects.length) return null;
    // Captured now, in page terms: by the time the request is sent the view
    // may have scrolled, and screen coordinates would point somewhere else.
    return {
      text: info.text,
      page: info.entry.num,
      point: this.viewer.clientPointToPdf(info.entry, info.clientX, info.clientY),
      word: this.viewer.wordAtClientPoint(info.clientX, info.clientY),
      rects,
    };
  }

  /** Take back what is on offer: something else is opening on the passage. */
  dismissOffer() {
    this._hideOffer();
  }

  _hideOffer() {
    for (const { mark } of this.offerMarks || []) mark.remove();
    this.offerMarks = [];
    this.offer = null;
    this.button.hidden = true;
    this.commentButton.hidden = true;
    this.editButton.hidden = true;
    this.attachButton.hidden = true;
    this._syncBar();
  }

  /** A rectangle of the passage, in the scroll container's coordinates. */
  _spot(rect) {
    const entry = this.viewer.pageEntry(rect.page);
    if (!entry?.viewport) return null;
    return this.viewer.pageRectToContainer(entry, this.viewer.pdfRectToPageRect(entry, rect));
  }

  _placeButton() {
    if (!this.offer) return;
    // A passage picked by an icon is offered where the icon is, not at the far
    // end of its line: in a row from the icon, just above it, or beside it for
    // one in the page's corner with nothing above.
    const { anchor } = this.offer;
    const at = anchor ? this._spot(anchor) : null;
    const last = at ? null : this._spot(this.offer.rects[this.offer.rects.length - 1]);
    if (!at && !last) return;
    let x = at ? at.left + 11 : last.left + last.width;
    let y = at ? at.top - 3 : last.top - 3;
    if (at && anchor.beside) {
      x = at.left + at.width + 16;
      y = at.top + at.height + 4;
    }
    // Just above the end of the passage, clear of the text it would otherwise
    // cover on its own line. Each button follows the ones that are showing.
    for (const { rect, mark } of this.offerMarks || []) {
      const spot = this._spot(rect);
      mark.hidden = !spot;
      if (!spot) continue;
      Object.assign(mark.style, {
        left: `${spot.left}px`,
        top: `${spot.top}px`,
        width: `${spot.width}px`,
        height: `${spot.height}px`,
      });
    }
    for (const button of [this.button, this.commentButton, this.editButton, this.attachButton]) {
      button.style.left = `${x}px`;
      button.style.top = `${y}px`;
      if (!button.hidden) x += 26;
    }
  }

  /* ---------------- asking ---------------- */

  /** Open the request box on the passage on offer. */
  open() {
    const passage = this.offer;
    if (!passage || this.button.hidden || this.button.disabled) return;
    this._hideOffer();
    this.close();
    window.getSelection()?.removeAllRanges();

    const box = el('div', 'ask-box');
    const quote = el('div', 'ask-quote', `“${trim(passage.text, MAX_QUOTE)}”`);
    const input = el('textarea', 'ask-input');
    input.rows = 2;
    input.placeholder = 'What should change here? Or ask about it.';
    const status = el('div', 'ask-status');
    const body = el('div', 'ask-reply');
    body.hidden = true;
    const offers = el('div', 'ask-offers');
    offers.hidden = true;
    const bar = el('div', 'ask-bar');
    const modes = el('div', 'ask-mode');
    modes.setAttribute('role', 'radiogroup');
    modes.setAttribute('aria-label', 'How many versions');
    for (const { mode, label, title } of MODES) {
      const button = el('button', '', label);
      button.type = 'button';
      button.title = title;
      button.dataset.mode = mode;
      button.setAttribute('role', 'radio');
      button.addEventListener('click', () => {
        this.mode = mode;
        localStorage.setItem(MODE_KEY, mode);
        this._showMode();
        input.focus();
      });
      modes.append(button);
    }
    const hint = el('span', 'ask-hint');
    const primary = el('button', 'primary', 'Send');
    primary.type = 'button';
    const close = el('button', 'ghost ask-close', '×');
    close.type = 'button';
    close.title = 'Close';
    // Say the request instead of typing it, where the browser can take it.
    const mic = micButton({ input, onError: (message) => this._setStatus(message, 'err') });
    bar.append(modes, hint, ...(mic ? [mic] : []), primary);
    box.append(close, quote, input, status, body, offers, bar);

    const highlights = passage.rects.map(() => {
      const node = el('div', 'ask-highlight');
      this.container.append(node);
      return node;
    });
    this.container.append(box);

    this.ask = {
      passage, el: box, input, status, body, offersEl: offers, bar, modes, hint, primary, highlights,
      state: 'compose', offers: [],
    };
    this._showMode();
    this._setState('compose');

    input.addEventListener('input', () => autosize(input));
    input.addEventListener('keydown', (event) => {
      if (event.key === 'Enter' && !event.shiftKey && !event.isComposing) {
        event.preventDefault();
        this.send();
      } else if (event.key === 'Escape') {
        event.preventDefault();
        this.close();
      }
    });
    primary.addEventListener('click', () => {
      const state = this.ask?.state;
      if (state === 'compose') this.send();
      else if (state === 'working') this.stop();
      else if (state === 'done' || state === 'choose') this.onOpenChat?.();
    });
    close.addEventListener('click', () => this.close());

    this.place();
    input.focus();
  }

  async send() {
    const a = this.ask;
    if (!a || a.state !== 'compose') return;
    stopDictation();
    const request = a.input.value.trim();
    if (!request) return;

    this._setState('sending');
    this._setStatus('Sending…');
    const { passage } = a;
    try {
      // A block of a slide knows where it comes from; anything else is asked.
      const source =
        passage.source ??
        (
          await this.select({
            page: passage.page,
            point: passage.point,
            word: passage.word,
            selectedText: passage.text,
          })
        ).selection.source;
      if (this.ask !== a) return;
      const response = await postJSON('api/chat', {
        message: '',
        selections: [
          {
            file: source.file,
            line: source.line,
            word: source.word ?? null,
            column: source.column ?? 1,
            endLine: source.endLine ?? null,
            page: passage.page,
            selectedText: passage.text,
            instruction: request,
            alternatives: MODES.find((m) => m.mode === this.mode)?.alternatives ?? null,
            answerOnly: MODES.find((m) => m.mode === this.mode)?.answerOnly ?? null,
          },
        ],
      });
      if (this.ask !== a) return;
      a.turnId = response.turn.id;
      a.where = `${source.file}:${source.line}`;
      this._startProgress(response.turn);
    } catch (err) {
      if (this.ask !== a) return;
      this._setState('compose');
      this._setStatus(err.message || String(err), 'err');
      a.input.focus();
      return;
    }

    this._setState('working');
    this._setStatus(`Working on it — ${a.where}`, 'busy');
    if (this._early?.id === a.turnId) this.turnFinished(this._early);
    this._early = null;
  }

  async stop() {
    try {
      await postJSON('api/interrupt', {});
      this._setStatus('Stopping…', 'busy');
    } catch (err) {
      this._setStatus(err.message || String(err), 'err');
    }
  }

  /* ---------------- following the turn ---------------- */

  /** One step of a running turn: show the latest, so the wait is not blind. */
  agentEntry(turnId, entry) {
    const a = this.ask;
    if (!a || a.turnId !== turnId || a.state !== 'working') return;
    let line = null;
    if (entry.kind === 'text' && entry.text?.trim()) a.lastText = entry.text.trim();
    if (entry.kind === 'tool_use') line = `${toolName(entry.verb)} ${entry.text || ''}`;
    else if (entry.kind === 'build') line = `build — ${entry.text}`;
    if (line) this._setStatus(line.trim(), 'busy');
  }

  /** A bar for the turn just started, filled against how long such turns take. */
  _startProgress(turn) {
    const a = this.ask;
    this._stopProgress();
    if (!turn.timing?.estimate) return;
    a.progress = new ProgressBar(progressLabels(turn));
    a.status.after(a.progress.el);
    a.progress.start(turn.timing.estimate);
  }

  _stopProgress() {
    const a = this.ask;
    if (!a?.progress) return;
    a.progress.stop();
    a.progress.el.remove();
    a.progress = null;
  }

  /** The running turn's build began or ended: move the bar along. */
  buildEvent(event) {
    const a = this.ask;
    if (!a?.progress || a.turnId !== event.turnId) return;
    if (event.type === 'build_started') a.progress.phase('compiling');
    else if (!event.ok) a.progress.retry();
  }

  turnFinished(turn) {
    const a = this.ask;
    if (!a) return;
    if (a.state === 'sending') {
      this._early = turn; // the answer beat the request's own reply
      return;
    }
    if (a.turnId !== turn.id) return;
    this._stopProgress();

    const changes = turn.reverted ? [] : turn.changes || [];
    if (!changes.length && turn.status === 'answered' && turn.offers?.length) {
      // Nothing changed, so the passage is still where it is highlighted.
      this._showOffers(turn);
      return;
    }

    for (const node of a.highlights) node.remove();
    a.highlights = [];

    if (changes.length) {
      const files = changes.map((c) => c.file).join(', ');
      this.close();
      this.onChanges?.();
      showToast(
        this.reviewing()
          ? `Edited ${files} — accept or reject the change on the page.`
          : `Edited ${files}.`
      );
      return;
    }
    if (turn.status === 'failed' || turn.reverted) {
      this._setStatus(turn.error || 'The edit did not build, so it was undone.', 'err');
    } else {
      this._setStatus('No changes.', '');
    }
    // The agent's last message is its answer; earlier ones are narration
    // ("I'll read the passage first").
    const text = a.lastText || (turn.agentText || '').trim();
    a.body.hidden = !text;
    a.body.replaceChildren(renderMarkdown(text));
    this._setState('done');
    this.place();
  }

  /* ---------------- picking a version ---------------- */

  _showOffers(turn) {
    const a = this.ask;
    a.offerTurn = turn.id;
    a.offers = turn.offers;
    a.offersEl.replaceChildren(
      ...turn.offers.map((offer, k) =>
        renderOffer(offer, {
          onPick: (i) => this.pick(k, i),
          onKeep: () => this.keep(k),
          onAgain: () => this.again(),
          onLayout: () => this.place(),
        })
      )
    );
    a.offersEl.hidden = false;
    a.body.hidden = true;
    const count = turn.offers[0].options.length;
    this._setStatus(`${count} versions — pick one to put it in place.`, '');
    this._setState('choose');
    this.place();
  }

  /** Put version `option` of offer `offer` in place: a turn of its own, without the agent. */
  async pick(offer, option) {
    const a = this.ask;
    if (!a || a.state !== 'choose') return;
    markChosen(a.offersEl.children[offer], option);
    this._setState('sending');
    this._setStatus('Putting it in place…', 'busy');
    try {
      const response = await postJSON(`api/turns/${a.offerTurn}/pick`, { offer, option });
      if (this.ask !== a) return;
      a.turnId = response.turn.id;
      this._startProgress(response.turn);
    } catch (err) {
      if (this.ask !== a) return;
      markChosen(a.offersEl.children[offer], -1);
      this._setState('choose');
      this._setStatus(err.message || String(err), 'err');
      return;
    }
    this._setState('working');
    this._setStatus('Rebuilding…', 'busy');
    if (this._early?.id === a.turnId) this.turnFinished(this._early);
    this._early = null;
  }

  /** None of the versions will do: ask for fresh ones, and wait for them here. */
  async again() {
    const a = this.ask;
    if (!a || a.state !== 'choose') return;
    this._setState('sending');
    this._setStatus('Asking for fresh versions…', 'busy');
    try {
      const response = await postJSON(`api/turns/${a.offerTurn}/again`, {});
      if (this.ask !== a) return;
      a.turnId = response.turn.id;
      a.offersEl.hidden = true;
      this._startProgress(response.turn);
    } catch (err) {
      if (this.ask !== a) return;
      this._setState('choose');
      this._setStatus(err.message || String(err), 'err');
      return;
    }
    this._setState('working');
    if (this._early?.id === a.turnId) this.turnFinished(this._early);
    this._early = null;
  }

  /** Keep offer `offer` in the source as a proposal, and close the box: the
   * versions wait in the margin. */
  async keep(offer) {
    const a = this.ask;
    if (!a || a.state !== 'choose') return;
    this._setStatus('Keeping them in the source…', 'busy');
    try {
      await postJSON(`api/turns/${a.offerTurn}/keep`, { offer });
    } catch (err) {
      if (this.ask !== a) return;
      this._setStatus(err.message || String(err), 'err');
      return;
    }
    const { file, line } = a.offers[offer];
    this.close();
    showToast(`Kept as a proposal at ${file}:${line} — pick one later from the margin.`);
  }

  /* ---------------- the box ---------------- */

  _showMode() {
    for (const button of this.ask.modes.children) {
      button.setAttribute('aria-checked', String(button.dataset.mode === this.mode));
    }
    // The box says what it will do with what is typed.
    const asking = !!MODES.find((m) => m.mode === this.mode)?.answerOnly;
    this.ask.input.placeholder = asking
      ? 'Ask a question about this passage. Nothing will be edited.'
      : 'What should change here? Or ask about it.';
  }

  _setState(state) {
    const a = this.ask;
    a.state = state;
    a.el.dataset.state = state;
    a.input.hidden = state !== 'compose';
    a.input.disabled = state !== 'compose';
    a.modes.hidden = state !== 'compose';
    for (const node of a.highlights) node.classList.toggle('working', state === 'sending' || state === 'working');
    const count = a.offers[0]?.options.length || 0;
    a.hint.textContent = {
      compose: 'Enter to send · Esc to close',
      sending: '',
      working: 'The page rebuilds when it is done',
      done: 'Esc to close',
      choose: `Click or press 1–${count} · Esc to close`,
    }[state];
    a.hint.title = state === 'compose' ? 'Shift-Enter for a new line' : '';
    const primary = { compose: 'Send', sending: 'Send', working: 'Stop', done: 'Open in chat', choose: 'Open in chat' };
    a.primary.textContent = primary[state];
    a.primary.className = state === 'compose' ? 'primary' : 'ghost';
    a.primary.disabled = state === 'sending';
  }

  _setStatus(text, kind = '') {
    const a = this.ask;
    if (!a) return;
    a.status.textContent = text;
    a.status.className = `ask-status ${kind}`;
  }

  /** Re-place everything. Cheap; runs on every render and zoom. */
  place() {
    this._placeButton();
    const a = this.ask;
    if (!a) return;
    a.passage.rects.forEach((rect, i) => {
      const spot = this._spot(rect);
      const node = a.highlights[i];
      if (!node) return;
      node.hidden = !spot;
      if (!spot) return;
      Object.assign(node.style, {
        left: `${spot.left}px`,
        top: `${spot.top}px`,
        width: `${spot.width}px`,
        height: `${spot.height}px`,
      });
    });

    // Under the passage, starting where it starts on the page it ends on, and
    // kept inside that page so a passage at the right edge does not push it off.
    const { rects } = a.passage;
    const lastPage = rects[rects.length - 1].page;
    const onPage = rects.filter((r) => r.page === lastPage).map((r) => this._spot(r)).filter(Boolean);
    const entry = this.viewer.pageEntry(lastPage);
    if (!onPage.length || !entry?.viewport) return;
    const page = this.viewer.pageRectToContainer(entry, { left: 0, top: 0, width: entry.el.clientWidth, height: 0 });
    const left = Math.min(...onPage.map((r) => r.left));
    const bottom = Math.max(...onPage.map((r) => r.top + r.height));
    // Wide enough for the versions side by side, when there are some to pick.
    // Stacked or one at a time they need one column, a little wider to read in.
    const columns =
      offerLayout() === 'side' ? Math.max(0, ...a.offers.map((o) => o.options.length)) : 1.8;
    const wanted = a.offers.length ? Math.max(BOX_WIDTH, columns * OPTION_WIDTH) : BOX_WIDTH;
    const width = Math.min(wanted, page.width - 2 * GAP);
    const x = Math.max(page.left + GAP, Math.min(left, page.left + page.width - width - GAP));
    Object.assign(a.el.style, { left: `${x}px`, top: `${bottom + GAP}px`, width: `${width}px` });
  }

  close() {
    const a = this.ask;
    if (!a) return;
    stopDictation();
    a.progress?.stop();
    // Closing the box does not stop the agent: the turn is in the chat either
    // way, and its edits still arrive as markers.
    for (const node of a.highlights) node.remove();
    a.el.remove();
    this.ask = null;
  }

  /** A new PDF: the passage on offer is stale, but a request in flight is not. */
  pdfReloaded() {
    this._hideOffer();
    this.place();
  }
}

function trim(text, max) {
  const flat = text.replace(/\s+/g, ' ').trim();
  return flat.length > max ? `${flat.slice(0, max - 1)}…` : flat;
}

function autosize(textarea) {
  textarea.style.height = 'auto';
  textarea.style.height = `${Math.min(textarea.scrollHeight, 200)}px`;
}

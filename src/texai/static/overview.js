// The overview of the document: its pages small, side by side, to find one by
// the look of it (the page with the figure, the table, the start of a section)
// and go there.
//
// Laid over the page rather than in its place: the pages underneath stay as
// they were, so putting the overview away without choosing leaves the reader
// where they were. It opens on the page being read, which is marked, and a
// page with changes still pending says how many.
//
// A page is drawn when it comes near the view and kept for as long as the
// overview is up. A rebuilt PDF while it is up draws them again.

const GAP = 14; // px between two pages, and around them
const WIDEST = 168; // no page is shown wider than this, however much room there is
const NARROWEST = 84; // nor narrower: below it a page is a grey rectangle
const MAX_PIXEL_RATIO = 2; // sharper than this buys nothing at this size
const DRAW_MARGIN = '400px'; // pages this far outside the view are drawn too

/**
 * How wide a page of the overview is, in a pane `available` pixels wide: wide
 * enough to tell one page from another, and at least three across, which is
 * what a phone held upright has the room for. With more room there are more of
 * them across, not larger ones.
 */
export function thumbWidth(available) {
  const threeAcross = Math.floor((available - GAP * 4) / 3);
  return Math.max(NARROWEST, Math.min(WIDEST, threeAcross));
}

const el = (tag, className, text) => {
  const node = document.createElement(tag);
  if (className) node.className = className;
  if (text !== undefined) node.textContent = text;
  return node;
};

export class PageOverview {
  /**
   * `host` is what the overview is laid over, inside `frame` (a positioned
   * ancestor); `buttons` open and close it. `pending()` answers with how many
   * changes wait on each page, as a Map; `onPick(page)` takes the page chosen.
   */
  constructor({ viewer, host, frame, buttons = [], pending = () => new Map(), onPick = null }) {
    this.viewer = viewer;
    this.host = host;
    this.frame = frame;
    this.buttons = buttons;
    this.pending = pending;
    this.onPick = onPick;
    this.root = null;
    this._observer = null;
    this._tasks = new Set();

    for (const button of buttons) button.addEventListener('click', () => this.toggle());
    document.addEventListener('keydown', (event) => {
      if (event.key !== 'Escape' || event.defaultPrevented || !this.root) return;
      if (event.target.closest?.('input, textarea, [contenteditable="true"]')) return;
      event.preventDefault();
      this.close();
    });
    window.addEventListener('resize', () => this.root && this._build());
  }

  get isOpen() {
    return !!this.root;
  }

  toggle() {
    if (this.root) this.close();
    else this.open();
  }

  open() {
    if (this.root || !this.viewer.pageCount) return;
    this.root = el('div', 'pdf-overview');
    this.root.setAttribute('role', 'dialog');
    this.root.setAttribute('aria-label', 'All the pages of this document');
    // A press between the pages, not on one: nothing was chosen.
    this.root.addEventListener('click', (event) => {
      if (event.target === this.root) this.close();
    });
    this.frame.append(this.root);
    this._build();
    this._paint();
  }

  close() {
    if (!this.root) return;
    this._stop();
    this.root.remove();
    this.root = null;
    this._paint();
  }

  /** A new PDF: the pages drawn are no longer its pages. */
  pdfReloaded() {
    if (this.root) this._build();
  }

  /** The pending changes moved: count them again. */
  refresh() {
    if (!this.root) return;
    const pending = this.pending();
    for (const thumb of this.root.children) {
      const count = pending.get(Number(thumb.dataset.page)) || 0;
      const badge = thumb.querySelector('.pdf-thumb-pending');
      badge.hidden = !count;
      badge.textContent = String(count);
      badge.title = `${count} change${count === 1 ? '' : 's'} pending on this page`;
    }
  }

  _paint() {
    for (const button of this.buttons) {
      button.classList.toggle('active', !!this.root);
      button.setAttribute('aria-pressed', String(!!this.root));
    }
  }

  _stop() {
    this._observer?.disconnect();
    this._observer = null;
    for (const task of this._tasks) task.cancel();
    this._tasks.clear();
  }

  _build() {
    this._stop();
    const { root, viewer } = this;
    // Over the page and nothing else: the contents column stays in reach.
    root.style.left = `${this.host.offsetLeft}px`;
    const width = thumbWidth(this.host.clientWidth);
    root.style.setProperty('--thumb', `${width}px`);
    root.style.setProperty('--thumb-gap', `${GAP}px`);
    root.replaceChildren();

    const current = viewer.currentPage;
    for (const entry of viewer.pages) {
      const size = entry.page.getViewport({ scale: 1 });
      const height = Math.round((width * size.height) / size.width);
      const thumb = el('button', entry.num === current ? 'pdf-thumb current' : 'pdf-thumb');
      thumb.type = 'button';
      thumb.dataset.page = String(entry.num);
      thumb.title = `Go to page ${entry.num}`;
      thumb.setAttribute('aria-label', `Page ${entry.num}`);
      if (entry.num === current) thumb.setAttribute('aria-current', 'page');
      const page = el('span', 'pdf-thumb-page');
      page.style.width = `${width}px`;
      page.style.height = `${height}px`;
      page.append(el('span', 'pdf-thumb-surface'), el('span', 'pdf-thumb-pending'));
      thumb.append(page, el('span', 'pdf-thumb-number', String(entry.num)));
      thumb.addEventListener('click', () => {
        this.close();
        this.onPick?.(entry.num);
      });
      root.append(thumb);
    }
    this.refresh();
    // It opens on the page being read, in the middle of the view.
    root.querySelector('.pdf-thumb.current')?.scrollIntoView({ block: 'center' });

    const draw = (thumb) => this._draw(thumb, width);
    if (typeof IntersectionObserver === 'undefined') {
      [...root.children].forEach(draw); // nothing to say which are near: all of them
      return;
    }
    this._observer = new IntersectionObserver(
      (entries) => {
        for (const seen of entries) {
          if (!seen.isIntersecting) continue;
          this._observer?.unobserve(seen.target);
          draw(seen.target);
        }
      },
      { root, rootMargin: DRAW_MARGIN }
    );
    for (const thumb of root.children) this._observer.observe(thumb);
  }

  async _draw(thumb, width) {
    const entry = this.viewer.pageEntry(Number(thumb.dataset.page));
    if (!entry) return;
    const size = entry.page.getViewport({ scale: 1 });
    const viewport = entry.page.getViewport({ scale: width / size.width });
    const ratio = Math.min(window.devicePixelRatio || 1, MAX_PIXEL_RATIO);
    const canvas = document.createElement('canvas');
    canvas.width = Math.max(1, Math.floor(viewport.width * ratio));
    canvas.height = Math.max(1, Math.floor(viewport.height * ratio));
    const context = canvas.getContext('2d', { alpha: false });
    if (!context) return;
    const task = entry.page.render({
      canvasContext: context,
      viewport,
      transform: ratio === 1 ? undefined : [ratio, 0, 0, ratio, 0, 0],
    });
    this._tasks.add(task);
    try {
      await task.promise;
      if (thumb.isConnected) thumb.querySelector('.pdf-thumb-surface').replaceChildren(canvas);
    } catch {
      // Superseded, or a page that cannot be drawn: it stays a blank page with
      // its number, which is still somewhere to go.
    } finally {
      this._tasks.delete(task);
    }
  }
}

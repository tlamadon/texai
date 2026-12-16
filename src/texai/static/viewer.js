// Minimal continuous PDF.js viewer: canvas + text layer per page, lazy
// rendering, zoom, and coordinate conversion from screen pixels to the
// top-left-origin PDF points that SyncTeX expects.

import * as pdfjsLib from './vendor/pdfjs/pdf.mjs';

pdfjsLib.GlobalWorkerOptions.workerSrc = new URL(
  './vendor/pdfjs/pdf.worker.mjs',
  import.meta.url
).href;

const MAX_DPR = 2;
const RENDER_MARGIN_PX = 1000; // render this far outside the viewport
// A finger means a phone or a tablet, where a browser allows far less canvas.
const SMALL_DEVICE = typeof matchMedia === 'function' && matchMedia('(pointer: coarse)').matches;
// Sharp pages are kept, and painted ahead while nothing else is happening,
// up to this many pixels of canvas (four bytes each): some fifteen pages of a
// paper on a laptop. The furthest from the reader go first. Kept by distance
// alone, three screens' worth, every drag of the scrollbar landed on pages
// that had to be painted again.
const SHARP_BUDGET_PX = SMALL_DEVICE ? 24e6 : 64e6;
// Every page keeps a small picture of itself, stretched over the sheet until
// the sharp one is painted: a page scrolled to quickly, or after a zoom, shows
// its text soft and then sharp, where it showed white and then text. As wide
// as this many pixels in all allow, within limits: the sharper it is, the
// less the change to the real one shows.
const STANDIN_BUDGET_PX = SMALL_DEVICE ? 8e6 : 24e6;
const STANDIN_MIN_WIDTH_PX = 200;
const STANDIN_MAX_WIDTH_PX = 560;
const STANDIN_MAX_PAGES = 400; // beyond this they would cost more than they give
// Painting a page is done on the thread that also draws the scrolling. While
// the view is moving faster than this (in window heights a second) no page
// could be finished before it has gone by, and trying only starves the
// scrolling: on a Mac the part of the window just scrolled into stayed
// black. So painting waits until the view slows down or stops.
const FAST_SCROLL_HEIGHTS_PER_S = 4;
const SETTLE_MS = 50;
const AHEAD_PAUSE_MS = 40; // between two pages painted ahead
const MIN_SCALE = 0.25;
const MAX_SCALE = 5;
const ZOOM_STEPS = [0.5, 0.67, 0.8, 1, 1.25, 1.5, 1.75, 2, 2.5, 3, 4];

const clamp = (value, lo, hi) => Math.min(hi, Math.max(lo, value));

// Letters and digits, with internal hyphens and apostrophes: "well-being",
// "don't", "R^2" splits, which is what we want for matching.
const WORD_RE = /[\p{L}\p{N}][\p{L}\p{N}'\u2019-]*/gu;

export class PdfViewer {
  constructor({
    container,
    viewerEl,
    onPageChange = () => {},
    onRender = () => {},
    onBeforeJump = () => {},
  }) {
    this.container = container;
    this.viewerEl = viewerEl;
    this.onPageChange = onPageChange;
    this.onRender = onRender;
    // Called just before the viewer moves itself, while the old position can
    // still be read: what the back arrow remembers.
    this.onBeforeJump = onBeforeJump;

    this.doc = null;
    this.pages = [];
    this.scale = 1.25;
    this.fitWidth = true;
    this.currentPage = 1;

    this._scheduled = false;
    const schedule = () => {
      if (this._scheduled) return;
      this._scheduled = true;
      requestAnimationFrame(() => {
        this._scheduled = false;
        this._updateCurrentPage();
        if (!this._fast) this._renderVisible();
      });
    };
    // How fast the view is moving, from one scroll event to the next.
    this._fast = false;
    this._settle = null;
    let last = { top: this.container.scrollTop, time: performance.now() };
    this.container.addEventListener('scroll', () => {
      const now = performance.now();
      const top = this.container.scrollTop;
      const elapsed = Math.max(1, now - last.time);
      const speed = (Math.abs(top - last.top) / elapsed) * 1000;
      last = { top, time: now };
      const fast = speed > FAST_SCROLL_HEIGHTS_PER_S * Math.max(200, this.container.clientHeight);
      if (fast && !this._fast) this._pausePainting();
      this._fast = fast;
      clearTimeout(this._settle);
      this._settle = setTimeout(() => {
        // Come to rest: what is in the window, then what is around it.
        this._fast = false;
        this._renderVisible();
        this._paintAhead();
      }, SETTLE_MS);
    }, { passive: true });
    this.container.addEventListener('scroll', schedule, { passive: true });
    window.addEventListener('resize', () => {
      if (this.fitWidth) this.setFitWidth();
      else schedule();
    });
  }

  get pageCount() {
    return this.doc ? this.doc.numPages : 0;
  }

  /**
   * Load (or reload) a PDF from `url`, replacing whatever is displayed.
   *
   * A rebuild replaces the document under someone who is reading it, so the
   * new one is made ready out of sight and put in place in one step: the
   * pages that will be in view are painted before they are shown, at the
   * place `state` names (see getViewState), and what is drawn over the old
   * pages rides across until it is drawn again. Emptying the viewer first,
   * then filling it, showed as a blink: grey, then white pages, then text.
   */
  async load(url, { state = null } = {}) {
    const token = (this._loading = (this._loading || 0) + 1);
    const doc = await pdfjsLib.getDocument({ url, isEvalSupported: false }).promise;
    const loaded = await Promise.all(
      Array.from({ length: doc.numPages }, (_, index) => doc.getPage(index + 1))
    );
    if (token !== this._loading) {
      // A newer build arrived while this one was being read: that one is shown.
      doc.destroy().catch(() => {});
      return;
    }

    const fresh = loaded.map((page, index) => {
      const el = document.createElement('div');
      el.className = 'page';
      el.dataset.pageNumber = String(index + 1);
      return { num: index + 1, page, el, viewport: null, rendered: false, task: null, textLayer: null, standin: null, dressed: false, pixels: 0, ahead: false };
    });
    if (state) {
      this.fitWidth = state.fitWidth;
      if (!state.fitWidth) this.scale = clamp(state.scale, MIN_SCALE, MAX_SCALE);
    }
    if (this.fitWidth) this._computeFitScale(fresh[0]);
    for (const entry of fresh) this._sizePage(entry);

    // Painted while still out of sight: the page being read, and the ones
    // either side that share the window with it.
    const at = clamp(state?.page ?? 1, 1, Math.max(1, fresh.length));
    const ahead = fresh.slice(Math.max(0, at - 2), at + 2);
    await Promise.all(ahead.map((entry) => this._paintPage(entry).catch(() => false)));
    if (token !== this._loading) {
      for (const entry of fresh) entry.task?.cancel();
      doc.destroy().catch(() => {});
      return;
    }

    // From here to the end nothing is awaited, so the browser draws the old
    // document or the new one, and nothing in between.
    const previous = this.doc;
    const outgoing = this.pages;
    for (const old of outgoing) {
      old.task?.cancel();
      old.textLayer?.cancel?.();
      const heir = fresh[old.num - 1];
      if (!heir) continue;
      if (old.standin && !heir.standin) {
        // Yesterday's picture of the same page, until today's is made.
        heir.standin = old.standin;
        heir.el.prepend(old.standin);
      }
      for (const child of [...old.el.children]) {
        // The page itself is the new one's; everything laid over it is kept.
        if (child.tagName === 'CANVAS' || child.matches('.textLayer, .linkLayer')) continue;
        heir.el.append(child);
      }
    }
    this.doc = doc;
    this.pages = fresh;
    this.viewerEl.replaceChildren(...fresh.map((entry) => entry.el));
    if (state) {
      this.scrollToPage(state.page, state.offsetRatio);
      this.container.scrollLeft = state.scrollLeft ?? 0;
    } else {
      this._renderVisible();
    }
    for (const entry of ahead) if (entry.rendered) this._dressPage(entry);
    this._updateCurrentPage();
    this.onRender(null);
    if (previous) previous.destroy().catch(() => {});
    this._makeStandins(token).catch(() => {});
    this._paintAhead();
  }

  /** The small picture of each page, nearest the reader first, one at a time
      and between other work: nothing waits for them. */
  async _makeStandins(token) {
    if (this.pages.length > STANDIN_MAX_PAGES) return;
    const pages = this.pages;
    const order = [...pages].sort(
      (a, b) => Math.abs(a.num - this.currentPage) - Math.abs(b.num - this.currentPage)
    );
    const first = pages[0].page.getViewport({ scale: 1 });
    const width = clamp(
      Math.floor(Math.sqrt(STANDIN_BUDGET_PX / (pages.length * (first.height / first.width)))),
      STANDIN_MIN_WIDTH_PX,
      STANDIN_MAX_WIDTH_PX
    );
    for (const entry of order) {
      // Between other work, and never while the view is on the move.
      do {
        await new Promise((resolve) => setTimeout(resolve, this._fast ? SETTLE_MS : 0));
      } while (this._fast);
      if (token !== this._loading || this.pages !== pages) return;
      const unscaled = entry.page.getViewport({ scale: 1 });
      const viewport = entry.page.getViewport({ scale: width / unscaled.width });
      const canvas = document.createElement('canvas');
      canvas.className = 'page-standin';
      canvas.width = Math.floor(viewport.width);
      canvas.height = Math.floor(viewport.height);
      try {
        await entry.page.render({
          canvasContext: canvas.getContext('2d'),
          viewport,
        }).promise;
      } catch {
        continue;
      }
      if (token !== this._loading || this.pages !== pages) return;
      entry.standin?.remove();
      entry.standin = canvas;
      entry.el.prepend(canvas);
    }
  }

  /* ---------------- zoom ---------------- */

  setScale(scale, { fit = false } = {}) {
    const next = clamp(scale, MIN_SCALE, MAX_SCALE);
    if (next === this.scale && fit === this.fitWidth) return;
    const state = this.getViewState();
    this.scale = next;
    this.fitWidth = fit;
    this._applyScale();
    this.scrollToPage(state.page, state.offsetRatio);
  }

  zoomIn() {
    const next = ZOOM_STEPS.find((s) => s > this.scale + 1e-6);
    this.setScale(next ?? this.scale * 1.25);
  }

  zoomOut() {
    const next = [...ZOOM_STEPS].reverse().find((s) => s < this.scale - 1e-6);
    this.setScale(next ?? this.scale / 1.25);
  }

  setFitWidth() {
    const state = this.getViewState();
    this.fitWidth = true;
    this._computeFitScale();
    this._applyScale();
    this.scrollToPage(state.page, state.offsetRatio);
  }

  _computeFitScale(first = this.pages[0]) {
    if (!first) return;
    const unscaled = first.page.getViewport({ scale: 1 });
    const available = this.container.clientWidth - 48;
    this.scale = clamp(available / unscaled.width, MIN_SCALE, MAX_SCALE);
  }

  _sizePage(entry) {
    entry.viewport = entry.page.getViewport({ scale: this.scale });
    const { style } = entry.el;
    style.width = `${Math.floor(entry.viewport.width)}px`;
    style.height = `${Math.floor(entry.viewport.height)}px`;
    // pdf.js sizes text-layer spans from these custom properties.
    style.setProperty('--scale-factor', String(this.scale));
    style.setProperty('--total-scale-factor', String(this.scale));
    style.setProperty('--scale-round-x', '1px');
    style.setProperty('--scale-round-y', '1px');
  }

  _applyScale() {
    for (const entry of this.pages) {
      this._resetPage(entry);
      this._sizePage(entry);
    }
    this._renderVisible();
    this._updateCurrentPage();
    this.onRender(null); // scale changed: anything overlaid needs repositioning
    this._paintAhead();
  }

  /* ---------------- rendering ---------------- */

  _resetPage(entry) {
    entry.task?.cancel();
    entry.task = null;
    entry.textLayer?.cancel?.();
    entry.textLayer = null;
    entry.rendered = false;
    entry.dressed = false;
    entry.ahead = false;
    entry.pixels = 0;
    entry.el.replaceChildren();
    // The sheet is bare again, but for its small picture.
    if (entry.standin) entry.el.append(entry.standin);
  }

  _renderVisible() {
    const bounds = this.container.getBoundingClientRect();
    const wanted = [];
    for (const entry of this.pages) {
      const rect = entry.el.getBoundingClientRect();
      const distance = Math.max(bounds.top - rect.bottom, rect.top - bounds.bottom);
      entry.distance = distance;
      if (distance < RENDER_MARGIN_PX) {
        wanted.push(entry);
      } else if (entry.task && !entry.rendered && !entry.ahead) {
        // Passed on the way somewhere else, as when the scrollbar is dragged:
        // its painting would only hold up the page that is being looked at.
        entry.task.cancel();
      }
    }
    // The page in the window first, then its neighbours.
    wanted.sort((a, b) => a.distance - b.distance);
    for (const entry of wanted) {
      // Painted ahead, and now near: its text and what is drawn over it.
      if (entry.rendered && !entry.dressed) this._dressPage(entry);
      else this._renderPage(entry, { arriving: true });
    }
    this._trimSharp();
  }

  /** Give up the sharp pages furthest from the reader, once there are more
      of them than the budget allows. Never one that is in or near the window. */
  _trimSharp() {
    const kept = this.pages.filter((entry) => entry.rendered);
    let total = kept.reduce((sum, entry) => sum + entry.pixels, 0);
    if (total <= SHARP_BUDGET_PX) return;
    kept.sort((a, b) => b.distance - a.distance);
    for (const entry of kept) {
      if (total <= SHARP_BUDGET_PX || entry.distance < RENDER_MARGIN_PX) break;
      total -= entry.pixels;
      this._resetPage(entry);
    }
  }

  /** Stop the pages being painted: the view has started to move fast. */
  _pausePainting() {
    for (const entry of this.pages) {
      if (entry.task && !entry.rendered) entry.task.cancel();
    }
  }

  /**
   * Paint the pages around the reader while nothing else is happening, the
   * nearest first, one at a time, for as long as the budget has room. So the
   * next drag of the scrollbar lands, most often, on a page that is ready.
   */
  _paintAhead() {
    if (this._aheadTimer) return;
    const step = async () => {
      this._aheadTimer = null;
      // Nor for a viewer that is not on the screen (the Peek tab, closed).
      if (this._fast || !this.pages.length || !this.container.clientHeight) return;
      // Something in or near the window is still being painted: that first.
      if (this.pages.some((entry) => entry.task && !entry.ahead)) return again();
      const bounds = this.container.getBoundingClientRect();
      let next = null;
      let total = 0;
      for (const entry of this.pages) {
        const rect = entry.el.getBoundingClientRect();
        entry.distance = Math.max(bounds.top - rect.bottom, rect.top - bounds.bottom);
        total += entry.pixels;
        if (!entry.rendered && !entry.task && entry.viewport
          && (!next || entry.distance < next.distance)) next = entry;
      }
      if (!next) return;
      const dpr = Math.min(window.devicePixelRatio || 1, MAX_DPR);
      const cost = Math.floor(next.viewport.width * dpr) * Math.floor(next.viewport.height * dpr);
      if (total + cost > SHARP_BUDGET_PX) return;
      const pages = this.pages;
      next.ahead = true;
      const done = await this._paintPage(next).catch(() => false);
      next.ahead = false;
      if (this.pages !== pages) return;
      if (done && next.distance < RENDER_MARGIN_PX) this._dressPage(next);
      again();
    };
    const again = () => {
      if (!this._aheadTimer) this._aheadTimer = setTimeout(step, AHEAD_PAUSE_MS);
    };
    again();
  }

  async _renderPage(entry, { arriving = false } = {}) {
    if (await this._paintPage(entry, { arriving })) this._dressPage(entry);
  }

  /** The page's picture, on a canvas in its element. Whether it was drawn now. */
  async _paintPage(entry, { arriving = false } = {}) {
    if (entry.rendered || entry.task || !entry.viewport) return false;
    const { viewport } = entry;
    const dpr = Math.min(window.devicePixelRatio || 1, MAX_DPR);

    const canvas = document.createElement('canvas');
    canvas.width = Math.floor(viewport.width * dpr);
    canvas.height = Math.floor(viewport.height * dpr);
    canvas.style.width = `${Math.floor(viewport.width)}px`;
    canvas.style.height = `${Math.floor(viewport.height)}px`;
    // Not on the page yet: a canvas is painted piece by piece, and is put
    // there once whole. And one with transparency, which pdf.js then paints
    // white: a canvas made without it is black until its first picture
    // reaches the screen, and showed as a dark flash.

    const task = entry.page.render({
      canvasContext: canvas.getContext('2d'),
      viewport,
      transform: dpr === 1 ? null : [dpr, 0, 0, dpr, 0, 0],
    });
    entry.task = task;
    try {
      await task.promise;
    } catch (err) {
      if (err?.name !== 'RenderingCancelledException') throw err;
      return false;
    } finally {
      if (entry.task === task) entry.task = null;
    }
    entry.rendered = true;
    entry.pixels = canvas.width * canvas.height;
    // Scrolled to before it was ready: it comes up, where it would have popped.
    if (arriving && entry.el.isConnected) canvas.classList.add('arriving');
    // Over its small picture, under everything drawn on the page.
    if (entry.standin?.parentNode === entry.el) entry.standin.after(canvas);
    else entry.el.prepend(canvas);
    return true;
  }

  /** What goes over the picture once it is on the page: its text, its links,
      and whatever the rest of the application draws there. */
  _dressPage(entry) {
    if (entry.dressed) return;
    entry.dressed = true;
    const { viewport } = entry;
    const textDiv = document.createElement('div');
    textDiv.className = 'textLayer';
    entry.el.append(textDiv);
    const textLayer = new pdfjsLib.TextLayer({
      textContentSource: entry.page.streamTextContent(),
      container: textDiv,
      viewport,
    });
    entry.textLayer = textLayer;

    this._drawLinks(entry).catch(() => {});

    // Twice, deliberately. Overlays that only need geometry appear at once;
    // anything that reads the rendered text — matching changed words against
    // the text layer — needs the spans, which do not exist until render()
    // resolves. Drawing is idempotent, so the second pass just refines.
    this.onRender(entry);
    textLayer
      .render()
      .then(() => this.onRender(entry))
      .catch(() => {});
  }

  /* ---------------- links ---------------- */

  /**
   * The document's own links, as `hyperref` wrote them.
   *
   * A `\ref` is a link annotation in the PDF, and clicking one should go where
   * it points — the reason it was typeset as a link. Hand-rolled rather than
   * PDF.js's AnnotationLayer, which wants a whole link-service implementation
   * and brings form widgets along with it; a Link annotation is a rectangle and
   * a destination, and that is all this needs.
   */
  async _drawLinks(entry) {
    if (entry.annotations === undefined) {
      entry.annotations = null; // do not fetch twice while the first is in flight
      entry.annotations = (await entry.page.getAnnotations({ intent: 'display' })).filter(
        (annotation) => annotation.subtype === 'Link' && (annotation.dest || annotation.url)
      );
    }
    // The page can be discarded while the annotations are on their way.
    if (!entry.annotations?.length || !entry.rendered) return;

    const layer = document.createElement('div');
    layer.className = 'linkLayer';

    for (const annotation of entry.annotations) {
      const [x1, y1, x2, y2] = entry.viewport.convertToViewportRectangle(annotation.rect);
      const node = document.createElement('a');
      node.style.left = `${Math.min(x1, x2)}px`;
      node.style.top = `${Math.min(y1, y2)}px`;
      node.style.width = `${Math.abs(x2 - x1)}px`;
      node.style.height = `${Math.abs(y2 - y1)}px`;

      if (annotation.url) {
        // Only the schemes a document has any business linking to. A PDF can
        // carry javascript: and file: URLs, and this viewer serves the user's
        // own project over localhost.
        if (!/^(https?|mailto):/i.test(annotation.url)) continue;
        node.href = annotation.url;
        node.target = '_blank';
        node.rel = 'noopener noreferrer';
        node.title = annotation.url;
      } else {
        node.title = 'Go to where this points';
      }

      node.addEventListener('click', (event) => {
        // Cmd/Ctrl-click attaches the passage and Alt-click opens its source;
        // those belong to texai even when they land on a link.
        if (event.metaKey || event.ctrlKey || event.altKey) {
          event.preventDefault();
          return; // the viewer's own handler sees it bubble
        }
        if (annotation.url) return; // a real href: let the browser have it
        event.preventDefault();
        this.goToDestination(annotation.dest);
      });
      layer.append(node);
    }
    entry.el.append(layer);
  }

  /** Follow an internal destination: the other half of a `\ref`. */
  async goToDestination(dest) {
    if (!this.doc || !dest) return false;
    let target = dest;
    if (typeof target === 'string') {
      try {
        target = await this.doc.getDestination(target);
      } catch {
        return false;
      }
    }
    if (!Array.isArray(target) || !target.length) return false;

    let index;
    try {
      index =
        typeof target[0] === 'object' ? await this.doc.getPageIndex(target[0]) : Number(target[0]);
    } catch {
      return false;
    }
    const entry = this.pages[index];
    if (!entry?.viewport) return false;

    // Destinations name a point in PDF user space, in one of several shapes;
    // the ones that carry a vertical position are worth honouring, and the
    // rest simply mean the top of the page.
    const kind = target[1]?.name;
    let x = 0;
    let y = null;
    if (kind === 'XYZ') {
      x = target[2] ?? 0;
      y = target[3];
    } else if (kind === 'FitH' || kind === 'FitBH') {
      y = target[2];
    }

    const point =
      y == null ? { top: 0, left: 0 } : this._pointOnPage(entry, x, y);
    this.onBeforeJump();
    this.scrollToRect(entry, { top: point.top, left: point.left, width: 0, height: 0 }, {
      // Sitting a destination in the middle of the screen reads as "somewhere
      // near here"; a reader wants the line they asked for at the top, with
      // what follows it below.
      align: 0.22,
    });
    if (y != null) {
      this.flashRect(entry, { left: point.left, top: point.top - 2, width: 240, height: 20 });
    }
    return true;
  }

  _pointOnPage(entry, x, y) {
    const [left, top] = entry.viewport.convertToViewportPoint(x, y);
    return { left: Math.max(0, left), top: Math.max(0, top) };
  }

  /* ---------------- scroll position ---------------- */

  _updateCurrentPage() {
    const bounds = this.container.getBoundingClientRect();
    const middle = bounds.top + bounds.height / 2;

    // The page you are actually looking at is the one under the middle of the
    // viewport, not whichever page has a sliver at the top — otherwise jumping
    // to something on page 4 leaves the indicator reading 3.
    let current = null;
    for (const entry of this.pages) {
      const rect = entry.el.getBoundingClientRect();
      if (rect.top <= middle && rect.bottom >= middle) {
        current = entry.num;
        break;
      }
    }
    if (current === null) {
      // The centre can fall in the gap between two pages.
      for (const entry of this.pages) {
        const rect = entry.el.getBoundingClientRect();
        if (rect.bottom > bounds.top + 1) {
          current = entry.num;
          break;
        }
      }
    }

    if (current !== null && current !== this.currentPage) {
      this.currentPage = current;
      this.onPageChange(current, this.pageCount);
    }
  }

  /** Page + fractional offset within it, enough to restore the view after a reload. */
  getViewState() {
    const bounds = this.container.getBoundingClientRect();
    for (const entry of this.pages) {
      const rect = entry.el.getBoundingClientRect();
      if (rect.bottom > bounds.top + 1) {
        return {
          scale: this.scale,
          fitWidth: this.fitWidth,
          page: entry.num,
          offsetRatio: rect.height ? (bounds.top - rect.top) / rect.height : 0,
          scrollLeft: this.container.scrollLeft,
        };
      }
    }
    return { scale: this.scale, fitWidth: this.fitWidth, page: 1, offsetRatio: 0, scrollLeft: 0 };
  }

  applyViewState(state) {
    if (!state) return;
    this.fitWidth = state.fitWidth;
    if (state.fitWidth) this._computeFitScale();
    else this.scale = clamp(state.scale, MIN_SCALE, MAX_SCALE);
    this._applyScale();
    this.scrollToPage(state.page, state.offsetRatio);
    this.container.scrollLeft = state.scrollLeft ?? 0;
  }

  scrollToPage(pageNumber, offsetRatio = 0) {
    const entry = this.pages[clamp(pageNumber, 1, this.pages.length) - 1];
    if (!entry) return;
    const rect = entry.el.getBoundingClientRect();
    const bounds = this.container.getBoundingClientRect();
    this.container.scrollTop += rect.top - bounds.top + offsetRatio * rect.height;
    this._updateCurrentPage();
    this._renderVisible();
  }

  /* ---------------- coordinates ---------------- */

  pageAtClientPoint(clientX, clientY) {
    for (const entry of this.pages) {
      const rect = entry.el.getBoundingClientRect();
      if (
        clientX >= rect.left &&
        clientX <= rect.right &&
        clientY >= rect.top &&
        clientY <= rect.bottom
      ) {
        return entry;
      }
    }
    return null;
  }

  /**
   * Convert a viewport point to PDF points measured from the page's top-left
   * corner — the convention `synctex edit` uses.
   */
  clientPointToPdf(entry, clientX, clientY) {
    const rect = entry.el.getBoundingClientRect();
    const [x, y] = entry.viewport.convertToPdfPoint(clientX - rect.left, clientY - rect.top);
    const [bx0, by0, bx1, by1] = entry.viewport.viewBox;
    return {
      x: clamp(x - bx0, 0, bx1 - bx0),
      y: clamp(by1 - y, 0, by1 - by0),
    };
  }

  /** Look up a rendered page by its 1-based number. */
  pageEntry(pageNumber) {
    return this.pages[pageNumber - 1] || null;
  }

  /**
   * Convert a PDF-point rectangle (top-left origin, as SyncTeX reports) into
   * CSS pixels inside the page element. The exact inverse of
   * `clientPointToPdf`, so a marker lands on the text a click would have hit.
   */
  pdfRectToPageRect(entry, rect) {
    const [bx0, , , by1] = entry.viewport.viewBox;
    const [x1, y1] = entry.viewport.convertToViewportPoint(rect.x + bx0, by1 - rect.y);
    const [x2, y2] = entry.viewport.convertToViewportPoint(
      rect.x + rect.width + bx0,
      by1 - (rect.y + rect.height)
    );
    return {
      left: Math.min(x1, x2),
      top: Math.min(y1, y2),
      width: Math.abs(x2 - x1),
      height: Math.abs(y2 - y1),
    };
  }

  /**
   * A rectangle in page pixels, re-expressed in the scroll container's content
   * coordinates — where to put an overlay that must outlive the page's own
   * re-renders (which wipe everything drawn on the page) and still scroll with it.
   */
  pageRectToContainer(entry, rect) {
    const pageRect = entry.el.getBoundingClientRect();
    const hostRect = this.container.getBoundingClientRect();
    return {
      left: pageRect.left - hostRect.left + this.container.scrollLeft + rect.left,
      top: pageRect.top - hostRect.top + this.container.scrollTop + rect.top,
      width: rect.width,
      height: rect.height,
    };
  }

  /** The inverse for a client rectangle: PDF points on the page it falls on. */
  clientRectToPdf(entry, rect) {
    const a = this.clientPointToPdf(entry, rect.left, rect.top);
    const b = this.clientPointToPdf(entry, rect.right, rect.bottom);
    return {
      x: Math.min(a.x, b.x),
      y: Math.min(a.y, b.y),
      width: Math.abs(b.x - a.x),
      height: Math.abs(b.y - a.y),
    };
  }

  /**
   * Scroll a PDF-point box into the middle of the view.
   *
   * Page elements are always laid out (they carry their size before they
   * render), so this works even for a page whose canvas has not been drawn yet
   * — rendering follows the scroll. `align` is passed through to `scrollToRect`
   * for callers that want the box near the top rather than centred.
   */
  scrollToBox(pageNumber, box, options = {}) {
    const entry = this.pageEntry(pageNumber);
    if (!entry || !entry.viewport) return false;
    return this.scrollToRect(
      entry,
      box ? this.pdfRectToPageRect(entry, box) : { top: 0, height: 0 },
      options
    );
  }

  /**
   * The same, for a rectangle already in page pixels (a narrowed word, say).
   *
   * `align` is where in the view it lands: 0.5 centres it, which is right when
   * you are being shown a spot, and lower puts it near the top, which is right
   * when you are being taken somewhere to read on.
   */
  scrollToRect(entry, rect, { align = 0.5 } = {}) {
    if (!entry || !entry.viewport) return false;
    const pageRect = entry.el.getBoundingClientRect();
    const bounds = this.container.getBoundingClientRect();
    const delta =
      pageRect.top - bounds.top + rect.top + rect.height / 2 - bounds.height * align;

    this.container.scrollTop += delta;
    this._updateCurrentPage();
    this._renderVisible();
    return true;
  }

  /** Briefly highlight a box, so the eye lands where the view just jumped. */
  flashBox(pageNumber, box) {
    const entry = this.pageEntry(pageNumber);
    if (!entry || !entry.viewport) return;
    this.flashRect(entry, this.pdfRectToPageRect(entry, box));
  }

  flashRect(entry, rect) {
    if (!entry) return;
    const node = document.createElement('div');
    node.className = 'flash';
    node.style.left = `${rect.left}px`;
    node.style.top = `${rect.top}px`;
    node.style.width = `${Math.max(rect.width, 8)}px`;
    node.style.height = `${Math.max(rect.height, 6)}px`;
    entry.el.append(node);
    setTimeout(() => node.remove(), 2400);
  }

  /** Whether a page has its text layer up, which word-narrowing needs. */
  hasTextLayer(pageNumber) {
    const entry = this.pageEntry(pageNumber);
    return !!entry?.el.querySelector('.textLayer span');
  }

  /**
   * The page's text as the reader sees it: one entry per rendered line, top to
   * bottom, with its rectangle in PDF points. Two columns side by side are two
   * lines, not one — a wide gap on a row splits it.
   */
  textLines(entry) {
    const layer = entry?.el.querySelector('.textLayer');
    if (!layer || !entry.viewport) return [];
    const spans = [...layer.querySelectorAll('span')]
      .filter((el) => !el.querySelector('span') && el.textContent.trim())
      .map((el) => ({ text: el.textContent, r: el.getBoundingClientRect() }))
      .filter(({ r }) => r.width > 0 && r.height > 0)
      // Tallest first, so a row is set by its ordinary text and a superscript
      // or a subscript joins the row it leans on.
      .sort((a, b) => b.r.height - a.r.height);

    const rows = [];
    for (const span of spans) {
      const middle = span.r.top + span.r.height / 2;
      const row = rows.find((candidate) => middle > candidate.top && middle < candidate.bottom);
      if (row) row.spans.push(span);
      else rows.push({ top: span.r.top, bottom: span.r.bottom, spans: [span] });
    }
    rows.sort((a, b) => a.top - b.top);

    const lines = [];
    for (const row of rows) {
      row.spans.sort((a, b) => a.r.left - b.r.left);
      // Wider than any space between words, narrower than a column gutter.
      const gap = 1.2 * (row.bottom - row.top);
      let run = [];
      const flush = () => {
        if (!run.length) return;
        const box = {
          left: Math.min(...run.map((s) => s.r.left)),
          top: Math.min(...run.map((s) => s.r.top)),
          right: Math.max(...run.map((s) => s.r.right)),
          bottom: Math.max(...run.map((s) => s.r.bottom)),
        };
        lines.push({ text: run.map((s) => s.text).join(' '), ...this.clientRectToPdf(entry, box) });
        run = [];
      };
      for (const span of row.spans) {
        if (run.length && span.r.left - run[run.length - 1].r.right > gap) flush();
        run.push(span);
      }
      flush();
    }
    return lines;
  }

  /**
   * The word under a point, with the rendered words either side of it.
   *
   * SyncTeX only ever answers with a line, so this is where the extra precision
   * comes from: the text layer knows which word was clicked, and the server
   * matches it back into the source. The neighbours are what tell one "the"
   * from the next.
   */
  wordAtClientPoint(clientX, clientY) {
    const caret = this._caretAt(clientX, clientY);
    if (!caret) return null;
    const { node, offset } = caret;
    if (node.nodeType !== Node.TEXT_NODE) return null;
    const span = node.parentElement;
    if (!span || !span.closest('.textLayer')) return null;

    const text = node.textContent || '';
    const words = [...text.matchAll(WORD_RE)];
    // The caret can land in the space between words; the one just before it is
    // what the user was pointing at.
    let index = words.findIndex((m) => offset >= m.index && offset <= m.index + m[0].length);
    if (index === -1) index = words.findIndex((m) => m.index > offset) - 1;
    if (index < 0) index = words.length - 1;
    const match = words[index];
    if (!match) return null;

    const line = this._renderedLine(span);
    const inLine = line ? [...line.matchAll(WORD_RE)].map((m) => m[0]) : [];
    // Locate the word within the whole rendered line so the context spans
    // whatever the text layer happened to split into separate elements.
    const before = words.slice(Math.max(0, index - 3), index).map((m) => m[0]);
    const after = words.slice(index + 1, index + 4).map((m) => m[0]);

    if ((!before.length || !after.length) && inLine.length) {
      const at = this._indexInLine(inLine, match[0], before, after);
      if (at !== -1) {
        return {
          word: match[0],
          before: inLine.slice(Math.max(0, at - 3), at),
          after: inLine.slice(at + 1, at + 4),
        };
      }
    }
    return { word: match[0], before, after };
  }

  /** Where a word sits among the words of its rendered line. */
  _indexInLine(words, word, before, after) {
    const spots = [];
    words.forEach((w, i) => w === word && spots.push(i));
    if (spots.length <= 1) return spots[0] ?? -1;
    // Several of the same word on the line: pick the one whose neighbours agree.
    let best = spots[0];
    let bestScore = -1;
    for (const spot of spots) {
      let score = 0;
      before.forEach((w, i) => words[spot - before.length + i] === w && (score += 1));
      after.forEach((w, i) => words[spot + 1 + i] === w && (score += 1));
      if (score > bestScore) {
        bestScore = score;
        best = spot;
      }
    }
    return best;
  }

  /** The text of every span sharing a visual line with this one, left to right. */
  _renderedLine(span) {
    const layer = span.closest('.textLayer');
    if (!layer) return '';
    const rect = span.getBoundingClientRect();
    if (!rect.height) return '';
    const middle = rect.top + rect.height / 2;

    const row = [...layer.querySelectorAll('span')]
      .map((el) => ({ el, r: el.getBoundingClientRect() }))
      .filter(({ r }) => r.height > 0 && Math.abs(r.top + r.height / 2 - middle) < rect.height * 0.6)
      .sort((a, b) => a.r.left - b.r.left);

    return row.map(({ el }) => el.textContent).join(' ');
  }

  /** One caret API or the other, depending on the browser. */
  _caretAt(clientX, clientY) {
    if (document.caretRangeFromPoint) {
      const range = document.caretRangeFromPoint(clientX, clientY);
      return range ? { node: range.startContainer, offset: range.startOffset } : null;
    }
    if (document.caretPositionFromPoint) {
      const position = document.caretPositionFromPoint(clientX, clientY);
      return position ? { node: position.offsetNode, offset: position.offset } : null;
    }
    return null;
  }

  /** The text node and offset drawn under a point, if any text is. */
  caretAt(clientX, clientY) {
    const caret = this._caretAt(clientX, clientY);
    return caret && caret.node?.parentElement?.closest('.textLayer') ? caret : null;
  }

  /**
   * The current text selection inside the viewer, as text plus the midpoint of
   * its bounding box (a stable point to hand to SyncTeX).
   */
  getSelectionInfo() {
    const selection = window.getSelection();
    if (!selection || selection.isCollapsed || selection.rangeCount === 0) return null;
    const range = selection.getRangeAt(0);
    if (!this.viewerEl.contains(range.commonAncestorContainer)) return null;

    const text = selection.toString().trim();
    if (!text) return null;

    const rects = Array.from(range.getClientRects()).filter((r) => r.width > 0 && r.height > 0);
    if (!rects.length) return null;

    const union = rects.reduce(
      (acc, r) => ({
        left: Math.min(acc.left, r.left),
        top: Math.min(acc.top, r.top),
        right: Math.max(acc.right, r.right),
        bottom: Math.max(acc.bottom, r.bottom),
      }),
      { left: Infinity, top: Infinity, right: -Infinity, bottom: -Infinity }
    );

    const candidates = [
      { x: (union.left + union.right) / 2, y: (union.top + union.bottom) / 2 },
      { x: (rects[0].left + rects[0].right) / 2, y: (rects[0].top + rects[0].bottom) / 2 },
    ];
    for (const point of candidates) {
      const entry = this.pageAtClientPoint(point.x, point.y);
      if (entry) return { text, entry, clientX: point.x, clientY: point.y };
    }
    return null;
  }
}

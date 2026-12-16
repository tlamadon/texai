// The ring beside the message box: how full the agent's context is in this
// conversation. A press on it says the figures, and offers to compact.
//
// The agent holds what was said, and what it read to answer, in a context of
// limited size, and every reply costs more to ask for as it fills. Each reply
// ends by saying how much is in use (see AgentSession._note_context). Nothing
// on the page said so, and the only way to shorten a long conversation was to
// start another. Brought over from Litmark.

import { postJSON } from './api.js';

const RADIUS = 6;
const AROUND = 2 * Math.PI * RADIUS;
// Past this much of it the ring says the context is getting full; and nearly full.
const GETTING_FULL = 0.6;
const NEARLY_FULL = 0.85;
// Under this many tokens there is little to put into fewer words: the first
// several thousand are what the agent always carries, which compacting leaves.
const WORTH_COMPACTING = 20000;

const SVG = 'http://www.w3.org/2000/svg';
const el = (tag, className, text) => {
  const node = document.createElement(tag);
  if (className) node.className = className;
  if (text !== undefined) node.textContent = text;
  return node;
};

/** A count of tokens as it is said: 640, 4.2k, 48k, 1M, 1.2M. */
export function tokensSaid(tokens) {
  if (tokens < 1000) return String(Math.max(0, Math.round(tokens)));
  if (tokens < 10000) return `${(tokens / 1000).toFixed(1).replace(/\.0$/, '')}k`;
  if (tokens < 999500) return `${Math.round(tokens / 1000)}k`;
  return `${(tokens / 1000000).toFixed(1).replace(/\.0$/, '')}M`;
}

/** How full a context is, from what a reply said of it; null where it said nothing usable. */
export function contextSize(used) {
  if (!used || !(used.max > 0) || !(used.tokens >= 0)) return null;
  const itself = used.compactsAt > 0 && used.compactsAt <= used.max;
  const full = itself ? used.compactsAt : used.max;
  const fraction = Math.min(1, used.tokens / full);
  const percent = fraction > 0 && fraction < 0.01 ? '<1' : String(Math.round(fraction * 100));
  return {
    tokens: used.tokens,
    full,
    fraction,
    tone: fraction >= NEARLY_FULL ? 'full' : fraction >= GETTING_FULL ? 'warn' : '',
    says: `${tokensSaid(used.tokens)} of ${tokensSaid(full)} tokens · ${percent}%`,
    compactsItself: itself,
  };
}

export class ContextRing {
  constructor(host) {
    this.host = host;
    this.size = null;
    this.busy = false;
    this.open = false;

    this.button = el('button', 'ghost context-ring');
    this.button.type = 'button';
    this.button.setAttribute('aria-haspopup', 'dialog');
    const svg = document.createElementNS(SVG, 'svg');
    svg.setAttribute('viewBox', '0 0 16 16');
    svg.setAttribute('width', '16');
    svg.setAttribute('height', '16');
    svg.setAttribute('aria-hidden', 'true');
    const circle = (className) => {
      const node = document.createElementNS(SVG, 'circle');
      node.setAttribute('class', className);
      node.setAttribute('cx', '8');
      node.setAttribute('cy', '8');
      node.setAttribute('r', String(RADIUS));
      return node;
    };
    this.used = circle('context-used');
    this.used.setAttribute('transform', 'rotate(-90 8 8)');
    svg.append(circle('context-track'), this.used);
    this.button.append(svg);

    this.pop = el('div', 'editor-menu context-menu');
    this.pop.setAttribute('role', 'dialog');
    this.pop.setAttribute('aria-label', 'The agent’s context');
    this.pop.hidden = true;
    host.append(this.button, this.pop);

    this.button.addEventListener('click', () => this.toggle(!this.open));
    // Click-away and Escape close it, as any menu does.
    document.addEventListener('mousedown', (event) => {
      if (this.open && !host.contains(event.target)) this.toggle(false);
    });
    document.addEventListener('keydown', (event) => {
      if (event.key === 'Escape' && this.open) this.toggle(false);
    });
    this._render();
  }

  /** What the last reply said of the context; null for a conversation that has said nothing. */
  set(used) {
    this.size = contextSize(used);
    this._render();
  }

  setBusy(busy) {
    this.busy = busy;
    if (this.open) this._renderMenu();
  }

  toggle(open) {
    this.open = open && Boolean(this.size);
    this.pop.hidden = !this.open;
    this.button.setAttribute('aria-expanded', String(this.open));
    this.button.classList.toggle('on', this.open);
    if (this.open) this._renderMenu();
  }

  _render() {
    const { size } = this;
    // No figure, no ring.
    this.host.hidden = !size;
    if (!size) {
      this.toggle(false);
      return;
    }
    // An arc that can be seen as soon as there is anything in the context at all.
    const shown = size.fraction > 0 ? Math.max(size.fraction, 0.04) : 0;
    this.used.setAttribute('stroke-dasharray', `${(shown * AROUND).toFixed(2)} ${AROUND.toFixed(2)}`);
    this.button.dataset.tone = size.tone || 'ok';
    this.button.title = `Context: ${size.says}. Press to compact the conversation.`;
    this.button.setAttribute('aria-label', `The agent’s context in this conversation: ${size.says}`);
    if (this.open) this._renderMenu();
  }

  _renderMenu(problem = '') {
    const { size } = this;
    if (!size) return;
    const about = (text) => el('p', 'context-about', text);
    const compact = el('button', 'secondary context-compact',
      this.busy ? 'The agent is at work' : 'Compact now');
    compact.type = 'button';
    compact.disabled = this.busy;
    compact.addEventListener('click', async () => {
      compact.disabled = true;
      compact.textContent = 'Asking…';
      try {
        await postJSON('api/compact', {});
        this.toggle(false);
      } catch (err) {
        this._renderMenu(err.message || 'The conversation could not be compacted.');
      }
    });
    const nodes = [
      el('div', 'menu-label', 'Context'),
      el('p', 'context-says', size.says),
      about(
        'What the agent holds of this conversation: what was said, and what it read to answer.'
          + (size.compactsItself
            ? ' When it fills, the agent compacts it by itself.'
            : ' When it fills, the oldest of it is lost.')
      ),
      about(
        'Compacting has the agent put it into a summary now. Replies after that have more room '
          + 'and cost less; the conversation here stays as it is, and the source is read again '
          + 'as it is needed. It takes about a minute, and is a request to the model like any other.'
      ),
    ];
    if (size.tokens < WORTH_COMPACTING) {
      nodes.push(about('There is little in it yet: most of this is what the agent always carries.'));
    }
    if (problem) {
      const said = el('p', 'context-problem', problem);
      said.setAttribute('role', 'alert');
      nodes.push(said);
    }
    const actions = el('p', 'context-actions');
    actions.append(compact);
    this.pop.replaceChildren(...nodes, actions);
  }
}

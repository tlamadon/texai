// What is waiting for the author, in one list at the head of the side panel.
//
// It was said in five places, each in its own way: a count on the Pending
// button, blue slips in the margin, badges on the git pill, a note that came
// and went, a question in the chat. After a pull that met the author's own
// lines, three of them spoke at once. Each of those is still where it is
// done; this is the one place that says all of what there is to do, and takes
// you to it. The button that opens the panel carries the count, so it is
// known with the panel shut.
//
// It decides nothing and holds nothing: it reads what the page already knows
// (the changes pending, the notes, where git stands, what the agent has
// asked) and draws again when that has changed.

const el = (tag, className, text) => {
  const node = document.createElement(tag);
  if (className) node.className = className;
  if (text !== undefined) node.textContent = text;
  return node;
};

const plural = (n, one, many) => `${n} ${n === 1 ? one : many}`;

export class Waiting {
  /**
   * `read` returns what there is, as the page knows it now:
   * `{ changes, proposals: [{file, line, count, item}], behind, upstream,
   *    sync, conflicted, asks }`. `go` is what a row does.
   */
  constructor({ host, toggle, read, go }) {
    this.host = host;
    this.toggle = toggle;
    this.read = read;
    this.go = go;
    this.badge = el('span', 'waiting-count');
    this.badge.hidden = true;
    toggle.append(this.badge);
    this.drawn = '';
    this.count = 0;
  }

  _rows() {
    const now = this.read();
    const rows = [];
    if (now.asks) {
      rows.push({ kind: 'ask', text: 'The agent is asking for your leave', act: 'Answer', run: () => this.go.chat() });
    }
    if (now.conflicted) {
      rows.push({ kind: 'conflict', text: 'Git has files in conflict', act: 'Open git', run: () => this.go.git() });
    }
    if (now.changes) {
      rows.push({
        kind: 'changes',
        text: `${plural(now.changes, 'change', 'changes')} of the agent’s to accept or reject`,
        act: 'Show',
        run: () => this.go.changes(),
      });
    }
    for (const proposal of now.proposals) {
      rows.push({
        kind: 'proposal',
        text: `A choice of ${plural(proposal.count, 'version', 'versions')}`,
        where: `${proposal.file}:${proposal.line}`,
        act: 'Compare',
        run: () => this.go.proposal(proposal),
      });
    }
    // Where the project is kept in step, what is new comes in by itself.
    if (now.behind && now.sync === 'off') {
      rows.push({
        kind: 'behind',
        text: `${plural(now.behind, 'new commit', 'new commits')} on ${now.upstream || 'the remote'}`,
        act: 'Pull',
        run: () => this.go.pull(),
      });
    }
    return rows;
  }

  render() {
    const rows = this._rows();
    const drawn = JSON.stringify(rows.map((row) => [row.kind, row.text, row.where]));
    this.count = rows.length;
    if (drawn === this.drawn) return;
    this.drawn = drawn;

    this.badge.hidden = rows.length === 0;
    this.badge.textContent = String(rows.length);
    this.toggle.classList.toggle('has-waiting', rows.length > 0);

    this.host.hidden = rows.length === 0;
    const list = rows.map((row) => {
      const said = el('span', 'waiting-what', row.text);
      if (row.where) said.append(el('span', 'waiting-where', row.where));
      const button = el('button', `waiting-row ${row.kind}`);
      button.type = 'button';
      button.append(said, el('span', 'waiting-act', row.act));
      button.addEventListener('click', row.run);
      return button;
    });
    const head = el('div', 'outline-head waiting-head');
    head.append(el('span', '', 'Waiting for you'));
    this.host.replaceChildren(head, ...list);
  }
}

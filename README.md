# texai

**Overleaf, but the collaborator is your coding agent — and none of it leaves
your machine.** The compiled PDF on the left, the agent on the right, working on
your actual `.tex` files, on your own disk, syncing to whatever git remote you
already use. No upload, no second copy of your project, no account.

The whole thing is built around one loop: you point at something on the page,
the agent edits the source, texai rebuilds the document, and every change comes
back marked on the page for you to accept or reject.

- **Point at the page and the agent knows exactly where you mean.** Select a
  passage or click a word and it becomes a reference in your next message —
  `sections/model.tex:143:15`, the precise word, not a description of roughly
  where you meant. Attach several, each with its own note. Or ask right there:
  select a sentence, click the ✦ that appears, type *tighten this*, and the
  edit comes back on the page — no chat panel needed. When there is more than
  one good way to say it, the agent offers versions side by side and you click
  the one you want.
- **Review its edits on the page, not in a diff.** Every change is marked inline
  in the PDF, old text struck through and new text beside it. Accept or reject
  them one at a time, across as many turns as you like.
- **The agent drives the view.** It can scroll you to the table it just changed,
  and you can ask it to — *take me to the summary statistics table*.
- **Its work is checked before it reaches you.** texai owns the build: after
  each turn it recompiles, hands any LaTeX errors back to the agent to fix, and
  reverts the whole turn if the document cannot be made to compile. You are
  never left with a broken paper.
- **It only touches your LaTeX.** The agent gets file tools and no shell, and
  looks at the web only with your leave (asked each time by default). And `claude --resume` drops the same session into a real
  terminal when you want the full CLI.
- **Take over by hand whenever you like.** Double-click a word on the page to
  edit its paragraph right there, LaTeX and all. Alt-click opens the LaTeX at
  that spot in a full editor; Cmd/Ctrl-S saves and recompiles, and the page
  reloads where you were. Clicking in the source scrolls the PDF back to it
  (**View → Page follows clicks in the source** turns that off, for writing
  beside a table that should stay in sight; Ctrl/Cmd-click still goes there).
- **Find your way around a long paper.** A contents column beside the page lists
  the whole document — every file it pulls in, its figures and tables by caption,
  its theorems by title — and clicking one scrolls the PDF there. Cmd/Ctrl-P
  jumps to any of them by name, and the paper's own `\ref` links work: click
  *Equation (1)* and the page goes to equation (1).
- **Annotate the paper in the paper.** `%@intent motivation` names what a
  paragraph is for; `%@comment`, `%@todo` or a bare `%@` leaves a note. They are
  ordinary LaTeX comments, so they travel with the source through git, and the
  preview shows them in the page margins beside the text they describe.
- **Say what backs each claim.** `%@src` ties a sentence to a table in the
  paper, a script in the project, or a quoted passage in a PDF under `papers/`.
  The agent checks every quote against the paper before writing it, and a click
  on the page opens the source at the passage.
- **Slides too.** A beamer deck opens like a paper. Each slide's title, bullets
  and paragraphs can be pointed at, sent to the agent, commented on and edited
  in place.
- **Know how far you have drifted from git.** The bar at the top of the window carries the branch,
  how many files are uncommitted, and how many commits you are ahead or behind
  the remote — scoped to your project, even when it is a subdirectory of a
  larger repository.
- **Commit without leaving the page.** The agent reads the diff and writes the
  message; you edit it if you like, then commit, pull or push.
- **Several papers, one address.** `texai serve` stays up and gives each
  document a workspace of its own, with its own conversation, behind a page
  that lists them: one bookmark for every paper, from any browser or a phone.

The bridge that makes all of it work is SyncTeX — a pixel on page 7 becomes
`sections/model.tex:143`, which is what the agent actually needs. SyncTeX stops
at the line; matching the clicked word against the source gets it to
`sections/model.tex:143:15`.

## Quick start

One command on a paper you already have — nothing to install:

```bash
uvx texai /path/to/paper/main.tex --open
```

No paper to hand, or not ready to point an agent at yours? Try it on one of
texai's own:

```bash
uvx texai --demo           # a short paper
uvx texai --demo slides    # a beamer deck
```

Either is copied to a new directory (printed as it starts), built, and opened
in the browser. It is a copy, so edit it as you like.

Name the `.tex`, or the PDF it builds, and texai works out the rest:

- **From a `.tex`**, the PDF is wherever `latexmk` will write it: next to the
  `.tex`, or under the `$out_dir` your `latexmkrc` names, or wherever an existing
  `main.pdf` with its SyncTeX data already sits below it.
- **From a PDF**, the source is the `.tex` with the same name, beside it or a few
  directories up — `build/main.pdf` is built from `../main.tex`.
- **From a directory, or from nothing at all** in the paper's own directory, it
  is the one `.tex` there that opens with `\documentclass` (`main.tex` if there
  are several).
- **The project root** is the narrowest directory holding both, which is usually
  the `.tex`'s own. Everything texai and the agent touch stays inside it.

The PDF does not have to exist yet: texai compiles it, then opens the viewer on
<http://127.0.0.1:8765/>. One that is there but behind is compiled again (see
*Keeping the PDF current*). All it needs is a TeX installation with `latexmk` and
`synctex`. When a guess is wrong, `--root` and `--pdf` override it.

Not sure the machine has what it takes? Ask:

```bash
uvx texai doctor
```

It looks for the three things texai cannot bring along (a TeX installation with
`latexmk`, `synctex`, and the `claude` CLI), and for each one that is missing
prints the command that installs it on the system you are on: macOS, Linux or
Windows. A first run on a machine without TeX prints the same report instead of
a build error.

`uvx` is `uv tool run`: it fetches texai into a throwaway environment, runs it,
and leaves nothing behind. `uv run texai` is the other one — it runs texai from
the project you are standing in, which is what you want in a checkout of *this*
repo (`uv sync` first) and not what you want anywhere else. The two demos are
the `example/` and `example-slides/` directories of this repository.

### On a Mac, as an application

For someone who would rather not open a terminal, each release on GitHub has a
disk image, `texai-X.dmg`. Open it, drag **texai** to Applications, and
double-click it:

- **The first time, macOS refuses.** The application is not signed with an
  Apple Developer certificate, so it has to be allowed once: System Settings →
  Privacy & Security → **Open Anyway**. After that it opens like any other.
- **It asks where your LaTeX documents are**, once, and then shows texai's page
  of workspaces in a window of its own (this is `texai serve` on that folder).
- **Closing the window leaves texai running**, as the agent may be at work: the
  Dock icon brings the window back, and Quit stops texai.
- **What leaves texai opens in your browser:** Claude's sign-in page, a paper
  opened in a tab. Downloads go to Downloads. **View → Open in Browser** shows
  the same page there, which is also where dictation is, since the window's
  WebKit has none.
- **Updating is a button.** When a newer texai is out, **Update** appears beside
  the version on the page. One click restarts texai on the new release and the
  page comes back by itself. If the new release will not start, the one you had
  is started again.

The application is small because it holds no texai: a window, `uv` and a
launcher (`packaging/`), which fetch the release from PyPI on first start, so that first
start needs the internet. TeX and Claude Code still have to be installed;
`texai doctor` says what is missing, and Claude can be signed in from the page.

### On NixOS

The repository is a flake with two things in it. To try texai without
installing anything:

```bash
nix run github:tlamadon/texai -- serve ~/papers
```

And a [home-manager](https://github.com/nix-community/home-manager) module
that runs `texai serve` as a service of your own, started when you log in:

```nix
# flake.nix:  inputs.texai.url = "github:tlamadon/texai";
{
  imports = [ inputs.texai.homeManagerModules.default ];

  services.texai = {
    enable = true;
    directory = "${config.home.homeDirectory}/papers";  # the default
    # allowHosts = [ "mybox.tailnet-name.ts.net" ];     # reached from elsewhere
    # texlive = pkgs.texliveFull;                       # default: texliveMedium
  };
}
```

- **It is the user's service**, so the documents, the access token in
  `~/.config/texai` and the sign-in to Claude are yours. It also puts `texai`
  on your PATH. To serve from boot, before anyone logs in:
  `loginctl enable-linger $USER`.
- **Updating stays a button.** Nix does not build texai. The package is the
  launcher the Mac application uses (`packaging/launcher.sh`), with `uv`, git
  and TeX Live beside it: it fetches the release from PyPI, and **Update** on
  the page starts the next one in its place. So a new texai needs no pin
  bumped and no rebuild; the other side of that is that your configuration
  does not say which texai runs. `~/.local/state/texai/version` does.
- **It runs in an FHS environment**, because what uv downloads is built for an
  ordinary Linux: wheels with compiled parts, and the Claude runtime the agent
  SDK carries. It works with or without `nix-ld`.
- **`claude` has to be there**, as everywhere: texai asks for it by name. One
  installed for your user (`home.packages = [ pkgs.claude-code ]`, which is
  unfree, or Claude's own installer) is found; or name it in
  `services.texai.extraPackages`. Sign in from the page, or put
  `ANTHROPIC_API_KEY` or `CLAUDE_CODE_OAUTH_TOKEN` in a file outside the Nix
  store and name it in `environmentFile`.
- The other options are those of `texai serve`: `port`, `host`, `noToken`,
  `agent`, `model`, `effort`, and `extraArgs` for the rest
  (`nix/home-manager.nix` has them all).

`journalctl --user -u texai` is its console.

### Turning on the agent

The Claude Agent SDK comes with texai, whichever way you run it. The one thing
it cannot bring along is the **`claude` CLI** that the SDK drives — if

```bash
claude --version
```

answers, the chat panel works. Without it the viewer, the SyncTeX bridge and the
selection file all still work, and the panel names the missing piece rather than
failing vaguely.

The agent runs as a normal local Claude Code session and uses whatever
credentials `claude` is already logged in with — your subscription, if that is
how you use Claude Code. No API key needed, and turns count against that
account exactly as they would in the terminal.

(The Agent SDK docs do restrict *redistributing* subscription login: shipping
this to other people who sign in with their own Claude accounts needs approval
from Anthropic, and API-key auth otherwise. That is about distribution, not
about running it yourself.)

### Signing Claude in from the page

That sign-in ends, and renewing it used to mean a terminal on the machine texai
runs on: awkward from a phone, or with `texai serve` left running elsewhere.
The page can now do it:

- **Click the agent's status dot** in the chat header to see where the sign-in
  stands: whose it is, the plan, and when it ends.
- **Sign in** gives two steps: a link to Claude's own sign-in page, which ends
  by showing a code, and a field to paste the code into.
- The panel **comes up by itself** when Claude is not signed in, when the
  sign-in ends within three days, or when a request was refused for it.

Underneath it is Claude Code's own `claude auth status` and `claude auth
login`, run as you would run them: texai passes the link one way and the code
the other. The `claude` program keeps and renews the sign-in itself; texai
never sees or stores the credential. A sign-in made this way is used in place
of an `ANTHROPIC_API_KEY` or token the server was started with, until **Sign
out** (offered only for a sign-in made from the page) gives that back.

### Letting the agent look at the web

Finding what backs a claim usually means looking for a paper. With your leave
Claude can **search the web**, **read a page** it finds, and **download a
paper's PDF** into `papers/` under its bib key, ready for `read_paper` and
`add_source`. The setting is in **Settings** (the sliders at the right of the window's bar),
per project:

- **Ask me first** (the default). The request appears in the chat, saying
  what would leave the machine: the words searched for, the page's address,
  the file a download would write. *Allow for this reply* covers the rest of
  that reply's searches and pages; each download asks for itself; *Always
  allow* switches the project to the next setting.
- **Always allow**: none of them asks.
- **Never**: the agent is told it may not, and says so.

The search is the Claude runtime's own, so the query goes to Anthropic's
search and nothing is fetched from your machine. Pages and papers are fetched
by texai, narrowly: `http`/`https` only, only hosts on the public internet
(never this machine, your local network or your tailnet), checked on the
connection actually made and at each redirect. A page is handed to the agent
as text marked as material to read, not instructions. Codex keeps to the
project.

### Letting the agent run git

The agent has no shell, but it can be given git, and only git: to say what a
co-author changed last week or who wrote a line, and, when you ask, to commit
in two commits, undo a merge or put a file back. The setting is in
**Settings**, per project, beside the one for the web:

- **Ask me first** (the default). Reading the repository (`status`, `log`,
  `diff`, `show`, `blame`) is never asked for: it is what you can see
  yourself. A command that changes it appears in the chat in full, before it
  runs. *Allow for this reply* covers that reply's other commands; *Always
  allow* switches the project to the next setting.
- **Always allow**: commits, merges, pulls and pushes run without asking.
- **Never**: the agent runs no git command, and says so.

Whatever the setting, **what cannot be taken back is asked for every time**:
`reset --hard`, `clean`, a forced push, deleting a branch, discarding changes
to a file.

It is git and nothing more. Commands are run without a shell, in the project,
with prompting off. Only the ordinary ones are let through, so an alias in
your git configuration is not a way to another program, and neither are the
options by which git runs one (`--exec`, `--upload-pack`) or `git config`.
The agent is told not to commit, pull or push unless you ask. Codex runs its
own commands in its sandbox, and is not given this.

### Using Codex instead

texai can drive OpenAI's Codex instead of Claude. Its SDK is an optional extra,
because it carries its own Codex runtime (a few hundred MB):

```bash
uvx 'texai[codex]' main.tex --agent codex
```

It uses whatever `codex login` already set up, ChatGPT sign-in or API key.
Everything else works the same: the chat panel, the inline changes, revert,
`show_in_pdf`, commit messages, switching conversations. **Copy terminal
command** gives `codex resume <id>` instead of `claude --resume`. `--model` is passed through, so `--model gpt-5.4`
picks the Codex model.

One thing is looser (see [Safety](#safety)): Codex has no files-only mode, so it
reads with shell commands and edits with patches, in Codex's own sandbox.

### Keeping it around

`uvx` re-resolves every so often. Once texai has earned a place on your PATH:

```bash
uv tool install texai        # then just: texai main.tex
pip install texai            # or the pip equivalent
```

Either way the agent SDK comes with it. The one piece neither can install is the
`claude` CLI above.

(`pip install "texai[agent]"` still works. The extra is empty now that the SDK
is a plain dependency, and is kept only so the 0.1.0 install line does not
break.)

## The window

One bar runs the width of the window and is about the project: its name, where
it stands with git, how much of it is on screen, and **Settings**. Under it,
each pane has a bar of its own for what acts on it: the page's has the side
panel, the pages, the zoom, ✦, **Pick**, **Pending** and **View**; the
conversation's has its tabs and which conversation it is.

- **How much is on screen** is one menu, from the least to the most: **Page**
  alone; **Page and chat**; **Page and source**; and **All three**, with the
  source and the chat side by side (in a window wide enough for it). The
  button says which one the window is in, and what you choose is how it opens
  next time. **Cmd/Ctrl-\\** puts what is beside the page away and brings it
  back.
- **Settings** holds everything that is set once, in one place: the model and
  effort; what the agent may do (the web, git); whether its changes are
  accepted as they land; how the page and the source follow each other;
  keeping in step with the remote; and what the project is built with. The
  **View** menu is left with what is drawn over the page, and the button
  under the message box with the model.
- **The side panel** (`≡` on the page's bar) starts with **what is waiting for
  you**, where there is anything: a question the agent has asked, its changes
  to accept or reject, a choice between versions of a passage, new commits to
  pull, files in conflict. Each row takes you to it, and the button carries
  the count while the panel is shut. Under that are the document's contents,
  and its files, which open in the source.
- **The ring beside the message box** says how full the agent's context is,
  once a reply has said: grey, amber past 60%, red past 85%. A press gives the
  figures and offers to **compact** the conversation: the agent puts what it
  holds into a summary, so later replies have room and cost less. What is
  written in the chat is untouched. It takes about a minute, and is a request
  to the model like any other.

## The loop

1. **Attach.** Cmd-click (macOS) / Ctrl-click a passage. It becomes a chip on
   the composer with its `file:line` and, if you selected text first, the
   rendered text. Each chip takes its own note, so you can mark up several
   passages and send them as one batch.
2. **Send.** The chips plus your message become one prompt.
3. **Edit.** The agent reads and edits the source. Its text, tool calls and
   thinking show up live in the panel.
4. **Build.** `texai` compiles — not the agent. If the build breaks, the
   errors go back to the agent and it tries again (up to three attempts).
5. **See it.** On success the viewer reloads the rebuilt PDF, keeping your page,
   zoom and scroll position. The turn shows which files changed, with a diff you
   can expand and a **Revert** button.

If the document still does not compile after the retries, the whole turn is
rolled back. A half-applied batch on top of a broken document is worse than
nothing.

Turns that only answer a question — no file changed — skip the build entirely.

### Asking from the page

For a request about one passage, there is a shorter way round. Select the text
in the PDF and a **✦** appears just above the end of the selection; click it, or
press **Cmd/Ctrl-K**, and a box opens under the passage. Type the request and
press **Enter**.

![Three versions of a selected sentence, side by side under the passage](https://raw.githubusercontent.com/tlamadon/texai/main/docs/screenshots/versions.png)

*A selected sentence, asked for with ×3: three versions to pick from, showing only the sentence that changes.*

```
select "Page breaks are where a naive line-based mapping tends to go wrong"
  ✦  →  "Make this sentence shorter and punchier."  →  Enter
```

It is the same turn a chip with a note would send, so it shows in the chat as
usual, and it works with the panel put away. While the agent works the passage
pulses and the box shows what it is doing, with a **Stop** button. When it is
done:

- **It edited something** — the box closes and the change appears as a marker on
  the rebuilt page, ready to accept or reject, even if *Pending* was off.
- **It offered versions** — the box widens and shows them side by side, the
  words each one changes highlighted. Click one, or press its number, and texai
  puts it in place itself — no second agent call — then rebuilds, and it comes
  back as a change marker like any other edit. Picking another one later swaps
  it in for the first.
- **It only answered** — *is this sentence clear?* — the answer stays in the box
  until **Esc**, with **Open in chat** for the whole turn.

The small **auto · best · ×3 · ask** switch in the box says what you want
back. *auto* leaves it to the agent, which offers versions only when a request
has more than one good answer (*a better title*, *tighten this*) and edits
directly otherwise; *best* asks for one edit, made directly; *×3* asks for three
versions to pick from; *ask* is a question about the passage, answered in the
box with nothing edited (an edit that comes back anyway is not applied). The
switch keeps its setting from one request to the next. The versions also stay in the turn's chat card, so you can still pick one
after closing the box.

Beside the ✦ and the comment button there is a third, **+**: it puts the
selected passage on the chat's next message, as a Cmd/Ctrl-click does, for a
request that takes more words or more passages than the box on the page.

While the agent is at work on something, the ✦ and the comment button are
there but greyed, and say so: they wait for it to finish. The **+** stays
live, so the next request can be put together in the meantime.

Offering costs nothing: the file is untouched until you pick. To decide later
instead, **Keep as proposal** under the versions writes them into the source as
`%@propose` lines above the passage (see *Proposals*). From there they outlast
the session: a card in the margin opens them again tomorrow, or on a
co-author's machine.

A request made this way usually does not go through the agent at all. The
passage, its line numbers and the lines around it are sent to a **quick
editor**: a separate read-only Claude session that answers with the new text in
one model call, which texai then writes. That takes a few seconds where the
agent's find-read-edit-report takes several calls. Anything that needs more
than rewriting the passage (other places, other files, a new table) it hands to
the agent, and the turn around it is the same either way: snapshot, build,
revert, review. `--no-quick` sends everything to the agent; with Codex there is
no quick editor.

Closing the box does not stop the agent; the turn finishes in the chat either
way. One request runs at a time, so the ✦ stays away while the agent is busy.

### Asking about the whole document

Some requests have no passage: proofread everything, check that the notation is
consistent, say what a referee would. The **✦ in the toolbar** is for those. It
opens a box to type the request in, with a few common ones that fill it in
(**Proofread**, **Check consistency**, **Tighten the prose**, **Read as a
referee**, **Summarise**) to send as they are or adjust first. **Enter** sends
it to the agent as a message with nothing attached, exactly as the chat
composer would, and the chat panel opens on the turn. The ones that only read
say "do not edit" in their text, so nothing is rewritten by surprise.

### Picking instead of selecting

Dragging across exactly the right words is fiddly with a mouse and worse with a
finger. **Pick** in the toolbar points the way a browser's inspector does:
whatever is under the pointer lights up, and a click takes it.

- **On a paper** the first click takes the **sentence**: from the full stop
  before it to its own, read off the page's text, so it is exact however the
  source wraps its lines. Click the same sentence again and it widens to its
  **paragraph**.
- **On a slide** it takes the block (see *Slides*), and widens to the slide.
- What is picked gets the same offer a selection does: ✦ to ask, the bubble to
  comment, ✎ to edit it in place. Cmd/Ctrl-click sends it to the composer,
  Alt-click opens it in the source.
- It stays on until you click *Pick* again or press Esc. With it off, the page
  selects text as before.

A picked sentence reaches the agent as lines of the source plus its own words.
In a paper written one sentence a line those lines are the sentence. In one
wrapped at a column a sentence has no lines of its own, so it travels as its
paragraph's lines with the sentence quoted, which is how a selection travels
too. A comment goes on the line that was pointed at.

### On a phone or a tablet

The page works by touch, and in a window too narrow for two panes:

- **Pick is on to start with**, since there is no pointer to hover with: a tap
  picks the sentence or the block under it.
- **What can be done with a pick is a bar along the bottom**, with names and
  thumb-sized buttons: Ask, Comment, Edit, Wider, + Message (onto the
  composer) and Source. The last three are what a second click and the
  modifier keys do on a desktop. A long-press selection gets the same bar.
- **One column** in a window under about 1000px wide, which is an iPad held
  upright as well as a phone: the page has the whole width. The chat, source
  and peek panel comes over it when asked for, with a × to go back. On a
  tablet it slides in from the right and leaves the page showing beside it; on
  a phone it covers the page. Wider than that, an iPad on its side included,
  the two sit side by side as on a desktop.
- Anchors, note bubbles and microphones are sized to be pressed, and nothing
  waits to be hovered. Pinch to zoom.

By default texai listens on `127.0.0.1` only, which no other device can reach.
To open it from a phone or a tablet, start it on an address they can reach,
such as the machine's Tailscale address:

```bash
uvx texai main.tex --host 100.101.102.103
```

The viewer link it prints then ends in `?token=…`. Open that link on the other
device: the first load keeps the token in a cookie and takes it out of the
address, and requests without it are refused. Three things to know:

- **`--host` takes an IP address this machine has.** One given, texai is
  reachable there and no longer on `127.0.0.1`; `0.0.0.0` means every
  interface, the local network included.
- **Names have to be named.** To use the machine's name instead of its number
  (`mybox.tailnet.ts.net`), add `--allow-host mybox.tailnet.ts.net`; requests
  addressed to any other name are refused.
- **`--no-token` drops the token**, for a network you trust as it is. Whoever
  can reach the address can then have the agent edit the project.

This is plain HTTP, so dictation, which browsers allow only on HTTPS, stays
unavailable on the other device.

For more than one sitting, or more than one document, `texai serve` is the
better fit: one address that stays the same, a token asked for once on each
device, and HTTPS behind `tailscale serve` (see *Several documents, one
address*).

### Saying it instead

Wherever there is something to type into, there is a microphone beside the
button that sends it: the composer, the box that asks about a passage, a
comment, and the editor that opens on the page. Press it and speak; the words
go in at the caret as they are heard, provisional ones first and the settled
ones in their place. Press it again, or **Esc**, to stop. Sending stops it too,
and what was said so far is what is sent.

It types and nothing more: what you dictate is yours to correct before it goes
anywhere, and in the editor it goes in as plain text, so say the words and type
the LaTeX.

This is the browser's own speech recognition, not something texai runs, which
decides two things. A browser without it (Firefox, at the time of writing)
shows no microphone. And it decides where your voice goes: Chrome and Edge send
the audio to their vendor's servers to be transcribed, and Safari uses Apple's.
That is the one place something of yours leaves the machine other than through
the agent. Nothing is captured before the button is pressed or after it is
released, and the button is red for as long as it is listening.

### Keeping the PDF current

texai rebuilds after everything it does to the source itself. It also notices
when the PDF falls behind for a reason of someone else's:

- **At startup**, if any source is newer than the PDF (you edited elsewhere,
  pulled, or last compiled yesterday), it compiles before showing anything.
- **While it runs**, a source changed on disk by anything else, an outside
  editor, `git pull`, another agent, is picked up within a couple of seconds
  and rebuilt. It waits for a turn or a build in progress to finish first.
- **SyncTeX data** is checked as well. A PDF with none, or one compiled again
  elsewhere without `-synctex` so that the data beside it is from an older
  build, is rebuilt, since every click on the page goes through that data.
  `latexmk` would call such a PDF up to date, so it is run with `-g`.

A change is acted on once. If the build it sets off fails, the old PDF stays on
screen with the errors in the chat, and nothing is retried until a source
changes again. The check goes by modification times, so a `.tex` in the project
that the document never reads counts too, at the cost of one build that finds
nothing to do. `annotations.jsonl` is not part of the build and never sets one
off. With a `--build-cmd` of your own, texai cannot force a rebuild for missing
SyncTeX data; it runs the command once and then warns.

### What the console says

The browser has the whole story; the terminal you started texai in gets the
short version. A compile is the slowest thing here and the only one that starts
without you asking directly — after a turn, after a save — so each one says when
it began and how it went. Pressing Ctrl-C answers immediately, and says what is
holding the exit up rather than appearing to hang; pressing it again stops
waiting.

```
texai: building — main.tex is newer than main.pdf…
texai: built in 2.1s
texai: building — your save…
texai: built in 1.8s
texai: building — the agent's edits…
texai: built in 1.6s
texai: t0004 applied (quick) in 3.3s — build 1.6s
texai: build failed in 1.2s (exit 12) — ! Undefined control sequence. (line 3)
texai: interrupt received — stopping (waiting: a build has been running for 4s). Ctrl-C again to stop at once.
texai: stopped.
```

Each turn ends with one line saying how it went and where the time was spent;
the same breakdown is appended to `.texai/timings.jsonl`.

Every line is flushed as it is written, because that output is usually a log
file: agents start texai with stdout redirected, and a block-buffered pipe would
hold the lot back until the process ended.

### Inline changes on the page

Toggle **Pending** in the toolbar (off by default, remembered); it counts what is
waiting, `Pending (3)`. After a
turn, every changed region is forward-mapped through `synctex view` — the click
direction run backwards — and drawn as a band over the text it produced. Click
one:

```
sections/model.tex:9
- labour. The elasticity $\alpha$ is the parameter a reader is most likely to
+ labor. The elasticity $\alpha$ is the parameter a reader is most likely to
                                                     [ Accept ]  [ Reject ]
```

Each change also gets a card under it showing what the sentence used to say:

```
sections/model.tex:9          [Accept] [Reject] [Retry] [×3] [x]
  …is the parameter a̶ ̶r̶e̶a̶d̶e̶r̶ ̶i̶s̶ most l̶i̶k̶e̶l̶y̶ ̶t̶o̶ ̶a̶r̶g̶u̶e̶ ̶w̶i̶t̶h̶,̶ which makes…
  …is the parameter most **often contested,** which makes…
```

Only the words that actually differ are struck through (red) or emphasised
(green); the surrounding text is kept, dimmed, for context. Striking a whole
wrapped line when three words changed just makes you hunt for the difference.

A card that has both an old and a new text can be read three ways, chosen on
the card and remembered for all of them: **inline** (the default: one text,
with the removed words struck through where the new ones stand, so nothing is
shown twice), **before / after** (the two texts, as drawn above), and **new
only**.

Clicking a highlight always shows its card, next to the band you clicked. The
card's `x` hides it again, and clicking the highlight brings it back. Nothing
blocks: ignore them and keep working if you would rather.

Two things to know about the card. The removed text **is not in the PDF** —
LaTeX never typeset it, because it was removed — so it is drawn as an
annotation in the browser's font, and math appears as source (`$\alpha$`).
And the card overlays the page, so it covers the lines beneath it until you
collapse it.

### One review, many turns

Changes accumulate. A second turn does not retire the first one's changes —
everything stays pending until you deal with it, and the toolbar counts what is
outstanding (`Pending (3)`). **Accept all** closes the review and starts a fresh
one from the current state.

That works because pending changes are computed against a **session baseline**,
not per turn: one coherent set, recomputed from the baseline every time. Showing
several turns' own diffs at once would be wrong rather than merely unimplemented
— turn 1's changes describe a file turn 2 has since edited, so rejecting an old
one would quietly undo newer work too.

Each turn's badge follows what became of its edits:

| Badge | Meaning |
| --- | --- |
| `applied` | edits landed and compiled, still pending review |
| `accepted` | every change from that turn was accepted |
| `rejected` | its changes are gone from the pending set — rolled back |
| `mixed` | some accepted, others rejected or still pending |
| `answered` | a question; nothing changed |
| `reverted` | the build could not be fixed, so the turn undid itself |

**Reject** rolls back that one change and leaves the rest of the turn alone, so
you can keep three edits out of four from a batch. It is a reconstruction, not a
patch: the file is rebuilt from the session baseline with the rejected region
taken from the old text, then recompiled. Hunk ids are content-derived rather
than positional, so rejecting one does not renumber the others.

**What is reviewed is the text.** A change that leaves the text as it was is
not put to you: a `%@src` added to a sentence, a comment answered, a record's
`%#` marker, versions left as `%@propose`. They change nothing on the page, so
they land as they are written, and a turn that did only that reads `accepted`
at once. When one change does both, rewording a sentence and sourcing the one
above it, the source lands and the rewording waits. Reverting the turn still
undoes all of it.

**Accept** is final. The text is in the source from the moment the turn lands,
so accepting moves nothing there; it takes the change out of the review for
good, by making it part of the baseline. An accepted change does not come back
to be accepted again when a later edit moves it down the file, and it can no
longer be rejected: undoing it is for git, or for the turn's **Revert** in the
chat. Nothing blocks — ignore the markers and keep working if you would rather.

Above the versions, two switches say how to look at them. One lays them out
**side by side**, **stacked**, or **one at a time** with arrows between them.
The other chooses between the **changed part** and the **whole passage**: a
request about a few words is answered with the whole paragraph, because that is
what gets replaced, so by default only the sentences the versions disagree on
are shown, with `…` for the rest. Picking a version still puts the whole
passage in place. Both choices are remembered.

**Fresh versions** is for when the agent offered versions and none will do. The
button sits under the versions, on the page and on the turn's card in the chat:
it sends the request again, listing what was already offered as what not to
offer again, and the new versions arrive in the same place.

**Retry** and **×3** on a change's card do the same after the fact. Both put
back everything still pending from the turn that made the change and send its
request again, with what you turned down quoted as what not to repeat.
**Retry** asks for one new edit; **×3** asks for three versions to pick from.
On a change that is a version you picked, **Retry** puts the original back and
asks for fresh versions. A change nobody asked the agent for (a proposal
settled from the margin) has neither button.

**View → Accept changes automatically** skips the review: each turn's changes
are accepted as they land, and nothing waits on the page. Off by default. What
the turn changed is still on its card in the chat, with **Revert**.

Where it is approximate, honestly:

- Highlights are **word-level where they can be**. SyncTeX only reports the line
  box — the full column width — so the changed words are matched against the
  rendered text layer and highlighted directly. When they cannot be found the
  whole line is banded instead, which happens for changes that are pure LaTeX
  (`$\alpha$` renders as a glyph, not as those characters), for hyphenated
  words split across lines, and for pure deletions, which have no new text to
  point at.
- Every source line of a change is mapped, not just the first, so a rewritten
  paragraph is found wherever it landed. Lines of that span which contain none
  of the changed words are left unmarked — rewrapping moves text between source
  lines, and banding them all would highlight the lines above and below the
  words that actually changed.
- **Deletions** have no place in the new PDF and anchor to the neighbouring line.
- Changes inside math, floats or `tikz` tend to map to the environment's opening
  line — the same weakness the click direction has.
- On a **beamer slide** SyncTeX knows the slide and nothing finer, so a change
  is placed by the block of the source it is in (see *Slides*).

### Moving the view

Any `file:line` in the chat is clickable — a selection you attached, a changed
file, a chip — and the PDF scrolls there with a brief highlight.

The agent can move the view too. One of texai's own tools,
`show_in_pdf(file, line, why)`, lets you ask for things it has to go and find:

> take me to the summary statistics table

It greps the source, locates the caption, calls the tool, and the page scrolls
under you:

```
⏵ Grep  summary statistics in .
  ⎿ sections/data.tex:33: \caption{Summary statistics for the estimation sample…}
⏵ mcp__texai__show_in_pdf  file: sections/data.tex, line: 26
  ⎿ Showing sections/data.tex:26 — the view moved to page 3.
```

The tool only scrolls; it cannot change anything.

Another, `offer_options(file, original, options)`, is how it hands you
versions to pick from (see *Asking from the page*). texai checks that
`original` occurs exactly once in the file, and the agent is told to fix its
quote if not.

The tool changes nothing in the file. Your pick is applied by texai as a plain
replacement of that text, in a turn of its own. If you keep the versions for
later instead, texai writes them above the passage as `%@propose` lines,
widened to whole lines; picking one then puts it in and takes those lines out.

### Two views, one stream

The panel has a **Chat** tab and a **Transcript** tab over the same underlying
stream of entries, so the transcript cannot show something the chat quietly
dropped. (A third tab, **Source**, is the editor — see below.)

- **Chat** — prose in full, everything else as one-line activity: which files
  were touched, whether the build passed, the diff, the revert button, the cost.
  The same step several times running (five Edits of one file) is one line with
  a count, `×5`; the Transcript still has each of them.
- **Transcript** — the session the way a terminal shows it: your prompt, every
  tool call with its arguments, results, thinking markers, build lines, and a
  per-turn rule with status, line counts and cost.

```
──── t0001 ────
› The user marked 1 passage while reading `main.pdf`: …

● I'll read the file around that line first.

⏵ Read  sections/model.tex
  ⎿ 1  \section{Model} (+68 more lines)

⏵ Edit  sections/model.tex
    old_string: labour. The elasticity
    new_string: labor. The elasticity
  ⎿ The file … has been updated successfully.

✓ success · 3 turns · 5.6s · $0.0425

⚙ build  Build succeeded.
──── t0001 applied · 1 file · +1/−1 · $0.0425 ────
```

Full output is kept only for failures — a successful `Read` would otherwise
paste the whole file into the transcript, which is exactly what a terminal does
*not* show you. SDK bookkeeping (init handshakes, token tallies) is filtered.

### Which conversation

Each launch starts a new agent conversation unless you say otherwise, and the
chat header names the one the panel is talking to. Its menu lists every
conversation saved for this project and switches to any of them:

- **Earlier in texai** — the ones texai ran, by the first thing you asked,
  with how many turns each took. `texai --resume` picks up the most recent at
  launch; `texai --resume <id>` a particular one.
- **From Claude Code in a terminal** (or Codex) — conversations started outside
  texai in this directory. Switching takes one over: the agent carries on with
  everything it was told there.
- **Start a new conversation** — the agent forgets; the review does not.

A switch takes effect with the next message, and the chat marks where it
happened, with what was said there before folded underneath. Pending changes
are untouched either way: they are measured from the files, not from what a
conversation remembers. The one limit is that turns run outside texai left no
snapshots, so a conversation taken over from a terminal can be read and carried
on, but its earlier edits cannot be reverted from here.

texai remembers its own conversations in `.texai/sessions.json`. Its side calls
— the quick editor, commit messages — are not saved as conversations, so they
never clutter the list.

### Attaching a real terminal

The panel is not an emulator, and a real terminal is better at being one. Once a
turn has run, **Copy terminal command** in the conversation menu copies:

```bash
claude --resume <session-id>
```

Run that in your project directory and Claude Code picks up the *same*
conversation — full TUI, slash commands, everything. Drive one at a time: the
browser panel and a terminal both writing to one session will confuse both.
Coming back works too: pick the conversation from the menu and texai carries
on where the terminal left off.

### Down to the word

SyncTeX only resolves a point to a *line* — it reports `Column:-1` for every
engine in practice. But the browser knows which word was under the cursor,
because PDF.js draws a text layer over the page, so texai sends that word (and
the words either side of it) and the server matches it back into the source:

```
Cmd-click "elasticity"  →  sections/model.tex:41:15
```

Matching has to cross the gap between what TeX renders and what the source says,
so each source line is projected into roughly what it renders as — dropping
comments and markup, collapsing `\emph{elasticity}` to `elasticity`, `caf\'e` to
`café`, `---` to a dash — while remembering which source column every character
came from. The words either side of the click are what tell the third "the" on a
line from the first, and the search reaches a few lines past the one SyncTeX
named, since a wrapped paragraph puts the word after the line its box started
on.

Not everything renders near where it is written. `\maketitle` typesets a title
pages away from the `\title` line, and a float caption lands wherever the float
lands, so SyncTeX points at the command rather than the words. When nothing
turns up nearby, the search widens to the whole file and accepts only an answer
that cannot be wrong: exactly one occurrence in it. Near the click, proximity
decides; far from it, uniqueness has to.

It also knows when it has lost. A word it cannot find, a word that is only a
substring of a longer one, two equally plausible spots on *different* lines, or
several distant candidates with nothing to choose between them all give no
column at all, and the reference falls back to the line exactly as before. A
wrong line is worse than a missing column.

The precision shows up in four places: the chip reads `file:line:column`, the
agent is told *At the word: "elasticity"* rather than just a line number,
Alt-click opens the editor with that word selected, and the pencil on any chip
does the same for a passage you marked earlier.

### Both directions

Cmd-click goes from the page to the source. Clicking in the **Source** tab goes
back: the PDF scrolls to centre on the words you clicked and flashes them, so
you can see where you are without reading page numbers.

```
click sections/model.tex:40  →  page 2 centres, the phrase there flashes
```

That is `synctex view` rather than `synctex edit`. SyncTeX answers with the
whole rendered line, which is a wide thing to light up when you pointed at one
word in it, so the words around the click are matched against the rendered text
and the highlight narrows to the phrase itself:

```
click sections/model.tex:40 on "objective"
  →  "objective, and differentiating" lights up — 251px of an 851px line
```

Candidates are tried longest first, because a run of words is unmistakable when
it is there and simply absent when a line break, a ligature or a hyphenation ate
it — and then a shorter one still lands. Clicking on markup (`$\alpha$`, a macro
name) narrows to nothing, since none of those characters are on the page, and a
line that produces nothing at all (a comment, `\begin{document}`) does nothing
rather than complaining. Whenever the words cannot be found the whole line is
still highlighted, which is the honest answer rather than no answer.

It is bound to the click, not to the cursor, so typing and arrow keys never yank
the page around while you are writing. Rapid clicks only ever honour the newest,
so a slow answer cannot scroll you back to where you were two clicks ago.

### Scrolling together

Clicking is exact but deliberate: you ask, once, per passage. Reading with both
panes open means asking over and over, so **Sync scroll with source** in Settings ties
them together instead. Scroll the page and the source arrives at whatever is on
screen; scroll the source and the page follows. Off by default, and remembered
between sessions.

```
Sync scroll on, page scrolled to 45%  →  sections/robustness.tex:27, page 3
```

Whichever pane you touch leads, and the other stops listening while it is being
moved — otherwise every answer arrives as the next question and the two chase
each other down the document. What was matched lands near the top of the view
rather than centred, in both directions, so a passage stays under the same part
of the window as you read on.

The mapping is the same `synctex` pair the clicks use, with two allowances for
the looser question. The line at the top of an editor is as often as not blank,
a comment or a `\begin`, so the lookup walks forward to the first line that
rendered something. The top of a page is often a margin or the gap above a
float, so the probe tries a few depths into the view. When neither finds
anything — a full-page figure, the preamble — nothing moves, which beats moving
somewhere wrong.

None of it touches your cursor: the source is scrolled, not typed in, and the
line the page is showing gets a thin rule in the margin rather than the focus. A
file with unsaved edits is never swapped out from under you, so a page showing
some other file simply leaves the buffer where it is.

### Editing it yourself

Not everything is worth a prompt. The **Source** tab is a LaTeX editor over the
same files the agent edits: **Alt-click** any passage in the PDF to open its
source at that line, type, and **Cmd/Ctrl-S** to save. Saving recompiles and the
page reloads where you were.

```
Alt-click "the elasticity of substitution"  →  Source tab, sections/model.tex:41
```

The `file:line` label on a change card opens the same editor at that change, for
when it is faster to fix the agent's work than to describe the fix.

![An edit box open over one sentence of the abstract, with the clicked word selected](https://raw.githubusercontent.com/tlamadon/texai/main/docs/screenshots/inline-edit.png)

*Double-click a word: the sentence opens as LaTeX where it sits, with that word selected.*

For a small fix there is no need to leave the page: **double-click** a word and
an editor opens over its paragraph, set in a serif at the page's size and as
wide as its column, with that word selected. It holds the paragraph's LaTeX —
type `\emph{…}`, `$\alpha_t$` or `\cite{…}` as you would in the source.
**Cmd/Ctrl-Enter** or clicking elsewhere saves that one paragraph and
recompiles; **Esc** cancels. The box stays up until the rebuilt page replaces
the text under it, and if the build fails it stays open with LaTeX's error.

The box opens on as little as will do. A short paragraph opens whole; a long
one (more than five source lines, or 500 characters) opens on the **sentence**
that was clicked, exactly, even where it shares its source lines with its
neighbours. The bar under the box switches between **line**, **sentence** and
**paragraph**, and the choice is kept for the next edit. An edit in progress
stays in the piece it was made in: save or cancel before switching.

To merge a sentence with the one beside it, take the neighbour in: the **↑** on
the box's top edge adds the sentence before, the **↓** under the text the one
after (a source line each, in line scope). **Backspace** at the very start of
the box and **Delete** at the very end do the same, once per press. What has
been typed stays, so this works in the middle of an edit, and **undo** gives
the sentence back. An annotation line counts as a step of its own.

It does not stop at the paragraph: at its edge the next step takes the first
sentence across, from the paragraph before or after, together with the blank
line between them. Delete that blank line and the two paragraphs are one. It
stops at the ends of the document's body.

What the page does not show is folded away, so the box reads like the page:
texai's own annotations (`%@` lines, `%#` markers) and LaTeX comments each
shrink to a small chip, `%@` or `%`, with the text in its tooltip. Nothing is
removed: the folded text is still in the box and saved with it, and deleting
across a chip deletes what it stands for. Click a chip to open that one, or use
the `%@` and `%` buttons in the bar to show or hide each kind everywhere; they
appear only when the passage has something of that kind.

A paragraph is a blank-line-separated block, the same one coloured in the
gutter and the margin. Only that block is written back, and only if it is still
what the box was opened on, so the agent editing elsewhere in the same file
costs you nothing. If the Source tab holds unsaved edits to the same file, save
or revert those first.

With editing on the page, the chat and the source can be put away: **Page** in
the layout menu on the window's bar (or **Cmd/Ctrl-\\**) hides them and gives
the page the whole window. Alt-clicking into the source or attaching a passage
brings the panel back. The coloured paragraph bars in the margin, which pair a
block of the source with what it produced, matter only beside the source, so
they are off until **Paragraph guides** in the View menu switches them on; your
`%@` notes show either way.

When you are stuck mid-sentence, **Ctrl-Space** (or **Alt-\\**, for systems where
Ctrl-Space switches the keyboard layout) asks for a continuation at the caret.
It shows up as faded ghost text: **Tab** takes it, **Esc** or carrying on typing
drops it. Nothing is requested until you ask, so typing never waits on it. It
calls the Anthropic API directly rather than going through the agent, so it
needs `ANTHROPIC_API_KEY` (or an `ant auth login` profile); without one, the
⋮ menu leaves the item out.

### Annotations in the source

Notes about the paper belong in the paper. A comment line that opens with `%@`
is an annotation. TeX skips it like any other comment, and texai shows it
beside the page.

Intent, comments, provenance and edit proposals are all annotations, and all
are written the same way:

```latex
%@kind [key:value ...] [-- text]
%> more lines, when there is more to say than fits on one
```

The word glued to the `@` is the kind; a bare `%@ ...` is a comment. Any
annotation can carry four fields:

- **`id:c4`** names it, so that others can point at it.
- **`by:TL`** says who wrote it. The agent signs `by:agent`. Write
  `by:"Two words"` for a value with spaces.
- **`re:c4`** makes it a reply to `c4`.
- **`status:done`** marks it as settled: a todo done, a question answered.

The paper is written one sentence per line, and an annotation is about the line
below it, so in practice it is about one sentence.

```latex
%@intent motivation, contrast with prior work
We estimate the elasticity from the 2008 reform.
%@comment id:c1 by:TL Is this consistent with Table 2?
%@comment id:c2 re:c1 by:agent Yes, column (2) gives 0.31.
%@todo status:done -- cite the 2019 replication
We find a value close to one.
```

| Kind | What it is | Where it shows |
|---|---|---|
| `%@intent` | a few words naming what the paragraph is *for* | left margin, beside the paragraph's colour bar, in its colour |
| `%@comment`, `%@todo`, `%@question`, any other word | a note on the line below | a slip in the right margin, clamped to three lines until hovered |
| `%@src` | what backs the sentence below | a dotted underline on the sentence, and a mark in the margin (see *Provenance*) |
| `%@propose` | a version of the line below | a blue slip saying how many versions there are (see *Proposals*) |

**Notes, comments and todos**
- Fields come first and the rest of the line is the text, exactly as written.
  `%@comment Note: see Table 2 -- TL` keeps all of it, because `Note:` is not a
  field this kind takes.
- A reply shows **↳** and its author.
- A settled item is faded, and a done todo is struck through.

**Where an annotation belongs**
- It belongs to the blank-line-separated paragraph it sits in. A block of
  nothing but annotations, set off by blank lines, belongs to the next
  paragraph down.
- `%@intent` is about its paragraph. Every other kind is placed beside the
  first line below it that typesets something.

**Commenting from the page**
- Select a passage and a comment button appears beside the ✦. It opens a small
  box: write the comment and press Enter. It is kept as a record (see
  *Records*): the sentence gets a `%#` marker at the end of its line and the
  comment goes into `annotations.jsonl`, so nothing is rebuilt and the note is
  in the margin at once. No agent is involved, so it works even when the agent
  is off. A `%@comment` line written by hand works just as well.
- Clicking a note in the margin opens its thread: the note, its replies and
  who wrote each. From there you can reply, resolve or reopen it, delete a
  reply or the whole thread (deleting asks twice), or open it in the source.
- Replies fold into the note they answer, which shows how many it has.
- These are your own edits, saved like a save in the editor: they do not show
  up as agent changes waiting for review.
- Comments are signed with `TEXAI_AUTHOR` if set, else with your git
  `user.name`. A two-word name is shortened to its initials; a one-word name is
  used as it is.

**In the app**
- Alt-click a note to open the editor on its line; clicking an intent always
  does. In the editor, `%@` and `%>` lines are tinted so they stand out from
  ordinary comments.
- **Notes** in the View menu hides and shows notes and proposals, and **Sources**
  does the same for provenance icons. Each entry only appears when the paper
  has something for it.

**How it is built**
- The grammar and the list of kinds live in one place,
  `src/texai/annotations.py`.
- Each kind declares where it goes, and the page draws by that alone. A new
  kind is a line in that table.

The agent is taught this grammar. It keeps a sentence's annotations with the
sentence when it rewrites or moves it, writes to the stated intent, and leaves
annotations alone unless asked. These are all ordinary requests:

- *Add an intent to every paragraph in the model section*
- *Answer TL's comments*
- *Mark the todos you resolved as done*

### Proposals

A `%@propose` is one version of the lines below it. Its `%>` lines are the
version's text, in full, and its free text is a label. Consecutive proposals
with the same `id:` are one choice:

```latex
%@propose id:p1 by:agent -- shorter
%> We find an elasticity of 0.3.
%@propose id:p1 by:agent -- with the range
%> We find an elasticity of 0.3 (0.25 to 0.36 across specifications).
We find that the elasticity, across all of our specifications, is about 0.3.
```

- **What a choice replaces:** one line, the sentence directly below it, unless
  `lines:N` says more. Nothing may come between a choice and the lines it
  replaces.
- **On the page:** a blue slip in the margin says how many versions there are.
  Clicking it opens them in the **Peek** tab, next to the current text, with
  the words each version changes marked.
- **Picking or dismissing:** picking one puts it in place and removes the whole
  choice. **Dismiss** removes the choice and keeps the text. Either is a turn of
  its own, reviewed and undone like any other edit.
- **Where they come from:** **Keep as proposal** on versions the agent offered
  (see *Asking from the page*); the agent, when asked to *suggest, don't edit*;
  or you, by hand.
- **Why they live in the source:** a proposal survives a restart, goes through
  git to a co-author, and can wait until you decide.
- **The cost:** they are source edits. They show in the diff, and writing them
  rebuilds the document, because the extra lines move SyncTeX's line numbers.
  That is why an offer stays out of the file until you ask to keep it.

### Records: annotations beside the paper

A sentence's sources and comments can outgrow the comment lines above it: a
claim backed by five papers, each with a quote and a page, and a conversation
about it. So they can live in `annotations.jsonl`, next to the root `.tex`, and
the sentence carries only a marker naming its record:

```latex
We find a large elasticity. %#k3f9q
```
```json
{"id": "k3f9q", "sources": [{"type": "paper", "target": "card2018", "page": 14, "quote": "…", "sha": "1a2b3c4d"}],
 "comments": [{"id": "c1", "kind": "comment", "by": "TL", "text": "…", "replies": [{"id": "c2", "by": "agent", "text": "…"}]}]}
```

- **The marker anchors the record.** It is part of the sentence's line, so any
  edit carries it along: yours, the agent's, a merge.
- **Adding a marker moves no line.** It goes at the end of the line, after a
  space, so the PDF and SyncTeX stay valid. Comments kept this way are
  instant: adding, replying, resolving and deleting never rebuild.
- **A marker alone on its line** is about the next line of text, like the `%@`
  annotations.
- **The file:** one record a line, sorted by ID. IDs are random, so two people
  adding records on two branches do not collide, and git merges the file like
  prose.
- **Undo:** it is snapshotted with the source, so undoing a turn undoes its
  records too. You can open it in the Source tab.
- **What is kept there:** comments written from the page go into records.
  Intents and proposals stay inline.
- **Moving existing papers over:** **Move annotations to annotations.jsonl**,
  in the Source tab's ⋮ menu, moves every inline `%@src` and comment into
  records, one per sentence, and leaves a marker. Threads keep their replies
  and status.
- **Inline forms stay valid:** a `%@src` line written by hand still works
  beside the records.
- **Detached entries:** `/api/paragraphs` reports records no marker points at,
  and markers whose record is missing, under `detached`.

The agent works with records through texai rather than editing the file:

- **`annotations(file, line)`** lists what is attached to a passage. A marked
  passage also lists its sources and comments in the turn, under "Attached".
- **`add_source`** records what backs a sentence. It checks the source as it
  goes: the label exists, the file is there, and a quote is in the paper word
  for word. It fills in the page and the hash itself, and refuses a misquote
  with the closest match.
- **`comment`** leaves a comment or answers one.
- **When it rewrites a sentence,** it is told to keep the marker at its end.

### Provenance: what backs a sentence

A `%@src` annotation records where a claim comes from. Write the paper one
sentence per line and put the `%@src` on the line above the sentence it backs;
a sentence can have several. The first word is the target:

```latex
%@src #tab:estimates
Table~\ref{tab:estimates} shows that the estimate is not delicate.
%@src code/estimate.py:4-8 -- the regression behind alpha-hat
Estimating~\eqref{eq:growth} by least squares gives $\hat{\alpha} = 0.34$.
%@src @smith2019 p.2 "the capital share of income is remarkably stable" sha:e760a4e2
That is in line with the cross-country evidence~\cite{smith2019}.
```

- **`#label`** is something in this paper, by its `\label`.
- **A path** is a file in the project, optionally with `:line` or
  `:start-end`.
- **`@key`** is a paper: `papers/<key>.pdf`, named after its bib key.

After the target, in any order:

- `p.N` is a page, in the PDF file's own count rather than the journal's
  printed page numbers.
- `"..."` is the passage that backs the claim, copied word for word.
- `sha:` gives the first hex digits of the PDF's SHA-256.
- `-- ...` is a note.

![The Peek tab beside the page, with the table a sentence cites outlined](https://raw.githubusercontent.com/tlamadon/texai/main/docs/screenshots/peek.png)

*A sentence with a `%@src`, clicked: the Peek tab opens on what backs it, here the table it cites.*

Each sourced sentence gets a faint dotted underline from its first word to its
last, and a square dot in the right margin, level with the line it ends on. It
is the same kind of mark a comment leaves (a round dot) and a proposal: one
look for everything attached to a sentence, told apart by shape.

**The dot's colour says how the source stands** against the sentence:

| Dot | Meaning |
| --- | --- |
| green | supported: the source says what the sentence says |
| orange | partly: it says less, another number, a narrower case |
| red | not supported: it does not say it |
| grey | not checked yet |
| hollow, dashed | stale: the sentence, or the paper's file, changed since the check |

The verdict is the agent's, recorded with a one-line reason by its
`assess_source` tool after reading both the sentence and the source; texai
works out *stale* itself, from a fingerprint of the sentence kept with the
check. A sentence with several sources has a dot for each, side by side, in the order
they are written (past four, a `+N` opens the list of all); its underline takes
the colour of the worst. In the Peek
tab the verdict and its reason sit under the source, with **Check** (or
**Check again**) and, when the source falls short, **Suggest a fix**, which
asks for wordings the source does support, to pick from like any other
versions. The toolbar's ✦ has **Check sources** for the whole document.
Verdicts are kept for sources in `annotations.jsonl`; an inline `%@src` shows
as not checked until it is moved there.

- **How the underline is placed:** SyncTeX only roughly says which words a
  source line produced, so the build gives the rough place, and the page finds
  the sentence's own words in its text there.
  - Math and references in the sentence are matched as gaps.
  - A trailing citation runs on to the sentence's full stop.
  - Where the words cannot be found, the underline falls back to the rough
    place.
- **Pointing at a mark** turns its sentence's underline solid and tints it.
- **Clicking a mark** opens the source in the **Peek** tab beside the page, or,
  for a sentence with several sources, lists them first. Each entry in the list
  shows what it links to (the paper's title and authors from your `.bib`, a
  file and its lines, or a label in this paper) and its quote or note.
- **Alt-click** opens the annotation in the editor.
- **Sources** in the View menu hides and shows the underlines and marks.

- **A paper or a project PDF** opens in a viewer of its own. The page you are
  reading stays where it was.
  - With a quote, texai searches the paper's text for those words and
    highlights them. The page number only says where to look first, since pages
    move between versions of a paper and words do not.
  - The search ignores spacing, hyphenation, accents and ligatures, and falls
    back to a close match.
  - The panel tells you when the quote is on a different page from the one
    written.
- **A label** opens this paper's own PDF with the labelled table, figure or
  equation outlined. **Go there** moves the main page to it.
- **A text file** opens with the named lines highlighted.
- **A Markdown file** (`.md`) opens rendered, as the document it is, with the
  block the named lines fall in highlighted when it can be found. **Source** in
  the header shows the Markdown itself with the lines marked; **Preview** goes
  back.
- **The hash** finds the paper even if the file is renamed. If the file in
  `papers/` has changed since it was quoted, it still opens, with a warning.

The bib entry, from any `.bib` in the project, supplies the title and authors
shown in the Peek header.

The agent knows the syntax, and reads papers with a tool of texai's own,
`read_paper`. Neither agent can open a PDF by itself: Claude has file tools
only, and its Read cannot open most papers; Codex has a shell but nothing in it
that reads PDFs. `read_paper` extracts the text with pypdf, so it needs nothing
installed on the system. Given a paper and a passage, it returns:

- the page, in the file's own count;
- the passage as the PDF actually words it;
- a `%@src` line, hash included, ready to paste.

A quote checked this way is one Peek will find when you click.

*Source the claims in this paragraph* has the agent read the papers and write
`%@src` lines with exact quotes, pages and hashes. It is told to say so when
nothing supports a claim, rather than cite loosely. *Check the sources in the
results section* has it read each one and report sentences their source does
not support.

### Finding your way around the source

Beside the editor is the document's outline: every `\section` and its relatives,
the figures and tables under their captions, theorem-like statements under their
titles, beamer frames, and the `\input` lines that pull the rest of the paper in.
Clicking a heading goes there in the source *and* scrolls the PDF to it; clicking
an `\input` opens the file it names. Whatever the cursor is inside is marked as
it moves.

```
Results
  Point estimates
    Table: Growth-accounting regressions. Standard errors…
  Transition dynamics
```

Floats are named by their `\caption`, wherever it sits in the environment —
usually under fifty lines of `tabular`. Statements are named by their
`\begin{theorem}[optional title]`, or failing that by their `\label`.
`\newtheorem` declarations are read as they are met, so `\begin{ass}` shows up
as *Assumption* once the file declaring it has been read; the usual names
(`theorem`, `lemma`, `prop`, `defn`, `assumption`, …) work without any
declaration. Equations and `proof` blocks are left out — there are too many of
them to be a map.

It is read from the buffer rather than from the file on disk, so a heading you
typed a second ago is already in the list, at the line it is really on. `≡` in
the editor bar folds the column away when the pane is narrow.

### Contents, beside the page

`≡` in the toolbar opens the same outline for the document you are *reading*:
the root `.tex` with every `\input` expanded where it appears, so a paper split
across four files reads as one. Clicking a heading scrolls the PDF to it —
nothing about the panel on the right changes, because you asked to read
something, not to edit it. **Alt-click** opens its source instead, the same
modifier that goes from page to source everywhere else.

```
Introduction
Model                       ← main.tex \input sections/model.tex
  Households
  Steady state
Robustness
Data
  Table: Summary statistics for the estim…
```

This one is read from the files on disk rather than from the buffer, and
deliberately: it is a map of the PDF, and the PDF was built from disk. Depth is
worked out across the whole document, so a chapter file that starts at
`\section` still sits under the `\chapter` that pulled it in.

### All the pages at once

To find a page by the look of it (the one with the figure, the table, the start
of a section), open the **overview**: the grid icon beside the page count, the
page count itself, or **View → All pages…**. Every page is laid out small over
the page being read, with the current one outlined and a count on any page that
has changes pending. Click a page to go there; **Esc**, or a click between the
pages, puts the overview away and leaves you where you were. The back arrow
returns from a page chosen this way. On a phone the pages go three across.

### Go to anything

**Cmd/Ctrl-P** searches every heading in the project, and every file, from
wherever you are:

```
Cmd-P, "housh"  →  Households                              sections/model.tex:17
Cmd-P, "summ"   →  Table: Summary statistics for the esti… sections/data.tex:20
Cmd-P, "robu"   →  sections/robustness.tex
```

Picking a heading **moves the PDF**. The editor follows into the same place only
if the Source tab is already showing, so a jump never changes which tab you are
looking at. Picking a *file* opens it in the editor, since a file is a place in
the source and nowhere in particular in the PDF; so does picking a line that
produced no output in the PDF at all, which says so as it happens.

The match is fuzzy — the letters need only appear in order — and headings in the
file you are editing come first. The rest of the project is read from disk the
first time you ask, shared with the contents panel, and re-read whenever you or
the agent writes.

### The document's own links

A paper that loads `hyperref` typesets every `\ref`, `\eqref`, `\cite` and
`\url` as a link, and here they work: clicking one moves the page to what it
points at, near the top of the view rather than centred, because you are being
taken there to read on. The spot flashes on arrival, as it does after any other
jump.

```
click "Equation (1)"        →  the page moves to equation (1) and flashes it
click "Section 4"           →  page 4, at the heading
click a URL                 →  a new tab (http, https and mailto only)
```

Cmd/Ctrl-click and Alt-click still belong to texai even when they land on a
link, so attaching a passage and opening its source work over a `\ref` exactly
as they do over ordinary text.

Without `hyperref` a PDF carries no links at all, and nothing here can invent
them; `\usepackage[hidelinks]{hyperref}` gets you the links without the coloured
boxes, which is what the example does.

### Back, forward, and taking the PDF with you

The two arrows beside the page number walk the places the document has taken
you. Follow a `\ref`, click a heading in the contents, jump from the palette or
from a click in the source, and **back** returns to where you were reading.
Scrolling by hand is not a jump and puts nothing in the list — it only changes
where back will lead, which is what a reader means by it. **Forward** retraces,
and goes quiet the moment you jump somewhere new, as it does in a browser. Going
back restores the place and not the magnification: a zoom you chose since is
yours to keep.

The **⤓** beside the file name downloads the PDF as it currently stands — the
build on screen, not whatever was on disk when the page was opened. It is an
ordinary link, so right-click and *Save link as* works as well as clicking it.

### Saving while the agent writes

Two writers on one tree needs a rule, so every save carries a hash of the text it
was based on — and when the file has moved underneath, the three versions are
merged rather than one of them being refused: the text the buffer was loaded
from, the buffer as it stands, and what is on disk now. The other writer is
nearly always in a different paragraph, and then its version simply arrives,
your unsaved typing untouched and your cursor where you left it. The lines that
came in are tinted green and the editor bar shows how many; clicking that count
walks through them. Both clear at your next save.

Only edits to the *same* lines are a real conflict. Then nothing is applied, the
buffer is left exactly as it was, and the editor says which file and what to do:
**Reload from disk**, under the **⋮** beside Save, takes their version. It is the
one action here that can discard an unsaved edit, which is why it sits behind a
menu rather than a click away from Save. The merge runs when a turn finishes,
when the PDF is rebuilt by anything at all — latexmk in a terminal, an agent
outside this app — and when you come back to the Source tab; a save that loses
the race merges and tries once more, so the usual case never reaches you as an
error at all.

Either way you keep your place. A merge splices only the lines that changed, so
the cursor holds its spot in the text and the line you are reading stays where
it is on screen. Re-reading a file outright — *Reload from disk* — puts the
cursor and the scroll back rather than at the top, and a browser refresh comes
back to the file you had open, at the line you were on, remembered per project.
That last one is only as good as the file still being roughly what it was: a
paragraph inserted above has moved everything down, and a remembered line number
cannot know by how much.

Your own saves are not part of the review. They fold into the baseline, so the
Changes overlay keeps showing what the *agent* did — your typing never arrives as
a hunk waiting to be accepted.

A save that breaks the document reports the LaTeX errors under the editor and
marks the offending lines. The line numbers in a TeX log name no file, so a line
is only marked when the text the log quotes is really on it; the rest still show
in the message.

Only files a LaTeX build reads are editable — `.tex`, `.bib`, `.cls`, `.sty`,
`.bbx`, `.cbx`, `.lco` — plus `annotations.jsonl`, and only inside `--root`.

### Slides

A beamer deck opens like a paper: `texai talk.tex`, or `texai --demo slides`
for one to try. What changes is how you point at it. Beamer collects a frame's
body before typesetting it, so SyncTeX records everything on a slide against
the one line of its `\end{frame}`; a click on a slide can say which slide and
nothing finer.

So on slides texai goes the other way round. It reads each frame out of the
source, with the pieces a reader would point at: its title, each `\item`, each
paragraph of plain text. It then finds each piece's words on the page and puts
a small pencil at the end of them, plus a slide icon in the corner for the
frame as a whole.

- **Click a pencil** and three buttons appear beside it, with the block lit up:
  ✦ to ask for a change, the bubble to leave a comment, the pencil to edit it
  yourself. A request reaches the agent as an exact range of lines
  (`talk.tex:19-22`, an item with its sub-list) on a named slide. "Add a bullet
  about X after this", "cut this slide to three points" and "tighten this" are
  single quick edits.
- **Or pick, as a browser's inspector does.** *Pick* in the toolbar (see
  *Picking instead of selecting*) lights up the block under the pointer: the
  innermost one, a sub-item and not the item around it, and the slide's outline
  where there is no block. A click picks it, with the same three buttons at the
  pointer; a second click on it widens to the slide. With it, the pencils are
  optional: *View › Slide anchors* takes them off the page.
- **Edit it in place.** The ✎ button, or a double-click on the text, opens the
  block's LaTeX right there on the slide: one item, the title, a paragraph, or
  the whole frame from the slide's own icon. A double-clicked word comes up
  selected. Saving rebuilds. Type a second `\item` under the first to add a
  bullet; empty the box to remove one. A paragraph that opens an environment
  comes with all of it, so the box on a `\begin{block}{Main point}` holds its
  `\end{block}` too, and a save that would leave a `\begin` without its `\end`
  is refused with the reason.
- **Cmd/Ctrl-click a pencil** to put the block on the composer as a passage;
  **Alt-click** to open it in the Source tab.
- **Hover a pencil** to see what it stands for before asking anything of it.
- **Selecting or Cmd/Ctrl-clicking text** on a slide resolves to the block it
  is in, and a selection still travels as the words you selected.
- **Comments** are kept as records, like anywhere else, and show as an amber
  speech bubble at the end of the block they are about, on every overlay page
  that shows it. Hover one to read it; click it for the thread. A comment made
  from the slide's own icon sits on the `\begin{frame}` line, so it shows
  beside the title.

A pencil always stands for known lines; the text matching only decides where to
draw it. A bullet with no words to find, one that is all symbols, takes the
unclaimed line between its neighbours. What is left without a pencil is a block
that put no text on the page at all (a figure), or an item not yet uncovered on
an earlier overlay page; the slide's own icon still reaches it. A click on a
line that belongs to no block means the slide, never the line next to it.
Frames are found as `\begin{frame}…\end{frame}` and `\frame{…}`; a custom
frame environment is not recognised.

The rest of the page follows the same map from a block of the source to where
it sits on the slide:

- **Going to a line.** "Take me to the slide about X", a click on a
  `file:line` reference, a heading in the contents: the page goes to the
  line's slide, on its last overlay page, where everything is uncovered, and
  the block the line is in flashes.
- **Change markers.** A change on a slide is marked on its last overlay page.
  The changed words are highlighted where they can be found in the block;
  otherwise the block's own lines are banded, never the whole slide.

Not there yet on slides:

- `%@intent` labels and provenance marks are not placed beside their line.
- A pick on a slide is not written to `.texai/current-selection.json`.
- A slide is treated as its last overlay page: a marker or a jump does not
  choose the overlay step on which a bullet first appears.

### Committing

If the project is in a git repository, the window's bar carries a pill: the branch,
how many files are uncommitted, and how many commits are waiting to be pushed.

```
⑂ main  2  ↑1
```

Click it for the file list and three buttons. **Commit** asks the agent to read
the diff and write a message, then shows it in an editable box — nothing is
committed until you press Commit again, and you can rewrite the message first.
**Pull** is `git pull --rebase --autostash`: tracked edits are temporarily saved,
upstream changes are brought in, and the edits are restored without requiring a
commit first. Changes that merge cleanly stay uncommitted; previously staged
edits may become unstaged. Untracked files stay in place, and Git refuses to
overwrite them. **Push** publishes, setting an upstream if the branch has none
and there is only one remote to mean.

**When a co-author changed the same lines you did**, the pull does not stop
half way and send you to a terminal. It is settled on the spot, and neither
version is lost:

- **Your text stays in the file**, and the pulled version is written above it
  as a proposal (see *Proposals*): a blue slip in the margin, which opens both
  versions side by side to pick from. The document builds straight away.
- **The agent is then asked to merge them**, unprompted, in the chat. Where
  both changes can stand together (they changed the sample size, you changed
  the years) it writes the merged sentence and removes the choice. Where they
  exclude each other it leaves the choice to you, and says which and why. Its
  edits are a turn like any other: marked on the page, accepted or rejected
  there. Without an agent, the choices simply wait for you.
- **A file that is not LaTeX** cannot hold a proposal, so it keeps the lines
  of both sides, the pulled ones first: in a `.bib` where each of you added an
  entry, both are wanted. The agent is asked to look for one that is now
  there twice.
- **Git is left in order**: no rebase in progress, nothing in the stash, and
  what you had not committed is still uncommitted. Where commits of yours
  meet commits pulled, the pull is made as a merge and not a rebase, so the
  two histories meet once.
- **What cannot be merged line by line** (a PDF built on both sides, a file
  one of you deleted) undoes the pull altogether, and the panel says which
  file it was.

**Keeping in step with the remote.** With a co-author in Overleaf, pressing
Pull every time the page says there is something new gets old. **Keep in
step**, in Settings under *Git*, has texai do it, per project:

- **Pull what is new, by itself.** While a page is open texai looks at the
  remote twice a minute, and pulls what it finds, the way the button does:
  your uncommitted work is carried across, and lines you both changed are
  settled as above, the agent's merge included. A note on the page says what
  came in. Sending your own work stays a Commit and a Push.
- **Pull, and send my work too.** As well as that, what you change is
  committed and pushed by itself, under a plain message that names the files.
  Three things hold it back, since it puts work in front of other people: the
  agent is not in the middle of a turn; none of its changes are waiting to be
  accepted, so what goes out is what you have seen; and the files have been
  left alone for 45 seconds, so a sentence is not sent half typed. Turning
  this on tells git to leave out what a build writes, and the PDF it makes.
- **What it will not do:** pull or push while the agent is at work, or with
  no page open. A pull that cannot be made (see above) is said once, and
  tried again when the remote next changes.

"By itself" is as live as asking allows: nothing tells a clone that its
remote has moved, Overleaf's least of all, so a change there shows here
within about half a minute. A branch icon in green on the pill says the
project is being kept in step.

texai's own state, the `.texai` directory, is never part of this or of any
commit: the directory carries a `.gitignore` of its own.

**What a build leaves behind** (`.aux`, `.log`, `.bbl`, `.synctex.gz` and
the rest) is not something to commit. When such files are among the
uncommitted ones, the panel says how many and offers to leave them out of
git. One press writes the patterns to this clone's `.git/info/exclude`: no
`.gitignore` is added to the project, so nothing changes for a co-author or
in Overleaf's file list, and no file is deleted. A file that is already
tracked stays tracked, and a PDF is never counted, since a figure is one.
A project cloned with **From Overleaf** is set up this way from the start,
with the PDFs of its documents left out as well: Overleaf builds its own.

**When the remote gets ahead**, the page says so by itself: a co-author
pushed, or someone typed in Overleaf. While a page is open, texai fetches
from the remote once a minute; when there is something new, a note says how
many commits, and the pill carries a green `↓2` until they are pulled.
Nothing is pulled for you: what arrives is yours to bring in, with **Pull**.

Status and commits are scoped to `--root` with an explicit pathspec. If your
paper is a subdirectory of a bigger repository, the panel says so, and a commit
made here takes only files under the root — work you staged elsewhere in that
repository stays staged and uncommitted. Pull updates the whole branch; it
refuses to run if tracked changes outside the project would also be autostashed.

The refusals are as deliberate as the actions. Pull and commit will not run over
unresolved conflicts, a pull waits for the agent to finish its turn, and network operations run with prompting disabled: a
repository that needs a password fails
in seconds with a message rather than hanging on a prompt in a terminal you
cannot see. Opening the panel fetches (at most once a minute) so "behind" is a
real number and not a stale one.

The commit message is a one-shot query with no tools — it cannot edit anything,
and it never enters the review conversation or the transcript. If the agent is
unavailable it falls back to `Update sections/model.tex, ...` and says so.

### Options

| Flag | Default | Meaning |
| --- | --- | --- |
| *document* | the document in the current directory | the `.tex`, its PDF, or a directory holding it |
| `--root` | the directory holding the `.tex` and the PDF | project root; everything stays inside it |
| `--pdf` | where `latexmk` writes it | PDF to review, relative to `--root` or to your shell |
| `--build-cmd` | `latexmk -pdf -synctex=1 -interaction=nonstopmode <root.tex>`, with the engine the document needs | how to rebuild |
| `--build-dir` | the root `.tex` file's directory | where to run the build |
| `--agent` | `claude` | `claude` or `codex` (needs `texai[codex]`) |
| `--demo` [`paper`\|`slides`] | off | open a copy of texai's own short paper, or of its beamer deck, instead of a document of yours |
| `--model` | the agent's default | model for the agent; also on the composer, where it can be changed mid-conversation |
| `--effort` | the agent's default | how hard the agent thinks before it answers; lower is faster. Claude: `low` to `max`. Also on the composer |
| `--no-quick` | off | send requests about one marked passage to the agent too, instead of the quick editor (Claude only) |
| `--no-update-check` | off | do not ask PyPI whether a newer texai is out (otherwise a green arrow beside the name says so) |
| `--resume` [*id*] | a new conversation | carry on the last conversation texai had here, or the one given |
| `--port` | `8765` | port to listen on; the next free one is used if busy |
| `--host` | `127.0.0.1` | address of this machine to listen on; anything but loopback comes with an access token in the printed link |
| `--allow-host` | none | a name the machine is reached by, besides `--host` itself; repeatable |
| `--no-token` | off | with `--host`: ask for no access token |
| `--synctex` | `synctex` | path to the `synctex` executable |
| `--open` | off | open the viewer in your browser |

The default build uses pdfLaTeX unless the document needs something else:
`-lualatex` or `-xelatex` in place of `-pdf` when a `% !TEX program = …` line
asks for it, when a `latexmkrc` beside it sets `$pdf_mode`, or when the root
file or a local class, package or `\input` it loads uses `fontspec`,
`unicode-math`, `polyglossia` or an engine-specific package. The startup banner
says which, and why.

`--build-cmd` is split with `shlex` and run without a shell, so `&&` and pipes
are not supported — point it at a script if you need them.

## Several documents, one address

`texai main.tex` is one document on one port, started from a terminal each
time. `texai serve` is a server to leave running:

```bash
texai serve ~/papers
```

It opens on a page of **workspaces**. A workspace is what one `texai main.tex`
was: a directory, its document, how it is built, and its own conversation with
the agent. Each is a card, the one worked in latest first; open one and it is
the page this README describes, at an address of its own (`/w/<name>/`), with
a house at the left of the window's bar to go back to the list. So a second paper
is a second card, not a second terminal and a second port, and two can be open
in two tabs with the agent at work in both.

- **New workspace** walks the directory the server was started on. A
  directory holding a document offers to open it, and that makes the
  workspace and goes to it. Where a directory holds several, they are listed
  under its name, one to a line: all of them for the directory you are in,
  the first five for one below, with the way in to the rest. Only what
  is under that directory can be made one: the page may be reached from
  another machine, and must not be a way to point the agent at any directory
  you can read.
- **From Overleaf** clones a project and opens it. Paste the address of the
  project's page (`https://www.overleaf.com/project/…`), give it a name, which
  is also the folder it is cloned into under the server's directory, and a git
  token, made in Overleaf under *Account settings*, *Git integration*. The
  token is asked for once: it is kept for the machine in
  `~/.config/texai/overleaf-credentials` (mode 600, in the format of git's own
  credential store), never in the project, and the clone is set to look there,
  so **Pull** and **Push** in the workspace's git panel go to Overleaf and
  back without asking again. Git access is part of Overleaf's paid plans: the
  project's owner needs one, and Overleaf refuses otherwise. Overleaf has one
  branch and no others. Only Overleaf is cloned from this way; a project on
  another git host is cloned in a terminal and opened with **New workspace**.
- **Each has its own conversation**, and carries on the one it had last. A
  workspace come back to from another browser, or after the server restarts,
  is where it was left; **Which conversation** still switches or starts anew.
- **Started when first opened, then kept.** Its PDF is built if it is not
  there, and rebuilt when it falls behind, as for a single document. A dot on
  the card says it is open on the server, and a pulsing one that the agent is
  at work there.
- **Rename** changes what it is called and not its address, so a bookmark goes
  on working. **Put away** takes it off the page and stops it; going to it
  brings it back. **Forget** takes it out of the list. None of the three
  touches a file: the project, and the conversations kept in its `.texai`
  directory, stay exactly as they are.
- A card is a link: Ctrl- or middle-click opens the workspace in another tab.
  With six or more there is a box to find one by name.

The list is one small file for the machine, `~/.config/texai/workspaces.json`
(`$XDG_CONFIG_HOME` is honoured; `TEXAI_CONFIG_DIR` puts it elsewhere). An entry
may also say how its document is opened, with the names the command line uses
for one document: `build_cmd`, `build_dir`, `pdf`, `agent`, `model`, `effort`.
There is no page for those yet; edit the file.

One directory is one workspace, so a paper and the talk beside it in the same
directory cannot both be opened this way yet (see *Not built yet*).

### A link to a document

A document under the server's directory can be asked for by address:

```
http://127.0.0.1:8765/open?path=papers/wages&name=Wage%20paper
http://127.0.0.1:8765/open?path=talks/2026&document=job-talk.tex
```

`path` is the document's directory or the `.tex` itself, from the server's
directory down or whole; `document` names the `.tex` where a directory holds
several; `name` is what the workspace is called. Following the link makes
nothing: the page of workspaces shows what it would open and asks. Where the
directory is not a workspace, **Make the workspace**. Where it is one, **Open
it**; and where the link asks for another document or another name than the
one it has, **Replace it** as well, which keeps the workspace's address, stops
the old one, and deletes no file.

This is for an agent working elsewhere on the same machine, in a terminal say,
to hand over what it has just written. It is told how at `/agent-skill`, which
is written for the address it is asked at and can be kept as a skill:

```sh
mkdir -p ~/.claude/skills/texai-open
curl -s http://127.0.0.1:8765/agent-skill > ~/.claude/skills/texai-open/SKILL.md
```

`/agent-skill` is given without the access token, and then leaves out where
the server's directory is; the link itself is behind the sign-in like
everything else.

### Another document of the same project

A workspace is of one document, and its project may hold others: the talk
beside the paper, a response to referees. **Settings → This project →
Document** lists every `.tex` with a `\documentclass` in the project's
directory and three levels below it, and choosing one makes the workspace the
workspace of that document. The workspace is stopped and the page reloads on
the other document; its address, its conversation and its context folders
stay, since they belong to the project. It is refused while the agent is at
work. A `build_cmd`, `build_dir` or `pdf` set by hand for the old document is
dropped with it.

### Context folders

What a document draws on is often not in its project: a library of papers
shared by every project, the repository of code that made its tables.
**Settings → Context folders** gives the project such a folder, by its path,
under a short name taken from the folder's own.

- The agent can search and read it, and is told it is there. It cannot write
  to it: with Claude a write outside the project is refused before it happens;
  Codex's sandbox already confines writes to the project.
- A file in one is named `~name/path`, wherever a project file can be:
  `%@src ~code/estimate.py:120-145`, the target of `add_source`, or
  `read_paper("~library/card2018.pdf")`. The Peek tab opens it like any other
  source. Hidden files in it stay out of reach.
- A paper named by its bib key, `@card2018`, is looked for in the project's
  `papers/` first, then as `card2018.pdf` at the top of each context folder or
  in its `papers/`.

They are kept in `.texai/context.json`, per project and outside git, since
where a folder is differs between machines. Under `texai serve` a folder must
be under the directory the server was started on, as a workspace must; with
`texai main.tex` it may be anywhere on the machine. Adding or removing one
reopens the agent's session, and the conversation carries on.

### From another browser, or a phone

On its own `texai serve` listens on `127.0.0.1` and asks nobody who they are.
To reach it from elsewhere, put it behind something that carries it there.
With Tailscale:

```bash
texai serve ~/papers --allow-host mybox.tailnet-name.ts.net
tailscale serve --bg 8765
```

`https://mybox.tailnet-name.ts.net/` is then the one address, from every
device on the tailnet, and over HTTPS, so dictation works on a phone.
(`--host` with an address of the machine works too, as for a single document,
over plain HTTP.)

- **It asks for an access token once it can be reached from elsewhere**: when
  it is given a name with `--allow-host`, or an address with `--host`.
- **Once on each device.** The link printed at startup carries the token. A
  browser that comes without it is shown a page with one field to give it in,
  marked as a password so a password manager fills it on the next device. The
  cookie that remembers it lasts a year.
- **The token is the same at every start**, so restarting the server signs
  nobody out. It is made once and kept in `~/.config/texai/token`, readable by
  you only; set `TEXAI_TOKEN` to use a passphrase of your own. To change it,
  delete the file: every device is then asked again.
- **The port is the one asked for, or none.** A single document moves to the
  next free port when its own is taken; a server that is bookmarked says the
  port is taken and stops.
- **Names have to be named**, as for a single document. Reached under a name
  it was not given, texai answers that it "does not answer to" that name:
  that is the name to pass to `--allow-host`.
- `--no-token` asks for none, for a tailnet that is only you.
- **On a phone's home screen.** *Add to Home Screen* from the list, or from
  any workspace, keeps the whole server as one application under texai's icon:
  it opens on the list, and going between workspaces stays inside it.

| Option | Default | Meaning |
|---|---|---|
| *directory* | the current one | where the documents are; only what is under it can be made a workspace |
| `--port` | `8765` | port to listen on; that one or none |
| `--host` | `127.0.0.1` | address of this machine to listen on |
| `--allow-host` | none | a name the machine is reached by; repeatable. Naming one turns the access token on |
| `--no-token` | off | ask for no access token, wherever it is reached from |
| `--agent`, `--model`, `--effort`, `--no-quick` | as for one document | what every workspace is opened with, unless its entry says otherwise |
| `--synctex` | `synctex` | path to the `synctex` executable |
| `--no-update-check` | off | do not ask PyPI whether a newer texai is out |
| `--open` | off | open the page in your browser |

What is on the server is the same from every device: the files, the
conversation, the comments, the changes waiting to be reviewed. What is not
carried across yet is where you were, the page and the file open in the
editor, and the view settings, which each browser keeps for itself.

## Without the agent

Everything still works as a plain review tool. Every click is written to
`<project-root>/.texai/current-selection.json`, atomically, so an agent
running anywhere else can read it:

```json
{
  "version": 1,
  "updatedAt": "2026-08-13T18:20:31-05:00",
  "pdf": "build/main.pdf",
  "page": 7,
  "pdfPosition": {"x": 241.3, "y": 418.2},
  "source": {"file": "sections/model.tex", "line": 143, "column": 15, "word": "elasticity"},
  "selectedText": null
}
```

`pdfPosition` is in PDF points from the **top-left** corner of the page, the
convention SyncTeX uses. Paths are POSIX and relative to the project root.

`word` is the word the click landed on, and `column` points at it. When the word
could not be matched in the source with confidence, `word` is `null` and
`column` is `1` — read the line and ignore the column in that case. See
[Down to the word](#down-to-the-word).

The View menu also has **Copy reference to last selection**:

```text
PDF selection: sections/model.tex:143
Rendered text: “the estimated elasticity”
```

`skills/review-latex-pdf/SKILL.md` teaches an external coding agent to drive
that flow. It covers papers: a pick on a beamer slide is resolved in the
browser and is not written to the selection file.

## Requirements

- `uv` and Python ≥ 3.10.
- A TeX installation providing `synctex` and `latexmk`.
- A PDF compiled with SyncTeX enabled — a `.synctex.gz` next to it. texai builds
  one at startup if it is not there.
- The `claude` CLI, for the chat panel. The agent SDK itself installs with
  texai.

Missing pieces are reported specifically rather than as a generic failure: the
CLI warns at startup, and clicking or sending tells you exactly which piece is
absent.

## Safety

- Binds to `127.0.0.1` unless `--host` says otherwise, and rejects requests
  addressed to any name but its own (`Host` headers), which blunts DNS
  rebinding.
- On any other address it asks for an access token: a random one per run,
  carried by the printed link, kept in an `HttpOnly` cookie, compared in
  constant time. `--no-token` is the only way to switch that off.
- `texai serve` holds the same door once, for the list and every workspace.
  Its token is kept from start to start (`~/.config/texai/token`, mode 600, or
  `TEXAI_TOKEN`) and is asked for as soon as it is given a name or an address
  beyond loopback. Eight wrong tokens in five minutes stop the sign-in page
  answering for a while.
- **From Overleaf** runs `git clone` on an address made from the project's id
  alone, always at `git.overleaf.com`, and into a new folder directly under
  the server's directory. The token never appears on a command line or in the
  project.
- A workspace can only be made of what is under the directory `texai serve`
  was started on, links resolved first; the directory picker shows nothing
  above it.
- `synctex` and the build command are invoked with argument lists and
  `shell=False`. Nothing from the browser reaches a shell.
- Every path — the PDF, whatever SyncTeX reports, every selection the browser
  sends back — is resolved through symlinks and must stay inside `--root`.
- Claude gets `Read`, `Write`, `Edit`, `Glob` and `Grep`. No `Bash`, no web
  access, no subagents. It cannot run the build; the harness does that.
- Codex is looser, because it has no files-only mode: it runs shell commands
  and applies patches. It runs in Codex's `workspace-write` sandbox, so it can
  write only inside the project (and temp directories) and has no network, and
  with approvals denied, so it never stops to ask. It is told not to compile,
  but nothing prevents it.
- The agent gets six tools of our own:
  - `show_in_pdf` scrolls your view.
  - `offer_options` shows you versions of a passage to pick from.
  - `read_paper` reads a PDF inside the project as text. It reads only PDFs, and
    applies the same path checks as everything else.
  - `annotations` reads what is attached to a passage.
  - `add_source` and `comment` write to `annotations.jsonl` and put a marker on
    the sentence, inside the project, within the turn, so the turn's snapshot
    can undo them.

  The first four write nothing.

  Claude calls them in-process. Codex calls them over MCP on texai's own
  loopback port, which only exists when Codex is the agent.
- Every turn is snapshotted before the agent starts, so any turn can be undone
  and a turn that breaks the build undoes itself. Snapshots are plain file
  copies in a temp directory keyed by project — deliberately *outside* the
  project, or they would turn up in the agent's own Glob and Grep results. No
  git history is written.

## Releasing

The version lives in one place, `src/texai/__init__.py`; `pyproject.toml` reads
it from there, so the two cannot drift.

```bash
# bump __version__, commit, then:
git tag v0.2.0 && git push origin v0.2.0
```

That runs `.github/workflows/release.yml`: tests on the oldest and newest
supported Python, a check that the tag matches `__version__`, a build, a check
that the wheel really contains the viewer and its vendored assets, `twine
check`, and then the upload. Any of those failing stops the release — which
matters, because a version once on PyPI can never be replaced.

Authentication is [PyPI Trusted
Publishing](https://docs.pypi.org/trusted-publishers/), so there is no API token
in the repository to leak or rotate. It needs one-time setup on PyPI: **your
project → Publishing → Add a new pending publisher**, with workflow
`release.yml` and environment `pypi`.

The wheel check also covers the two `--demo` documents. A note for the release
goes on GitHub separately: `gh release create v0.2.0 --notes-from-tag`.

`workflow_dispatch` runs everything except the upload, which is the way to prove
the pipeline before committing to a version number.

## Third-party code

`src/texai/static/vendor/` holds pinned copies of three libraries, vendored so
nothing is fetched from a CDN at runtime:

- `pdfjs/` — [PDF.js](https://github.com/mozilla/pdf.js) 5.4.149 (Apache-2.0),
  which renders the document.
- `codemirror/` — [CodeMirror](https://codemirror.net/5/) 5.65.21 (MIT), which
  is the Source tab. Version 5 rather than 6 because it ships plain UMD files
  and this project has no build step.
- `katex/` — [KaTeX](https://katex.org) 0.19.1 (MIT), which typesets the math
  in the agent's replies. Its ES module build, stylesheet and woff2 fonts only;
  the module loads the first time a reply has math.

Each licence travels with its directory. Everything else here is MIT — see
`LICENSE`.

## Development

```bash
uv sync
uv run pytest              # unit + orchestration tests
tests/browser/run.sh       # layout regression checks (needs node + Chrome)
tests/browser/workspaces.sh  # `texai serve` in a browser: the list, and a workspace under it
```

The browser checks exist because every layout bug here has been invisible to
both the Python tests and to DOM-property assertions: a flex child missing
`min-height: 0` that pushed the page taller than the viewport, a `hidden`
attribute outranked by `display: flex`, and turn cards squashing to slivers
instead of scrolling. Only measured geometry catches those. They send no agent
turns, so they cost nothing to run.

```
src/texai/
  cli.py          argparse, the first build, and uvicorn
  access.py       the address listened on, the names answered to, the access token
  web.py          the agent looking at the web: the setting, and asking first
  fetch.py        the narrow fetch behind it: public hosts only, a paper only as a PDF
  webpage.py      a page of the web as text
  account.py      Claude's own sign-in: where it stands, and making a new one from the page
  workspaces.py   `texai serve`: the list of workspaces, and what may be made one
  hub.py          `texai serve`: one application per workspace, behind one door
  overleaf.py     `texai serve`: a project cloned from Overleaf, and where its token is kept
  signin.py       the page that asks for the access token, once per device
  discover.py     working out the project from the one file you name
  demo.py         the two demo documents, copied out for --demo
  config.py       validated, root-confined paths and build settings
  paths.py        containment and project-relative normalization
  console.py      what texai says on the terminal it was started from
  update.py       is there a newer texai on PyPI?
  server.py       FastAPI routes
  models.py       request validation
  events.py       pub/sub bus + SSE framing with replay

  synctex.py      `synctex edit` / `synctex view` invocation + output parsing
  words.py        matching a rendered word back to its source column
  navigate.py     locating a source line in the rendered PDF
  paragraphs.py   paragraph bars and where each annotation goes, from SyncTeX
  frames.py       a beamer deck's frames and their blocks, read from the source
  slides.py       which page is which frame, for the pencils on each slide
  selection.py    selection payload + atomic JSON write

  agent.py        the Claude Agent SDK session
  codex_agent.py  the same agent, driven through OpenAI's Codex SDK
  agent_tools.py  texai's own tools, in-process for Claude and over MCP for Codex
  quick.py        the quick editor: one passage, one request, one model call
  options.py      versions of a passage, offered instead of an edit
  prompt.py       passages + instructions -> a prompt
  sessions.py     which conversations exist here, and texai's record of its own
  transcript.py   one entry stream, rendered as chat or as a terminal log
  turns.py        snapshot -> agent -> build -> diff, and the review session
  timing.py       a turn split into its phases, written to timings.jsonl
  build.py        compiling, and reading errors out of the log
  freshness.py    noticing that the PDF is behind its sources or its SyncTeX data
  doctor.py       what the machine is missing (TeX, SyncTeX, the agent) and how to install it
  snapshots.py    per-turn source copies, diffing and revert
  hunks.py        structured diff hunks: stable ids, per-hunk rollback

  annotations.py  the %@ grammar and its kinds
  comments.py     comments written from the page: add, reply, resolve, delete
  proposals.py    %@propose: versions kept in the source until someone decides
  provenance.py   %@src: what backs a sentence, and resolving it
  records.py      annotations.jsonl and the %# markers that point into it
  record_tools.py the agent's tools for records: read, add a source, comment
  papers.py       reading a PDF as text, for the read_paper tool

  source.py       reading and writing source files for the editor
  merge.py        three-way merge, so an outside edit and an unsaved one both live
  complete.py     ghost-text completions in the editor, on demand
  macros.py       the paper's own macros, for math in the agent's replies
  git.py          root-scoped status, commit, pull --rebase --autostash, push
  conflicts.py    two versions of the same lines after a pull: mine kept, theirs a proposal
  gitaccess.py    git as a tool for the agent: read freely, ask before a change
  sync.py         keeping in step with the remote: pulling by itself, or both ways
  commitmsg.py    the agent's one-shot commit message, with a fallback

  static/         vanilla two-panel UI + vendored PDF.js, CodeMirror and KaTeX
    app.js          wiring: the viewer, the panel, and every click on the page
    home.js         `texai serve`: the page of workspaces, and making one
    favicon.svg     the icon; the PNGs beside it are drawn from it by docs/icons.sh
    viewer.js       the PDF.js viewer and its coordinate conversions
    chat.js         chips, the composer and the live agent stream
    ask.js          asking about a passage from the page
    options.js      versions laid out to pick from
    marks.js        the inline change markers
    inline.js       editing a paragraph, or a slide's block, on the page
    slides.js       the pencils on beamer slides, and where each block sits
    pick.js         Pick mode: a sentence, a paragraph, a block of a slide
    overview.js     every page, small, to find one and go to it
    signin.js       the panel that signs Claude in: a link to open, a code to paste
    annotations.js  notes, intents and provenance marks on the page
    comments.js     the comment box and a note's thread
    paraguide.js    the paragraph bars in the margin
    peek.js         the Peek tab: sources and proposals, opened beside the page
    editor.js       the Source tab
    outline.js      both tables of contents
    project.js      the document assembled from its \input tree
    jump.js         the go-to palette
    sync.js         keeping the two panes on the same passage
    history.js      the back/forward list of places
    sessions.js     the conversation menu
    settings.js     the model and effort picker
    waiting.js      what is waiting for the author, in one list in the side panel
    context.js      the ring that says how full the agent's context is
    git.js          the git panel
    markdown.js     the agent's replies, rendered, with the paper's math
    speech.js       dictation into any of the boxes, where the browser has it
```

Outside the package: `packaging/` is the launcher and the Mac application;
`flake.nix` and `nix/` are the same launcher for NixOS, and the home-manager
module that runs it as a service.

## Not built yet

- **Plan mode.** For a change worth arguing about before it happens: the agent
  writes a plan as markdown, you edit it in the same editor as the `.tex`, and
  only then does it touch the document. Snapshot, build and revert stay exactly
  as they are; what is new is a turn whose output is a file to read rather than
  edits to accept, and a way of saying "now do it" against a plan you may have
  rewritten in the meantime.
- **Several documents in one project.** texai serves one PDF, built from one
  root `.tex`. A project often has more: the paper and the talk about it, a
  main text and its appendix. The agent already works in the project and can
  read or edit any of them when you name it; what is missing comes in three
  steps, each useful without the next.
  - *Telling the agent, and checking its work.* It is not told that sibling
    documents exist, and after it edits one that is not open, only the open
    one is rebuilt. Listing the project's root documents in its prompt, and
    rebuilding every one a turn touched, with the same hand-back of errors and
    the same revert, makes "bring the slides into line with section 3" a
    request that is checked at both ends.
  - *A switcher.* One viewer, and a menu in the toolbar to move between the
    project's documents without restarting, with the conversation and the
    review carried across. This is where the work is: the build, the SyncTeX
    lookups, the freshness check and every page endpoint assume one document,
    and would each have to be told which.
  - *Two side by side.* Paper and slides on screen together, pointing at one
    while editing the other. It needs a second viewer and an answer to which
    one a click, a pick or a "take me to" belongs to, so it waits on whether
    the switcher leaves it wanted.

  One case runs through all three: a file that two documents both `\input`.
  One edit then changes two PDFs, and a change marker has two places to be.
- **Learning how you write.** Every turn already records a choice: which of
  the offered versions you picked, which changes you kept and which you
  reverted, what you rewrote by hand right after the agent touched a line.
  Repeated enough, those choices are a style ("keeps the first person", "never
  *utilize*", "cuts the hedge, keeps the citation"). The idea is to log them
  locally, have the agent periodically consolidate them into a style file — a
  skill the agent reads on every turn, in your project or your home directory —
  and let you read and edit that file like any other source. Nothing leaves the
  machine beyond what a turn already sends.
- **The rest of the page on slides.** A beamer slide has pencils to point with
  (see *Slides*), which gives a map from each block of the source to where it
  sits on the page. Comments, change markers and navigation already use it;
  intents and provenance could hang off the same map. A slide-at-a-time view, and telling
  the agent when a slide overflows, belong here too.
- **More for workspaces.** `texai serve` gives each document a workspace (see
  *Several documents, one address*). Still to come: two documents in one
  directory, which wait on per-turn snapshots that are kept by directory;
  where you were, the page and the open file, carried from one device to the
  next; a page for a workspace's build and agent settings; stopping a
  workspace nobody has looked at for a while; and making one by cloning a
  repository from somewhere other than Overleaf, which is what a server in a
  container would start from.
- **More for a small screen.** `texai serve` behind `tailscale serve` gets the
  page to a phone over HTTPS. Picking a run of several sentences, and a
  slide-at-a-time view, would suit a small screen too.
- **Speech that stays on the machine.** Dictation uses the browser's
  recogniser (see *Saying it instead*), which in most browsers means a remote
  service, and none at all in some. A local transcriber, optional because it
  is a large download, would keep the audio here and work everywhere. Hold to
  talk, and a request pointed at whatever paragraph you are looking at, would
  fit the reading-and-reacting loop better still.
- **A container.** `docker run` with TeX Live inside, so the one real dependency
  — a TeX installation carrying `latexmk` and `synctex` — stops being something
  to install first. Two things to work out: the agent needs the `claude` CLI and
  the credentials it is logged in with, which live on the host; and the whole
  point is that texai edits *your* files in place, so the project has to be a
  bind mount whose writes land as you rather than as root.
- **`latexdiff` view.** The diff is textual (`.tex`). Compiling a marked-up
  "changes" PDF and toggling it in the viewer is the natural next step, with the
  textual diff as the fallback when `latexdiff` chokes on a document.
- **Streaming partial text.** Agent messages appear per block, not per token.
  The SDK supports finer streaming (`include_partial_messages`); the panel does
  not use it yet.
- **Highlights across hyphenation and rewrapping.** Markers are narrowed to the
  changed words by matching the diff against the PDF.js text layer. A word
  broken across a line, or one whose glyphs the layer splits oddly, still falls
  back to banding its line.
- **An embedded interactive terminal.** The Transcript tab is read-only. A real
  in-browser terminal (xterm.js over a PTY) would be a second agent process
  unless it took over the loop entirely — which would cost the snapshot, build
  and revert orchestration. `claude --resume` gets you the real thing instead.

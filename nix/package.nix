# texai for NixOS: the launcher, in an environment where what it downloads runs.
#
# texai itself is not built by Nix. This is `packaging/launcher.sh`, the same
# launcher the Mac application runs: it asks uv for texai from PyPI at the
# version this machine is on, and starts the next release in its place when the
# page's Update button asks. So a new texai is one press away, not a pin to
# bump and a system to rebuild.
#
# What uv downloads is built for an ordinary Linux (wheels with compiled parts,
# and the Claude runtime the agent SDK carries), which NixOS is not. So it all
# runs in an FHS environment, where such programs find what they expect, with
# or without nix-ld on the machine.
{
  lib,
  buildFHSEnv,
  writeShellScript,
  uv,
  python313,
  git,
  openssh,
  coreutils,
  texliveMedium,
  # The TeX to build documents with: latexmk and synctex must be in it.
  tex ? texliveMedium,
  # What else is on its PATH: `claude-code` (unfree) where the user has no
  # `claude` of their own, `codex`, fonts' tools, a `latexmkrc`'s helpers.
  extraPackages ? [ ],
}:

let
  # The release to start with, the first time: the one this file came with.
  version = builtins.head (
    builtins.match ''.*__version__ = "([0-9.]+)".*'' (builtins.readFile ../src/texai/__init__.py)
  );

  start = writeShellScript "texai-start" ''
    state="''${XDG_STATE_HOME:-$HOME/.local/state}/texai"
    # After what Nix gave it, the user's own programs: `claude` most of all,
    # which texai asks for by name, wherever the user installed it.
    user="''${USER:-$(id -un)}"
    PATH="$PATH:$HOME/.nix-profile/bin:/etc/profiles/per-user/$user/bin:$HOME/.local/bin:/run/current-system/sw/bin"
    export PATH
    # The launcher's own opening of a browser is for the Mac application.
    export TEXAI_LAUNCHER_NO_OPEN=1
    exec /bin/sh ${../packaging/launcher.sh} uv "$state" ${version} "$@"
  '';
in
buildFHSEnv {
  pname = "texai";
  inherit version;

  targetPkgs =
    _:
    [
      uv
      python313
      git
      openssh
      coreutils
      tex
    ]
    ++ extraPackages;

  runScript = start;

  meta = {
    description = "texai, kept up to date from PyPI by its own launcher";
    homepage = "https://github.com/tlamadon/texai";
    license = lib.licenses.mit;
    mainProgram = "texai";
    platforms = lib.platforms.linux;
  };
}

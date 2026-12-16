# A home-manager module: `texai serve` as a service of the user's own.
#
#   services.texai = {
#     enable = true;
#     directory = "${config.home.homeDirectory}/papers";
#   };
#
# It runs as the user, so the documents, the access token in ~/.config/texai
# and the sign-in to Claude are the user's own. texai is not pinned here: see
# package.nix. It starts when the user logs in; for a machine that should
# serve from boot, `loginctl enable-linger <user>`.
{
  config,
  lib,
  pkgs,
  ...
}:

let
  cfg = config.services.texai;

  arguments =
    [
      "serve"
      cfg.directory
      "--port"
      (toString cfg.port)
    ]
    ++ lib.optionals (cfg.host != null) [
      "--host"
      cfg.host
    ]
    ++ lib.concatMap (name: [
      "--allow-host"
      name
    ]) cfg.allowHosts
    ++ lib.optional cfg.noToken "--no-token"
    ++ lib.optionals (cfg.agent != null) [
      "--agent"
      cfg.agent
    ]
    ++ lib.optionals (cfg.model != null) [
      "--model"
      cfg.model
    ]
    ++ lib.optionals (cfg.effort != null) [
      "--effort"
      cfg.effort
    ]
    ++ cfg.extraArgs;

  # As systemd reads a command: each argument quoted, and % said twice.
  quoted = argument: ''"${lib.replaceStrings [ "\\" "\"" "%" "$" ] [ "\\\\" "\\\"" "%%" "$$" ] argument}"'';
in
{
  options.services.texai = {
    enable = lib.mkEnableOption "texai serve, the page of workspaces, as a user service";

    package = lib.mkOption {
      type = lib.types.package;
      default = pkgs.callPackage ./package.nix {
        tex = cfg.texlive;
        inherit (cfg) extraPackages;
      };
      defaultText = lib.literalExpression "texai's launcher, with services.texai.texlive and extraPackages";
      description = "The texai launcher to run. Also put on the user's PATH, as `texai`.";
    };

    directory = lib.mkOption {
      type = lib.types.str;
      default = "${config.home.homeDirectory}/papers";
      defaultText = lib.literalExpression ''"''${config.home.homeDirectory}/papers"'';
      description = ''
        Where the documents are. Only what is under it can be made a
        workspace, and projects cloned from Overleaf go here. Made if it is
        not there.
      '';
    };

    port = lib.mkOption {
      type = lib.types.port;
      default = 8765;
      description = "The port to listen on.";
    };

    host = lib.mkOption {
      type = lib.types.nullOr lib.types.str;
      default = null;
      example = "100.64.0.7";
      description = ''
        An address of this machine to listen on, in place of 127.0.0.1.
        Leave it unset behind `tailscale serve` or a proxy, and name the
        machine in `allowHosts`.
      '';
    };

    allowHosts = lib.mkOption {
      type = lib.types.listOf lib.types.str;
      default = [ ];
      example = [ "mybox.tailnet-name.ts.net" ];
      description = ''
        Names this machine is reached by. Naming one means it is reached from
        elsewhere, so it then asks for the access token
        (~/.config/texai/token).
      '';
    };

    noToken = lib.mkOption {
      type = lib.types.bool;
      default = false;
      description = ''
        Ask for no access token, wherever it is reached from. Anyone who can
        reach it can then have the agent edit what is under the directory.
      '';
    };

    agent = lib.mkOption {
      type = lib.types.nullOr (
        lib.types.enum [
          "claude"
          "codex"
        ]
      );
      default = null;
      description = "Which coding agent edits the documents (texai's default: claude).";
    };

    model = lib.mkOption {
      type = lib.types.nullOr lib.types.str;
      default = null;
      description = "The model for the agent (default: its own).";
    };

    effort = lib.mkOption {
      type = lib.types.nullOr lib.types.str;
      default = null;
      description = "How hard the agent thinks (default: its own).";
    };

    texlive = lib.mkOption {
      type = lib.types.package;
      default = pkgs.texliveMedium;
      defaultText = lib.literalExpression "pkgs.texliveMedium";
      example = lib.literalExpression "pkgs.texliveFull";
      description = "The TeX to build documents with. It must have latexmk and synctex.";
    };

    extraPackages = lib.mkOption {
      type = lib.types.listOf lib.types.package;
      default = [ ];
      example = lib.literalExpression "[ pkgs.claude-code ]";
      description = ''
        What else texai finds on its PATH. texai asks for `claude` by name:
        one installed for the user (home.packages, or Claude's own installer)
        is found without being named here.
      '';
    };

    extraArgs = lib.mkOption {
      type = lib.types.listOf lib.types.str;
      default = [ ];
      example = [ "--no-update-check" ];
      description = "More arguments for `texai serve`.";
    };

    environment = lib.mkOption {
      type = lib.types.attrsOf lib.types.str;
      default = { };
      description = "Environment variables for the service. Not for secrets: they end in the Nix store.";
    };

    environmentFile = lib.mkOption {
      type = lib.types.nullOr lib.types.str;
      default = null;
      example = "/run/secrets/texai.env";
      description = ''
        A file of `NAME=value` lines read by systemd, for what must stay out
        of the Nix store: `ANTHROPIC_API_KEY`, `CLAUDE_CODE_OAUTH_TOKEN`,
        `TEXAI_TOKEN`.
      '';
    };
  };

  config = lib.mkIf cfg.enable {
    home.packages = [ cfg.package ];

    systemd.user.services.texai = {
      Unit = {
        Description = "texai: LaTeX documents with a coding agent, as workspaces";
        Documentation = "https://github.com/tlamadon/texai";
      };
      Service = {
        ExecStartPre = "${pkgs.coreutils}/bin/mkdir -p ${quoted cfg.directory}";
        ExecStart = "${lib.getExe cfg.package} ${lib.concatMapStringsSep " " quoted arguments}";
        Environment = lib.mapAttrsToList (name: value: quoted "${name}=${value}") cfg.environment;
        Restart = "on-failure";
        RestartSec = 5;
      } // lib.optionalAttrs (cfg.environmentFile != null) { EnvironmentFile = cfg.environmentFile; };
      Install.WantedBy = [ "default.target" ];
    };
  };
}

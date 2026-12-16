{
  description = "texai: point at the PDF, a coding agent edits the LaTeX. For NixOS: a launcher, and a home-manager service.";

  inputs.nixpkgs.url = "github:NixOS/nixpkgs/nixos-unstable";

  outputs =
    { self, nixpkgs }:
    let
      systems = [
        "x86_64-linux"
        "aarch64-linux"
      ];
      each = nixpkgs.lib.genAttrs systems;
    in
    {
      # `nix run github:tlamadon/texai -- serve ~/papers`
      packages = each (system: rec {
        texai = nixpkgs.legacyPackages.${system}.callPackage ./nix/package.nix { };
        default = texai;
      });

      # imports = [ texai.homeManagerModules.default ]; services.texai.enable = true;
      homeManagerModules.default = import ./nix/home-manager.nix;
      homeModules.default = self.homeManagerModules.default;
    };
}

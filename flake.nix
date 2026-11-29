{
  description = "Development tools for the agents Dagger pipeline";

  inputs = {
    # nix develop uses the input named nixpkgs to find its startup Bash.
    nixpkgs.url = "github:NixOS/nixpkgs/nixpkgs-26.05-darwin";
    nixpkgs-unstable.url = "github:NixOS/nixpkgs/nixpkgs-unstable";
    dagger.url = "github:dagger/nix";
    dagger.inputs.nixpkgs.follows = "nixpkgs-unstable";
  };

  outputs = {nixpkgs, nixpkgs-unstable, dagger, ...}: let
    systems = ["x86_64-linux" "aarch64-linux" "aarch64-darwin" "x86_64-darwin"];
    forAllSystems = nixpkgs.lib.genAttrs systems;
    version = nixpkgs.lib.removePrefix "v" (
      nixpkgs.lib.removeSuffix "\n" (builtins.readFile ./.dagger-version)
    );
  in {
    devShells = forAllSystems (system: let
      intelMac = system == "x86_64-darwin";
      pkgs = (if intelMac then nixpkgs else nixpkgs-unstable).legacyPackages.${system};
      daggerCli =
        if intelMac
        then pkgs.callPackage "${dagger}/pkgs/dagger" {}
        else dagger.packages.${system}.dagger;
    in {
      default = assert nixpkgs.lib.assertMsg (daggerCli.version == version)
        "Dagger's Nix input must match .dagger-version; update flake.lock and the CLI pin together.";
        pkgs.mkShell {
          packages = [daggerCli pkgs.just pkgs.python3 pkgs.git pkgs.docker-client];
        };
    });
  };
}

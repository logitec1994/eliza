{
  description = "Lisa — local AI companion development environment";

  inputs = {
    nixpkgs.url = "github:NixOS/nixpkgs/nixos-unstable";
    flake-utils.url = "github:numtide/flake-utils";
  };

  outputs = { self, nixpkgs, flake-utils }:
    flake-utils.lib.eachSystem [ "x86_64-linux" ] (system:
      let
        pkgs = import nixpkgs { inherit system; };
      in
      {
        devShells.default = pkgs.mkShell {
          packages = with pkgs; [
            python312
            uv
            sqlite
            git
          ];

          env = {
            UV_PYTHON = "${pkgs.python312}/bin/python";
            UV_PYTHON_PREFERENCE = "only-system";
          };

          shellHook = ''
            echo "Lisa dev environment ready (Python $(python --version), uv $(uv --version))"
          '';
        };
      }
    );
}
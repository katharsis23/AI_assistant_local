# Declarative package inventory; import with your pinned nixpkgs.
{ pkgs }:
{
  runtime = with pkgs.qt6; [ qtbase qtdeclarative qtsvg qtwayland ];
  optional = with pkgs.qt6; [ qtimageformats ];
  development = with pkgs.qt6; [ qttools ];
  layerShell = [ pkgs.kdePackages.layer-shell-qt ];
  python = ps: [ ps.pyside6 ps.qasync ps.httpx ];
}

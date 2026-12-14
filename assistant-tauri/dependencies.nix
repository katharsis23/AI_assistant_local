{ pkgs }:
{
  build = with pkgs; [ nodejs rustc cargo pkg-config gcc wrapGAppsHook4 ];
  runtime = with pkgs; [ webkitgtk_4_1 gtk3 glib libsoup_3 openssl librsvg libayatana-appindicator gsettings-desktop-schemas ];
  optionalWayland = with pkgs; [ wayland wayland-protocols gtk-layer-shell ];
}

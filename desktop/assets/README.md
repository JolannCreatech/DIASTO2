# Desktop assets

Future home for desktop-only visual and audio assets (icons, screenshots,
dance clips, factory presets that belong to the console).

The working application currently reads:

- `3D_assets/` at the repository root for the Tin Man and dance FBX files;
- `assets/music/` at the repository root for historical song/MIDI analysis
  files (not read during a session);
- `assets/magenta-rt-v2/` for the external Magenta RealTime 2 models.

These paths are kept in place so the existing visualizer, analysis tooling and
packaged app keep working. Moving them is a later refactor, not part of this
foundation.

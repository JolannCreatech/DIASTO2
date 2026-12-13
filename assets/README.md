# Assets

| Directory | Contents | In git? |
|---|---|---|
| `magenta-rt-v2/` | Symlinks to the external Magenta RealTime 2 checkout (`models/`, `resources/`) | No — recreated by `scripts/link_assets.sh` |
| `music/` | Historical song/MIDI analysis material (not read at runtime) | Yes (small files only) |
| `../3D_assets/` | Tin Man and dance FBX files for the desktop visualizer | Yes (binary, ~7 MB) |
| `models/` | Documentation for the model layout; weights stay external | README only |
| `presets/` | Future persisted generation presets; today presets are code-owned | README only |

The 455 MB `mrt2_small.mlxfn` and its state are **never committed**. The
application reads them through `assets/magenta-rt-v2/models`, which is a
symlink to the user's Magenta checkout.

A packaged `.app` uses the same `assets/` layout from the companion directory
beside `Diastole.app`; `scripts/build_app.sh` creates the symlink but never
copies model weights into the app bundle.

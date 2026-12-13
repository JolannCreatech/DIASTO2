# Music assets

Small historical material kept for offline analysis and comparison:

| File | Role |
|---|---|
| `The Wizard Of Oz - If I Only Had A Heart.mp3` | Historical recording; never mixed into output or read at runtime |
| `basic_pitch_transcription.mid` | Basic Pitch transcription; used only by the optional historical analysis tool |
| `major-scale.mid` | Small MIDI fixture used by analysis tests |

The runtime composes its own score and renders its own conditioning audio, so
nothing in this folder is read during a session. Cached compositions, renders
and prefill states live under `.cache/` and are ignored.

The historical files are still resolved by `server/src/diastole/config.py` as
`RESOURCE_ROOT / "assets" / "music"` for the analysis tool. A packaged app
reaches them through the companion `assets` symlink.

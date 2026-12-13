# Software documentation

These are the preserved, working-application documents. They describe the
current product, not the target architecture.

| Document | Purpose |
|---|---|
| [`ENGINE_ARCHITECTURE.md`](../architecture/ENGINE_ARCHITECTURE.md) | Signal chain, MRT2 integration, mixer, dance visualizer |
| [`COMMANDS.md`](COMMANDS.md) | Every `diastole run/dev/rec` option |
| [`COMPOSITION.md`](COMPOSITION.md) | Seeded composer, style profiles and real-model validation |
| [`MAPPING.md`](MAPPING.md) | BPM → musical parameters and report metrics |
| [`TESTING.md`](TESTING.md) | Test suite, real-model checks and reproduction |
| [`LIMITATIONS.md`](LIMITATIONS.md) | Honest list of what the current prototype does not do |

The source mapping in these documents uses the monorepo paths:
`server/src/diastole/` for the engine and `desktop/src/diastole_desktop/` for
the PyQt5 console. The public command remains `uv run diastole ...`.

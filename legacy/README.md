# legacy/

Standalone single-file versions from Claude Cowork (old design, before the
`ultrastar/` package), kept for reference only. Nothing imports them.

- `ultrastar_maker_cowork.py` - old all-in-one generator (no forced alignment,
  LRCLIB version picking, filler/freestyle handling)
- `compare_ultrastar_cowork.py` - its comparison script; its metrics now live in
  `ultrastar/score.py` (with time-aware word matching)

Use `ultrastar_song_manager.py`, `compare_ultrastar.py` and `batch_evaluate.py` instead.

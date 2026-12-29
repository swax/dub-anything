# Roadmap

Remaining work, in priority order. Current capabilities are in the
[README](../README.md); findings and completed experiments are in
[research notes](research/README.md).

## Next

- **More usable per-line references:** transcripts for long voice clips, where
  fallback references cause audible problems, and a listening comparison of the
  voice's clips before windows under two seconds
  ([finding 32](research/voice-cloning.md#finding-32)).
- **Pauses inside lines:** preserve internal pauses during fill.
- **Caption recognition:** better Japanese OCR; use caption colours and name
  brackets as speaker suggestions. Carry actual source-frame timestamps through
  thumbnail extraction so a label cannot point across a short shot boundary.
- **American-voice conversion:** preserve words and intonation while improving
  likeness.
- **Listener-reported mix issues:** fix line edges and scene acoustics as heard.

## Ended

The short-line candidate and QA triage experiments
([findings 23 and 24](research/quality.md#finding-23)) ended without listening
results that justified more. Their code was removed and can be recovered from git.

## Later

- Lip sync.
- Additional language pairs and hardware; native Japanese/Spanish target voices.
- Upstream VoiceStudio patches, per-segment references and effects, optional
  Roformer separation, and the free-text instruction fix.

## What and why

<!-- One or two sentences. Link the issue or the roadmap task. -->

## How to reproduce or try it

<!-- Steps, ideally with a bundled sample (turn.ssr, radar.ssr, compare.ssr) or examples/producer.py. -->

## Expected behaviour

<!-- What should happen before and after this change. -->

## Checks

- [ ] `pytest` (repository root)
- [ ] `npm run build` and `npm test` (frontend)
- [ ] `npm run smoke` (frontend)
- [ ] No wire format (SS01, SSP1, SSR1, SSR2) and no pinned hash in `tests/test_packets.py` changed, or the issue says why they had to
- [ ] README, docs and `CHANGELOG.md` `[Unreleased]` match the new behaviour

## Environment

Python, Stone Soup, Node and browser versions, and the renderer if the change touches drawing.

## Sensitive data

- [ ] Nothing in this pull request, its test data or its screenshots contains private labels, locations or recordings

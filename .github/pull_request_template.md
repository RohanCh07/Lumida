## What changes for people using Lumida
Before:

After:

## How
<!-- A few sentences on the approach, if it isn't obvious from the diff. -->

## Checklist
- [ ] `make check` passes (lint, types, unit and integration tests)
- [ ] Tests cover the change
- [ ] A line under *Unreleased* in `CHANGELOG.md` (and an upgrade note if installs need to act)
- [ ] Docs updated where people would look for this
- [ ] Customer databases stay read-only; no new outside connections; secrets only in `.env`

# Slide Remote — archive snapshot

Clean snapshot pushed December 5, 2026. The source of truth remains the
originals on Andrew's Mac (`~/slide_remote.py` and the launcher in
`~/Applications/MyApps Folders/MyApps/`).

`slide_remote.py` is a small HTTP server (port 8765) that turns phone or
Apple Watch taps into slide-advance keystrokes for the frontmost presentation
app. `Start Slide Remote.command` is its MyApps launcher (the same file is
also archived in the myapps-launchers repository).

## Excluded from this snapshot

- All `*.bak-*` backups of the launcher.
- The run log the server writes on the Mac.

A secrets audit found no credentials or keys in the code.

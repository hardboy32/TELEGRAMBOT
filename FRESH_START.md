# Hermes automatic first setup

No hosting variable or manual channel cleanup is required.

On the first successful startup, Hermes automatically:
- loads the committed default settings;
- creates a clean local database and empty wallet balances;
- skips restoring old Telegram database/config backups;
- edits the existing pinned database/config messages in place when they use Hermes' current backup markers; if an older backup uses an unrecognized legacy format, it creates and pins a new current-format snapshot instead.

The pinned config backup receives a completion marker. This marker is checked on later starts, so the reset runs only once even if the host replaces the container filesystem.

HermesPanel accounts are not modified. Only Hermes-local settings/database and their Telegram backup snapshots are reset. Keep the three configured storage channels accessible to the bot; the clean setup must complete a successful backup sync before customer handlers are enabled.
